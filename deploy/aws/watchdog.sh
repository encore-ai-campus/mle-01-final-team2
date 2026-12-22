#!/usr/bin/env bash
# 멈춘 API 컨테이너를 다시 띄운다. docker의 restart 정책은 프로세스가 끝났을 때만 듣고, healthcheck는 unhealthy로 표시만 한다.
#
#   bash deploy/aws/watchdog.sh                  # 지금 한 번 본다
#   bash deploy/aws/watchdog.sh --install-cron   # 1분마다 돌게 ubuntu crontab에 넣는다(이미 있으면 그대로)
#
# - healthcheck는 /health/live(이벤트 루프)만 본다. Aura·Supabase·모델 장애나 데이터 문제로는 재시작하지 않는다
# - unhealthy가 되기까지 약 4분(30초 간격 5번 + 응답 제한 20초)
# - 상한: 1시간 3번, 24시간 6번. 닿으면 재시작을 멈추고 관리자에게 한 번 알린다. 스스로 healthy가 되면(배포 등) 다시 지켜본다
# - 배포(deploy.sh) 중이면 건너뛴다. 사람이 멈춘(exited) 컨테이너는 건드리지 않는다
# - 임베딩 서버는 재시작하지 않는다. 색인을 만드는 동안 응답이 늦을 수 있고, 없어도 검색은 BM25로 이어진다
set -uo pipefail
cd "$(dirname "$0")/../.."
ROOT="$(pwd)"
. deploy/aws/lib.sh
STATE=data/pipeline/watchdog
MAX_HOUR=3
MAX_DAY=6

if [ "${1:-}" = "--install-cron" ]; then
  LINE="* * * * * cd $ROOT && bash deploy/aws/watchdog.sh >> $ROOT/data/pipeline/watchdog.log 2>&1  # jiwongak-watchdog"
  mkdir -p data/pipeline
  if crontab -l 2>/dev/null | grep -q "jiwongak-watchdog"; then
    echo "== 이미 있음:"; crontab -l | grep "jiwongak-watchdog"
  else
    (crontab -l 2>/dev/null; echo "$LINE") | crontab -
    echo "== 넣음:"; crontab -l | grep "jiwongak-watchdog"
  fi
  exit 0
fi

exec 7>"${WATCHDOG_LOCK:-/tmp/jiwongak-watchdog.lock}"
flock -n 7 || exit 0
exec 8>"${DEPLOY_LOCK:-/tmp/jiwongak-deploy.lock}"
flock -n 8 || exit 0

CID="$(docker ps -q --filter label=com.docker.compose.project=jiwongak-prod --filter label=com.docker.compose.service=api \
       --filter label=com.docker.compose.oneoff=False 2>/dev/null | head -1)"
[ -n "$CID" ] || exit 0
HEALTH="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$CID" 2>/dev/null)"
if [ "$HEALTH" = "healthy" ]; then
  rm -f "$STATE/gave_up"
  exit 0
fi
[ "$HEALTH" = "unhealthy" ] || exit 0  # starting 등
[ -f "$STATE/gave_up" ] && exit 0

mkdir -p "$STATE" && touch "$STATE/restarts" || { echo "!! $(date -Is) 상한 기록을 쓸 수 없어 재시작하지 않는다"; exit 1; }
NOW="$(date +%s)"
count() { awk -v t="$((NOW - $1))" '$1 > t {n++} END {print n + 0}' "$STATE/restarts"; }
if [ "$(count 3600)" -ge "$MAX_HOUR" ] || [ "$(count 86400)" -ge "$MAX_DAY" ]; then
  touch "$STATE/gave_up"
  echo "!! $(date -Is) API가 응답하지 않지만 재시작 상한에 닿아 멈춘다"
  exec 8>&-
  admin_notify "[지원각 서버] API 응답 없음, 자동 재시작 중단" \
    "API가 응답하지 않아 여러 번 다시 띄웠지만 회복되지 않았다(상한 1시간 ${MAX_HOUR}번, 24시간 ${MAX_DAY}번). 서버에서 컨테이너 로그·메모리·디스크를 확인한다."
  exit 1
fi
# 재시작보다 기록을 먼저 한다. 기록하지 못하면 상한이 듣지 않으므로 재시작하지 않는다
echo "$NOW" >> "$STATE/restarts" || exit 1
echo "== $(date -Is) API unhealthy → 재시작(최근 1시간 $(count 3600)/${MAX_HOUR}번째)"
docker restart "$CID" >/dev/null || { echo "!! docker restart 실패"; exit 1; }
if [ "$(count 3600)" -eq 1 ]; then
  exec 8>&-
  admin_notify "[지원각 서버] API 자동 재시작" "API가 응답하지 않아 다시 띄웠다. data/pipeline/watchdog.log를 본다."
fi
