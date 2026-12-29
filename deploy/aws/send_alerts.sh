#!/usr/bin/env bash
# 알림 메일을 서버에서 보낸다(tools/send_alerts.py, 2026-12-02 사용자 결정·팀 검토 전). 안내: docs/guides/GUIDE_SES_메일발송_v0.1.md
#
#   bash deploy/aws/send_alerts.sh                  # 건수만 본다(--dry-run, 메일·기록 없음)
#   bash deploy/aws/send_alerts.sh --send           # SES로 보내고 alert_deliveries에 남긴다
#   bash deploy/aws/send_alerts.sh --preview-to 주소 [시도]  # 최근 공고로 만든 견본 메일 1통(HTML+글자, 기록 없음)
#   bash deploy/aws/send_alerts.sh --retry [last]   # 오늘 발송이 성공하지 못했을 때만 다시 보낸다(성공했으면 아무 일도 안 함)
#   bash deploy/aws/send_alerts.sh --install-cron   # 매일 09:00(KST) --send와 09:30·10:30·12:30·14:30 --retry를 ubuntu crontab에 넣는다(이미 있으면 그대로)
#
# - API와 같은 이미지(compose 서비스 pipeline)로 돈다. 비밀 값은 .env에서 컨테이너로만 들어간다. 이 스크립트는 값을 출력하지 않는다
# - SES 자격 증명은 EC2 인스턴스 역할(ses:SendEmail)이다. 컨테이너에서 역할을 쓰려면 IMDSv2 hop limit이 2 이상이어야 한다
# - 같은 시각에 두 번 돌지 않게 잠근다(flock, pipeline.sh와 같은 방식). 이미 돌고 있으면 종료 코드 1
# - --send는 오늘(KST) 파이프라인이 성공하고 서비스 데이터(data/cleaned/LATEST)가 오늘 것일 때만 보낸다(2026-12-04 사용자 결정,
#   팀 검토 전). 아니면 이유를 찍고 보내지 않는다(종료 코드 2). 확인한 뒤 손으로 보낼 때만 ALERT_SKIP_FRESHNESS_CHECK=1
# - --retry는 data/pipeline/status/send_alerts.last(마지막 결과)를 보고 정한다. 오늘 이미 받은 사용자에게는 다시 보내지 않는다
#   (tools/send_alerts.py --resend). 관리자 메일은 다시 보내기가 성공했을 때와 마지막 시도까지 실패했을 때만 간다
# - 종료 코드: 0 성공, 1 발송·기록 실패(tools/send_alerts.py)·잠금·설정 문제, 2 데이터가 오늘 것이 아니라 보내지 않음
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"

if [ "${1:-}" = "--install-cron" ]; then
  LOG=">> $ROOT/data/pipeline/alerts.log 2>&1"
  LINE="0 0 * * * cd $ROOT && bash deploy/aws/send_alerts.sh --send $LOG  # jiwongak-alerts (UTC 00:00 = KST 09:00)"
  mkdir -p data/pipeline
  RETRY="30 0,1,3 * * * cd $ROOT && bash deploy/aws/send_alerts.sh --retry $LOG  # jiwongak-alerts-retry (KST 09:30·10:30·12:30)"
  LAST="30 5 * * * cd $ROOT && bash deploy/aws/send_alerts.sh --retry last $LOG  # jiwongak-alerts-last (KST 14:30)"
  for item in "jiwongak-alerts |$LINE" "jiwongak-alerts-retry |$RETRY" "jiwongak-alerts-last |$LAST"; do
    if crontab -l 2>/dev/null | grep -qF "# ${item%%|*}"; then
      echo "== 이미 있음: ${item%%|*}"
    else
      (crontab -l 2>/dev/null; echo "${item#*|}") | crontab -
      echo "== 넣음: ${item%%|*}"
    fi
  done
  crontab -l | grep "jiwongak-alerts"
  exit 0
fi

. deploy/aws/lib.sh
RESEND=""
if [ "${1:-}" = "--retry" ]; then
  read -r last_rc last_at < data/pipeline/status/send_alerts.last 2>/dev/null || true
  # 오늘(KST) 성공했으면 조용히 끝낸다. 기록이 없거나 어제 것이면(09:00에 서버가 꺼져 있었음) 다시 보낸다
  if [ "${last_rc:-}" = "0" ] && [ "$(TZ=Asia/Seoul date -d "@${last_at:-0}" +%Y%m%d 2>/dev/null)" = "$(TZ=Asia/Seoul date +%Y%m%d)" ]; then
    exit 0
  fi
  RESEND="${2:-more}"
  set -- --send
fi
# 실제 발송(--send)만 기록하고 알린다. .env가 없거나 SES가 죽어 메일로 알리지 못해도 기록이 오래되면 지표 알림이 울린다
finish() {
  local rc=$?
  [ "${1:-}" = "--send" ] || return 0
  if [ -n "$RESEND" ]; then
    [ "$rc" -ne 0 ] || admin_notify "[지원각 알림 메일] 다시 보내기 성공" "오늘 09:00에 못 끝낸 사용자 알림 메일 발송을 자동으로 마쳤다. 할 일은 없다."
    [ "$rc" -eq 0 ] || [ "$RESEND" = "last" ] || return 0  # 아직 다음 시도가 남았다(실패 기록은 09:00 것이 남아 있다)
  fi
  record_task send_alerts "$rc" 0
  [ "$rc" -eq 0 ] || [ ! -f .env ] || admin_notify "[지원각 알림 메일] 오늘 발송 실패(rc=$rc)$([ -n "$RESEND" ] && echo " - 자동 재시도도 실패")" \
    "$([ -n "$RESEND" ] && echo "네 번 다시 보냈지만 끝내 실패했다. 확인이 필요하다. " || echo "09:30부터 14:30까지 네 번 자동으로 다시 보낸다. ")사용자 알림 메일을 다 보내지 못했다(1=발송·기록·잠금 실패, 2=오늘 데이터가 아니라 보내지 않음). data/pipeline/alerts.log를 본다."
}
trap "finish '${1:-}'" EXIT

[ -f .env ] || { echo "!! 저장소 루트에 .env가 없다"; exit 1; }
exec 9>"${ALERTS_LOCK:-/tmp/jiwongak-alerts.lock}"
flock -n 9 || { echo "!! 다른 알림 발송이 돌고 있다"; [ -z "$RESEND" ] || trap - EXIT; exit 1; }

# 오늘(KST) 파이프라인(tools/pipeline/daily.py)이 성공했고 서비스 데이터가 오늘 것인지 본다. 이 스크립트는 그 파일을 읽기만 한다
# - 성공: data/pipeline/runs/<KST 날짜>_<시각>/report.json의 맨 위 status가 ok·warn·degraded(warn·degraded = 데이터는 바꾸고 그래프·적재 일부만 실패, 공고 데이터는 오늘 것)
#   report.json은 indent=1이라 맨 위 키만 공백 하나로 시작한다(단계별 status는 더 깊이 들여 써 있다)
# - 오늘 데이터: data/cleaned/LATEST(스냅숏 이름 YYYYMMDD, 수집 날짜 KST)가 오늘. pipeline.sh가 API 확인 실패로 앞 스냅숏으로
#   되돌렸거나 파이프라인이 실패해 어제 데이터로 서비스 중이면 여기서 걸린다(어제 데이터로 '새 공고'·마감 알림을 보내지 않는다)
fresh_check() {
  local today latest rep ok=""
  today="$(TZ=Asia/Seoul date +%Y%m%d)"
  for rep in data/pipeline/runs/"${today}"_*/report.json; do
    [ -f "$rep" ] && grep -Eq '^ "status": "(ok|warn|degraded)"' "$rep" && ok=1
  done
  if [ -z "$ok" ]; then
    echo "!! 오늘(${today}, KST) 성공한 파이프라인 실행이 없다(data/pipeline/runs/${today}_*/report.json). 보내지 않는다"
    return 1
  fi
  latest="$(cat data/cleaned/LATEST 2>/dev/null || true)"
  if [ "${latest:0:8}" != "$today" ]; then  # 같은 날 05:30 뒤 수집의 스냅숏은 YYYYMMDD_HHMM
    echo "!! 서비스 데이터가 오늘 것이 아니다(data/cleaned/LATEST=${latest:-없음}, 오늘 ${today}). 보내지 않는다"
    return 1
  fi
}

MODE="--dry-run"
[ "${1:-}" = "--send" ] && MODE="--send"
EXTRA=()
[ -z "$RESEND" ] || EXTRA=(--resend)
if [ "${1:-}" = "--preview-to" ]; then  # 견본 메일 1통(발송 기록 없음): bash deploy/aws/send_alerts.sh --preview-to 주소 [시도]
  [ -n "${2:-}" ] || { echo "!! 받을 주소가 없다"; exit 1; }
  MODE="--preview-to"; EXTRA=("$2" --preview-region "${3:-서울}")
fi
echo "== $(date -u +%FT%TZ) send_alerts $MODE"  # 주소는 찍지 않는다
if [ "$MODE" = "--send" ]; then
  if [ "${ALERT_SKIP_FRESHNESS_CHECK:-}" = "1" ]; then
    echo "== ALERT_SKIP_FRESHNESS_CHECK=1: 파이프라인·데이터 날짜 확인을 건너뛴다(손으로 보낼 때만)"
  else
    fresh_check || exit 2
  fi
fi
# 지금 떠 있는 API 이미지(deploy.sh가 .deploy_image에 적는다)로 돈다. 없으면 compose 기본값(옛 로컬 이미지)이 잡혀
# tools/send_alerts.py가 없다고 실패한다(2026-12-02 운영 확인). pipeline.sh와 같은 방식
IMAGE="$(cat .deploy_image 2>/dev/null || echo jiwongak-api:latest)"
export API_IMAGE="$IMAGE"
docker compose --env-file .env -f deploy/aws/docker-compose.yml --profile pipeline run --rm -T pipeline \
  python tools/send_alerts.py "$MODE" "${EXTRA[@]}"
