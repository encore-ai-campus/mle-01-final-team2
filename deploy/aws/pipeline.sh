#!/usr/bin/env bash
# 일일 데이터 파이프라인을 서버에서 돌리고, 데이터가 바뀌면 API를 다시 띄워 새 데이터를 싣는다(2026-11-30 사용자 결정·팀 검토 전).
#
#   bash deploy/aws/pipeline.sh                  # 지금 한 번 돌린다
#   bash deploy/aws/pipeline.sh --install-cron   # 매일 05:30(KST) 전체 실행 + 30분마다 변경 확인 실행을 ubuntu crontab에 넣는다(이미 있으면 그대로)
#   bash deploy/aws/pipeline.sh -- --no-load     # 뒤 인자는 python -m tools.pipeline.daily로 넘긴다
#
# 흐름: 파이프라인 컨테이너(API와 같은 이미지, compose 서비스 pipeline) → 성공이면 API 재시작 → /health와
#       /api/meta의 데이터 버전이 새 스냅숏인지 확인 → 아니면 data/cleaned/LATEST를 앞 스냅숏으로 되돌리고 다시 띄운다.
# - 실패한 파이프라인은 LATEST를 바꾸지 않으므로 API를 건드리지 않는다(어제 데이터로 계속 서비스)
# - 종료 코드(tools/pipeline/daily.py, 2026-12-04 사용자 결정·팀 검토 전): 0 성공, 1 실패, 2 부분 실패(degraded), 75 수집 일시 실패
#   75(수집·네트워크)면 PIPELINE_RETRY_DELAY초(기본 1800 = 30분) 뒤 한 번만 다시 돌린다. 검증 실패(1)는 다시 돌리지 않는다.
#   기다리는 동안에도 잠금(flock)을 쥐고 있어 다른 실행과 겹치지 않는다
# - degraded(2): 데이터는 바뀌었으니 API는 다시 띄우되, 그래프·검수 큐·Supabase가 어긋났으므로 크게 남기고 0이 아닌 코드로 끝낸다
# - 실패·부분 실패는 관리자 메일(.env PIPELINE_ALERT_TO, SES 보내는 주소 ALERT_EMAIL_FROM)로 바로 알린다. 없으면 로그만
# - 같은 시각에 두 번 돌지 않게 잠근다(flock). 로그는 data/pipeline/cron.log(크론)·data/pipeline/runs/<시각>/
# - 비밀 값은 .env에서 컨테이너로만 들어간다. 이 스크립트는 값을 출력하지 않는다
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"

if [ "${1:-}" = "--install-cron" ]; then
  LINE="30 20 * * * cd $ROOT && bash deploy/aws/pipeline.sh >> $ROOT/data/pipeline/cron.log 2>&1  # jiwongak-daily (UTC 20:30 = KST 05:30)"
  # 30분 수집(2026-12-16 멘토링, 사용자 결정·팀 검토 전): 원본이 바뀌었을 때만 정리·적재·API 재시작. 05:30 전체 실행과 겹치면 잠금으로 건너뛴다
  LINE30="15,45 * * * * cd $ROOT && bash deploy/aws/pipeline.sh -- --if-changed >> $ROOT/data/pipeline/cron.log 2>&1  # jiwongak-30min"
  mkdir -p data/pipeline
  for TAG in jiwongak-daily jiwongak-30min; do
    if crontab -l 2>/dev/null | grep -q "$TAG"; then
      echo "== 이미 있음:"; crontab -l | grep "$TAG"
    else
      L="$LINE"; [ "$TAG" = "jiwongak-30min" ] && L="$LINE30"
      (crontab -l 2>/dev/null; echo "$L") | crontab -
      echo "== 넣음:"; crontab -l | grep "$TAG"
    fi
  done
  exit 0
fi
[ "${1:-}" = "--" ] && shift

[ -f .env ] || { echo "!! 저장소 루트에 .env가 없다"; exit 1; }
IMAGE="$(cat .deploy_image 2>/dev/null || echo jiwongak-api:latest)"
COMPOSE=(docker compose --env-file .env -f deploy/aws/docker-compose.yml)
exec 9>/tmp/jiwongak-pipeline.lock
flock -n 9 || { echo "!! 다른 파이프라인이 돌고 있다"; exit 1; }

latest() { cat data/cleaned/LATEST 2>/dev/null || true; }
api_check() {  # $1 = 기대 스냅숏. /health 200 + /api/meta 데이터 버전 일치
  for _ in $(seq 1 45); do
    if API_IMAGE="$IMAGE" "${COMPOSE[@]}" exec -T api python -c "
import json, sys, urllib.request as u
u.urlopen('http://127.0.0.1:8000/health', timeout=5)
v = json.load(u.urlopen('http://127.0.0.1:8000/api/meta', timeout=60))['versions']['data']
sys.exit(0 if v == '$1' else 1)" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

notify() {  # $1 제목, $2 본문. 파이프라인 컨테이너(같은 .env·boto3)로 관리자 메일. 실패해도 스크립트는 계속
  API_IMAGE="$IMAGE" "${COMPOSE[@]}" --profile pipeline run --rm pipeline python -m tools.pipeline.notify --subject "$1" --body "$2"     || echo "!! 알림 보내기 실패(로그만 남김)"
}
index_check() {  # API가 읽은 벡터 색인이 청크를 다 덮는지. 색인 단계만 실패하면 서비스는 계속 돌아 아무도 모른다(2026-12-16 223개 밀림)
  API_IMAGE="$IMAGE" "${COMPOSE[@]}" exec -T api python -c "
import json, urllib.request as u
h = json.load(u.urlopen('http://127.0.0.1:8000/health/index', timeout=30))
print('chunks=%s indexed=%s dense=%s' % (h.get('chunks'), h.get('indexed'), h.get('dense')))" 2>/dev/null
}
run_pipeline() {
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
if [ "$RC" -ne 0 ] && [ "$RC" -ne 2 ]; then
  echo "!! 파이프라인 실패(rc=$RC). 서비스 데이터 ${PREV} 그대로, API는 그대로 둔다"
  exit "$RC"
fi
if [ "$RC" -eq 2 ]; then
  echo "!!!!!!!!!! DEGRADED $(date -Is): 서비스 데이터는 ${PREV} → ${NOW}로 바뀌었지만 그래프 내보내기·Aura·검수 큐·Supabase 중 실패가 있다"
  echo "!!!!!!!!!! data/pipeline/runs/의 마지막 report.json(degraded_steps)을 보고 해당 단계를 손으로 다시 돌린다"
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
        notify "[지원각 파이프라인] 벡터 색인 밀림 ${I}/${C}" \
          "스냅숏 ${NOW}: 청크 ${C}개 중 ${I}개만 벡터 색인에 있다. 밀린 청크는 BM25로만 찾힌다. data/pipeline/runs/의 마지막 pipeline.log에서 dense_index를 보고 색인을 다시 돌린다."
      fi ;;
    *) notify "[지원각 파이프라인] 벡터 색인 확인 실패" "스냅숏 ${NOW}: /health/index 결과가 '${IDX}'다(dense가 꺼졌거나 응답 없음)." ;;
  esac
  exit "$RC"  # 0 또는 2(degraded: 크론 로그·종료 코드로 드러낸다. 알림은 daily.py가 이미 보냈다)
fi
echo "!! 새 데이터로 API 확인 실패. 앞 스냅숏 ${PREV}로 되돌림"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" logs --tail 40 api || true
if [ -n "$PREV" ] && [ "$PREV" != "$NOW" ]; then
  echo "$PREV" > data/cleaned/LATEST.tmp && mv -f data/cleaned/LATEST.tmp data/cleaned/LATEST  # 원자적으로 바꾼다
  API_IMAGE="$IMAGE" "${COMPOSE[@]}" restart api
  api_check "$PREV" && echo "== 되돌림 OK" || echo "!! 되돌린 뒤에도 확인 실패"
fi
notify "[지원각 파이프라인] API 확인 실패, ${PREV}로 되돌림"   "새 스냅숏 ${NOW}로 API /health·/api/meta 확인에 실패해 ${PREV}로 되돌렸다. data/pipeline/cron.log를 본다."
exit 1
