#!/usr/bin/env bash
# 알림 메일을 서버에서 보낸다(tools/send_alerts.py, 2026-12-02 사용자 결정·팀 검토 전). 안내: docs/GUIDE_SES_메일발송_v0.1.md
#
#   bash deploy/aws/send_alerts.sh                  # 건수만 본다(--dry-run, 메일·기록 없음)
#   bash deploy/aws/send_alerts.sh --send           # SES로 보내고 alert_deliveries에 남긴다
#   bash deploy/aws/send_alerts.sh --preview-to 주소 [시도]  # 최근 공고로 만든 견본 메일 1통(HTML+글자, 기록 없음)
#   bash deploy/aws/send_alerts.sh --install-cron   # 매일 09:00(KST)에 --send로 돌게 ubuntu crontab에 넣는다(이미 있으면 그대로)
#
# - API와 같은 이미지(compose 서비스 pipeline)로 돈다. 비밀 값은 .env에서 컨테이너로만 들어간다. 이 스크립트는 값을 출력하지 않는다
# - SES 자격 증명은 EC2 인스턴스 역할(ses:SendEmail)이다. 컨테이너에서 역할을 쓰려면 IMDSv2 hop limit이 2 이상이어야 한다
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"

if [ "${1:-}" = "--install-cron" ]; then
  LINE="0 0 * * * cd $ROOT && bash deploy/aws/send_alerts.sh --send >> $ROOT/data/pipeline/alerts.log 2>&1  # jiwongak-alerts (UTC 00:00 = KST 09:00)"
  mkdir -p data/pipeline
  if crontab -l 2>/dev/null | grep -q "jiwongak-alerts"; then
    echo "== 이미 있음:"; crontab -l | grep "jiwongak-alerts"
  else
    (crontab -l 2>/dev/null; echo "$LINE") | crontab -
    echo "== 넣음:"; crontab -l | grep "jiwongak-alerts"
  fi
  exit 0
fi

[ -f .env ] || { echo "!! 저장소 루트에 .env가 없다"; exit 1; }
MODE="--dry-run"
[ "${1:-}" = "--send" ] && MODE="--send"
EXTRA=()
if [ "${1:-}" = "--preview-to" ]; then  # 견본 메일 1통(발송 기록 없음): bash deploy/aws/send_alerts.sh --preview-to 주소 [시도]
  [ -n "${2:-}" ] || { echo "!! 받을 주소가 없다"; exit 1; }
  MODE="--preview-to"; EXTRA=("$2" --preview-region "${3:-서울}")
fi
echo "== $(date -u +%FT%TZ) send_alerts $MODE"  # 주소는 찍지 않는다
# 지금 떠 있는 API 이미지(deploy.sh가 .deploy_image에 적는다)로 돈다. 없으면 compose 기본값(옛 로컬 이미지)이 잡혀
# tools/send_alerts.py가 없다고 실패한다(2026-12-02 운영 확인). pipeline.sh와 같은 방식
IMAGE="$(cat .deploy_image 2>/dev/null || echo jiwongak-api:latest)"
export API_IMAGE="$IMAGE"
exec docker compose --env-file .env -f deploy/aws/docker-compose.yml --profile pipeline run --rm -T pipeline \
  python tools/send_alerts.py "$MODE" "${EXTRA[@]}"
