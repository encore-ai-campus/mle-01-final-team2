#!/usr/bin/env bash
# 일일 데이터 파이프라인을 서버에서 돌리고, 데이터가 바뀌면 API를 다시 띄워 새 데이터를 싣는다(2026-11-30 사용자 결정·팀 검토 전).
#
#   bash deploy/aws/pipeline.sh                  # 지금 한 번 돌린다
#   bash deploy/aws/pipeline.sh --install-cron   # 매일 05:30(KST)에 돌게 ubuntu crontab에 넣는다(이미 있으면 그대로)
#   bash deploy/aws/pipeline.sh -- --no-load     # 뒤 인자는 python -m tools.pipeline.daily로 넘긴다
#
# 흐름: 파이프라인 컨테이너(API와 같은 이미지, compose 서비스 pipeline) → 성공이면 API 재시작 → /health와
#       /api/meta의 데이터 버전이 새 스냅숏인지 확인 → 아니면 data/cleaned/LATEST를 앞 스냅숏으로 되돌리고 다시 띄운다.
# - 실패한 파이프라인은 LATEST를 바꾸지 않으므로 API를 건드리지 않는다(어제 데이터로 계속 서비스)
# - 같은 시각에 두 번 돌지 않게 잠근다(flock). 로그는 data/pipeline/cron.log(크론)·data/pipeline/runs/<시각>/
# - 비밀 값은 .env에서 컨테이너로만 들어간다. 이 스크립트는 값을 출력하지 않는다
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"

if [ "${1:-}" = "--install-cron" ]; then
  LINE="30 20 * * * cd $ROOT && bash deploy/aws/pipeline.sh >> $ROOT/data/pipeline/cron.log 2>&1  # jiwongak-daily (UTC 20:30 = KST 05:30)"
  mkdir -p data/pipeline
  if crontab -l 2>/dev/null | grep -q "jiwongak-daily"; then
    echo "== 이미 있음:"; crontab -l | grep "jiwongak-daily"
  else
    (crontab -l 2>/dev/null; echo "$LINE") | crontab -
    echo "== 넣음:"; crontab -l | grep "jiwongak-daily"
  fi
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

PREV="$(latest)"
echo "== $(date -Is) 파이프라인 시작 (이미지 $IMAGE, 지금 스냅숏 ${PREV:-없음})"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" --profile pipeline run --rm pipeline python -m tools.pipeline.daily --cleanup "$@"
RC=$?
NOW="$(latest)"
if [ "$RC" -ne 0 ]; then
  echo "!! 파이프라인 실패(rc=$RC). 서비스 데이터 ${PREV} 그대로, API는 그대로 둔다"
  exit "$RC"
fi

echo "== API 다시 띄움: ${PREV} → ${NOW}"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" restart api
if api_check "$NOW"; then
  echo "== OK $(date -Is): 새 데이터 ${NOW}로 서비스 중"
  exit 0
fi
echo "!! 새 데이터로 API 확인 실패. 앞 스냅숏 ${PREV}로 되돌림"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" logs --tail 40 api || true
if [ -n "$PREV" ] && [ "$PREV" != "$NOW" ]; then
  echo "$PREV" > data/cleaned/LATEST
  API_IMAGE="$IMAGE" "${COMPOSE[@]}" restart api
  api_check "$PREV" && echo "== 되돌림 OK" || echo "!! 되돌린 뒤에도 확인 실패"
fi
exit 1
