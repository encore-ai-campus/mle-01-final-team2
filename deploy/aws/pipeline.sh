#!/usr/bin/env bash
# 일일 데이터 파이프라인을 서버에서 돌리고, 데이터가 바뀌면 API를 다시 띄워 새 데이터를 싣는다(2026-11-30 사용자 결정·팀 검토 전).
#
#   bash deploy/aws/pipeline.sh                  # 지금 한 번 돌린다
#   bash deploy/aws/pipeline.sh --install-cron   # 매일 05:30(KST) 전체 실행 + 11:30·17:30·23:30 변경 확인 실행을 ubuntu crontab에 넣는다(줄이 다르면 바꾼다)
#   bash deploy/aws/pipeline.sh -- --no-load     # 뒤 인자는 python -m tools.pipeline.daily로 넘긴다
#
# 흐름: 파이프라인 컨테이너(API와 같은 이미지, compose 서비스 pipeline) → 성공이면 API 재시작 → /health와
#       /api/meta의 데이터 버전이 새 스냅숏인지 확인 → 아니면 data/cleaned/LATEST를 앞 스냅숏으로 되돌리고 다시 띄운다.
# - 실패한 파이프라인은 LATEST를 바꾸지 않으므로 API를 건드리지 않는다(어제 데이터로 계속 서비스)
# - 종료 코드(tools/pipeline/daily.py, 2026-12-04 사용자 결정·팀 검토 전): 0 성공, 1 실패, 2 부분 실패(degraded), 75 수집 일시 실패
#   75(수집·네트워크)면 PIPELINE_RETRY_DELAY초(기본 1800 = 30분) 뒤 한 번만 다시 돌린다. 검증 실패(1)는 다시 돌리지 않는다.
#   기다리는 동안에도 잠금(flock)을 쥐고 있어 다른 실행과 겹치지 않는다
# - degraded(2): 데이터는 바뀌었으니 API는 다시 띄우되, 그래프·검수 큐·Supabase가 어긋났으므로 크게 남기고 0이 아닌 코드로 끝낸다
# - 적재만 다시 시도(2026-12-22): 앞 실행에서 그래프·검수 큐·Supabase 적재만 실패했으면 원본이 같아도 다음 수집이 그 단계만 다시 한다
#   (최대 3번, daily.py). 데이터가 그대로라 API는 두고, 벡터 색인을 새로 만든 경우(종료 코드 3)만 다시 띄운다
# - 매일 실행은 다른 수집이 돌고 있으면 PIPELINE_LOCK_WAIT초(기본 3600)까지 기다린다. 6시간 간격 수집은 겹치면 바로 건너뛴다
# - 끝날 때마다 결과를 data/pipeline/status/에 남긴다. 메일을 못 보내도(.env 없음, SES 장애) 지표 알림이 울린다
# - 관리자 메일은 deploy/aws/lib.sh의 admin_notify(python -m tools.pipeline.notify)가 보낸다
# - 실패·부분 실패는 관리자 메일(.env PIPELINE_ALERT_TO, SES 보내는 주소 ALERT_EMAIL_FROM)로 바로 알린다. 없으면 로그만
# - 6시간 간격 수집이 계속 실패하면 2번째에 한 번만 메일을 보내고, 그 뒤로는 매일 실행 때 하루 한 번 다시 알린다(daily.py)
# - 같은 시각에 두 번 돌지 않게 잠근다(flock). 로그는 data/pipeline/cron.log(크론)·data/pipeline/runs/<시각>/
# - 비밀 값은 .env에서 컨테이너로만 들어간다. 이 스크립트는 값을 출력하지 않는다
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"

if [ "${1:-}" = "--install-cron" ]; then
  LINE="30 20 * * * cd $ROOT && bash deploy/aws/pipeline.sh >> $ROOT/data/pipeline/cron.log 2>&1  # jiwongak-daily (UTC 20:30 = KST 05:30)"
  # 6시간 간격 수집(2026-12-29 사용자 결정·팀 검토 전. 2026-12-16부터는 30분이었다): 원본이 바뀌었을 때만 정리·적재·API 재시작.
  # 이름표 jiwongak-30min과 작업 이름 collect_30min은 지표·알림이 이어지게 그대로 둔다
  LINE30="30 2,8,14 * * * cd $ROOT && bash deploy/aws/pipeline.sh -- --if-changed >> $ROOT/data/pipeline/cron.log 2>&1  # jiwongak-30min (KST 11:30·17:30·23:30)"
  mkdir -p data/pipeline
  for TAG in jiwongak-daily jiwongak-30min; do
    L="$LINE"; [ "$TAG" = "jiwongak-30min" ] && L="$LINE30"
    if crontab -l 2>/dev/null | grep -qxF "$L"; then
      echo "== 이미 있음:"
    else  # 없거나 시각이 다르면 이 이름표의 줄만 바꾼다
      (crontab -l 2>/dev/null | grep -v "# $TAG"; echo "$L") | crontab -
      echo "== 넣음:"
    fi
    crontab -l | grep "# $TAG"
  done
  exit 0
fi
[ "${1:-}" = "--" ] && shift

. deploy/aws/lib.sh
# 예약 작업 이름. 손으로 다른 인자를 준 실행은 기록하지 않는다. 부분 실패(2)는 새 데이터로 서비스 중이라 성공으로 세고 적재 지표가 따로 알린다
case "$*" in
  "") TASK=daily ;;
  "--if-changed") TASK=collect_30min ;;
  *) TASK="" ;;
esac
trap 'RC=$?; [ -z "$TASK" ] || record_task "$TASK" "$RC" "0 2"' EXIT

[ -f .env ] || { echo "!! 저장소 루트에 .env가 없다"; exit 1; }
IMAGE="$(cat .deploy_image 2>/dev/null || echo jiwongak-api:latest)"
COMPOSE=(docker compose --env-file .env -f deploy/aws/docker-compose.yml)
exec 9>"${PIPELINE_LOCK:-/tmp/jiwongak-pipeline.lock}"
if ! flock -n 9; then
  # 겹쳐서 건너뛴 수집은 실패로 세지 않는다(매일 실행이 길면 연속 실패 알림이 잘못 울린다)
  [ "$TASK" = "daily" ] || { echo "!! 다른 파이프라인이 돌고 있다"; TASK=""; exit 1; }
  echo "== $(date -Is) 다른 파이프라인이 끝나기를 기다린다(최대 ${PIPELINE_LOCK_WAIT:-3600}초)"
  if ! flock -w "${PIPELINE_LOCK_WAIT:-3600}" 9; then
    echo "!! 기다려도 끝나지 않아 매일 실행을 건너뛴다"
    admin_notify "[지원각 파이프라인] 매일 실행 못 함(잠금)" "다른 파이프라인이 ${PIPELINE_LOCK_WAIT:-3600}초 넘게 끝나지 않아 매일 실행을 건너뛰었다. 서버에서 멈춘 파이프라인 컨테이너가 있는지 본다."
    exit 1
  fi
fi

latest() { cat data/cleaned/LATEST 2>/dev/null || true; }
api_check() {  # $1 = 기대 스냅숏. 판정 엔진 준비 상태 + /api/meta 데이터 버전 일치
  for _ in $(seq 1 45); do
    if API_IMAGE="$IMAGE" "${COMPOSE[@]}" exec -T api python - "$1" < deploy/aws/ready_check.py >/dev/null 2>&1; then
      return 0
    fi
    sleep "${HEALTH_POLL:-2}"
  done
  return 1
}

index_check() {  # API가 읽은 벡터 색인이 청크를 다 덮는지. 색인 단계만 실패하면 서비스는 계속 돌아 아무도 모른다(2026-12-16 223개 밀림)
  API_IMAGE="$IMAGE" "${COMPOSE[@]}" exec -T api python -c "
import json, urllib.request as u
h = json.load(u.urlopen('http://127.0.0.1:8000/health/index', timeout=30))
print('chunks=%s indexed=%s dense=%s' % (h.get('chunks'), h.get('indexed'), h.get('dense')))" 2>/dev/null
}
last_run() { ls -d data/pipeline/runs/[0-9]*_[0-9]*[0-9] 2>/dev/null | tail -1; }  # 양식만 도는 실행(_forms)은 뺀다
# daily.py는 실패하면 메일을 보낸 뒤 보고서를 쓴다. 이번 실행의 실패 보고서가 없으면 알리기 전에 죽은 것이다
reported() {
  local d; d="$(last_run)"
  [ -n "$d" ] && [ "$d" != "$RUN_BEFORE" ] && grep -q '^ "status": "fail"' "$d/report.json" 2>/dev/null
}
run_pipeline() {
  RUN_BEFORE="$(last_run)"
  API_IMAGE="$IMAGE" "${COMPOSE[@]}" --profile pipeline run --rm pipeline python -m tools.pipeline.daily --cleanup "$@"
}

PREV="$(latest)"
RETRY_DELAY="${PIPELINE_RETRY_DELAY:-1800}"
echo "== $(date -Is) 파이프라인 시작 (이미지 $IMAGE, 지금 스냅숏 ${PREV:-없음})"
run_pipeline --retry-pending "$@"
RC=$?
if [ "$RC" -eq 75 ]; then  # 수집(네트워크) 일시 실패만. 데이터는 그대로다
  echo "!! 수집 일시 실패(rc=75). ${RETRY_DELAY}초 뒤 한 번 다시 돌린다(잠금 유지)"
  sleep "$RETRY_DELAY"
  echo "== $(date -Is) 파이프라인 다시 시작"
  run_pipeline "$@"  # 마지막 시도: 또 실패하면 daily.py가 알림을 보낸다
  RC=$?
fi
NOW="$(latest)"
if [ "$RC" -ne 0 ] && [ "$RC" -ne 2 ] && [ "$RC" -ne 3 ]; then
  HANDLED=""  # daily.py가 알리고 데이터를 되돌린 실패. 메모리 부족으로 죽거나(137) 알리기 전에 죽으면(1) 비어 있다
  if reported && { [ "$RC" -eq 1 ] || [ "$RC" -eq 75 ]; }; then HANDLED=1; fi
  [ -n "$HANDLED" ] || notify_every pipeline_crash 720 "[지원각 파이프라인] 비정상 종료(rc=$RC)" "파이프라인이 실패 보고서를 남기지 못하고 끝났다. 스냅숏 ${PREV} → ${NOW}(같으면 데이터 그대로). data/pipeline/cron.log와 서버 디스크·메모리를 본다."
  if [ -n "$HANDLED" ] || [ "$NOW" = "$PREV" ]; then
    echo "!! 파이프라인 실패(rc=$RC). 서비스 데이터 ${PREV} 그대로, API는 그대로 둔다"
    exit "$RC"
  fi
  # 검증을 통과해 LATEST를 바꾼 뒤 적재 중에 죽었다. 새 공고는 서비스하고, 남은 적재는 다음 수집이 이어서 한다(pending_load.json)
  RC=2
fi
if [ "$RC" -eq 2 ] && [ "$NOW" = "$PREV" ]; then
  echo "!! $(date -Is) 적재 다시 시도했지만 남은 단계가 있다. 데이터 ${NOW} 그대로, API 재시작 안 함"
  exit 2
fi
if [ "$RC" -eq 2 ]; then
  echo "!!!!!!!!!! DEGRADED $(date -Is): 서비스 데이터는 ${PREV} → ${NOW}로 바뀌었지만 그래프 내보내기·Aura·검수 큐·Supabase 중 실패가 있다"
  echo "!!!!!!!!!! data/pipeline/runs/의 마지막 report.json(degraded_steps)을 보고, 다음 수집의 다시 시도(최대 3번)로도 안 되면 손으로 다시 돌린다"
fi

if [ "$RC" -eq 0 ] && [ "$NOW" = "$PREV" ]; then  # --if-changed로 변경 없이 끝났다. API는 그대로
  echo "== $(date -Is) 변경 없음: ${NOW} 그대로, API 재시작 안 함"
  exit 0
fi
echo "== API 다시 띄움: ${PREV} → ${NOW}"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" restart api
if api_check "$NOW"; then
  echo "== OK $(date -Is): 새 데이터 ${NOW}로 서비스 중"
  IDX="$(index_check)"
  echo "== 벡터 색인: ${IDX:-확인 실패}"
  case "$IDX" in
    chunks=*" dense=True")
      C="${IDX#chunks=}"; C="${C%% *}"; I="${IDX#*indexed=}"; I="${I%% *}"
      if [ "$C" != "$I" ]; then
        admin_notify "[지원각 파이프라인] 벡터 색인 밀림 ${I}/${C}" \
          "스냅숏 ${NOW}: 청크 ${C}개 중 ${I}개만 벡터 색인에 있다. 밀린 청크는 BM25로만 찾힌다. data/pipeline/runs/의 마지막 pipeline.log에서 dense_index를 보고 색인을 다시 돌린다."
      fi ;;
    *) admin_notify "[지원각 파이프라인] 벡터 색인 확인 실패" "스냅숏 ${NOW}: /health/index 결과가 '${IDX}'다(dense가 꺼졌거나 응답 없음)." ;;
  esac
  [ "$RC" -eq 3 ] && exit 0
  exit "$RC"  # 0 또는 2(degraded: 크론 로그·종료 코드로 드러낸다. 알림은 daily.py가 이미 보냈다)
fi
echo "!! 새 데이터로 API 확인 실패. 앞 스냅숏 ${PREV}로 되돌림"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" logs --tail 40 api 2>&1 | sed -E 's/input_value=.*/input_value=<가림>/' || true
if [ -n "$PREV" ] && [ "$PREV" != "$NOW" ]; then
  echo "$PREV" > data/cleaned/LATEST.tmp && mv -f data/cleaned/LATEST.tmp data/cleaned/LATEST  # 원자적으로 바꾼다
  API_IMAGE="$IMAGE" "${COMPOSE[@]}" restart api
  api_check "$PREV" && echo "== 되돌림 OK" || echo "!! 되돌린 뒤에도 확인 실패"
fi
if [ "$PREV" = "$NOW" ]; then
  admin_notify "[지원각 파이프라인] 재시작한 API 확인 실패" "벡터 색인을 다시 만든 뒤 API를 재시작했지만 준비 확인에 실패했다. 데이터는 ${NOW} 그대로다. 서버의 API 로그를 본다."
  exit 1
fi
admin_notify "[지원각 파이프라인] API 확인 실패, ${PREV}로 되돌림"   "새 스냅숏 ${NOW}로 API /health·/api/meta 확인에 실패해 ${PREV}로 되돌렸다. data/pipeline/cron.log를 본다."
exit 1
