#!/usr/bin/env bash
# 신청 양식만 한 번 동기화하고 API를 다시 띄운다(2026-12-08 사용자 결정, 팀 검토 전). 첫 배포·시연 전에 서버에 양식 원본을 채울 때 쓴다.
#   bash deploy/aws/forms_sync.sh
# 매일 파이프라인(pipeline.sh)도 같은 일을 하므로 평소에는 돌릴 필요가 없다. 파이프라인과 같은 잠금을 써서 겹치지 않는다.
# 처음에는 양식 500여 개를 기업마당에서 받는다(파일마다 1초 쉬어 10~20분). 다음부터는 새 공고 양식만 받는다.
set -uo pipefail
cd "$(dirname "$0")/../.."
[ -f .env ] || { echo "!! 저장소 루트에 .env가 없다"; exit 1; }
IMAGE="$(cat .deploy_image 2>/dev/null || echo jiwongak-api:latest)"
COMPOSE=(docker compose --env-file .env -f deploy/aws/docker-compose.yml)
exec 9>/tmp/jiwongak-pipeline.lock
flock -n 9 || { echo "!! 파이프라인이 돌고 있다. 끝난 뒤 다시 실행한다"; exit 1; }

echo "== $(date -Is) 양식 동기화 시작 (이미지 $IMAGE)"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" --profile pipeline run --rm pipeline python -m tools.pipeline.forms
RC=$?
if [ "$RC" -ne 0 ]; then
  echo "!! 양식 동기화 실패(rc=$RC). API는 그대로 둔다. data/pipeline/runs/*_forms/pipeline.log를 본다"
  exit "$RC"
fi
echo "== API 다시 띄움(새 양식 목록)"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" restart api
for _ in $(seq 1 45); do
  if API_IMAGE="$IMAGE" "${COMPOSE[@]}" exec -T api python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=5)" >/dev/null 2>&1; then
    echo "== OK $(date -Is)"; exit 0
  fi
  sleep 2
done
echo "!! API /health 확인 실패"; exit 1
