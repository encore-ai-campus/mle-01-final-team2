#!/usr/bin/env bash
# 서버에서 API 이미지를 바꿔 띄우고 /health를 확인한다. 실패하면 앞 이미지로 되돌린다.
# GitHub Actions(deploy-aws)가 SSM Run Command로 부른다. 손으로도 같게 쓴다.
#
#   bash deploy/aws/deploy.sh <ACCOUNT_ID>.dkr.ecr.ap-northeast-2.amazonaws.com/jiwongak/api:<커밋>
#   (ECR은 ~/.docker/config.json의 credHelpers=ecr-login이 EC2 역할로 인증한다. GUIDE_배포점검 §6-1)
#
# - 비밀 값은 저장소 루트 .env(서버에만)에서 읽는다. 이 스크립트는 값을 출력하지 않는다
# - 지금 띄운 이미지는 루트 .deploy_image에 적는다(되돌릴 때 쓴다, git에 안 올라감)
# - 데이터(data/)는 바꾸지 않는다. 데이터가 바뀌면 pack_data.sh로 따로 올린다(GUIDE_배포점검 §6)
set -euo pipefail
IMAGE="${1:?이미지 이름:태그를 주세요}"
cd "$(dirname "$0")/../.."
[ -f .env ] || { echo "!! 저장소 루트에 .env가 없다"; exit 1; }

COMPOSE=(docker compose --env-file .env -f deploy/aws/docker-compose.yml)
PREV="$(cat .deploy_image 2>/dev/null || true)"

up() {
  API_IMAGE="$1" "${COMPOSE[@]}" pull api
  # 임베딩 서버(프로필 embed)는 레지스트리에 올리지 않고 서버에서 빌드한다. 바뀐 게 없으면 캐시로 바로 끝난다
  if API_IMAGE="$1" "${COMPOSE[@]}" config --services | grep -qx embed; then
    API_IMAGE="$1" "${COMPOSE[@]}" build embed
  fi
  API_IMAGE="$1" "${COMPOSE[@]}" up -d --no-build --remove-orphans
}

healthy() {
  for _ in $(seq 1 30); do
    if API_IMAGE="$1" "${COMPOSE[@]}" exec -T api python -c \
        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5)" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

echo "== 배포: $IMAGE (앞 이미지: ${PREV:-없음})"
df -h / | tail -1 || true
# 받기 전에 예전 이미지를 지워 둔다(디스크가 차면 pull·SSM이 죽는다). 지금 이미지와 새 이미지는 남긴다
bash deploy/aws/prune_images.sh "$IMAGE" ${PREV:+"$PREV"} || true
up "$IMAGE"
if healthy "$IMAGE"; then
  echo "$IMAGE" > .deploy_image
  bash deploy/aws/prune_images.sh "$IMAGE" ${PREV:+"$PREV"} || true
  echo "== OK: /health 정상"
  exit 0
fi

echo "!! /health 실패. 최근 로그:"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" logs --tail 50 api || true
if [ -n "$PREV" ] && [ "$PREV" != "$IMAGE" ]; then
  echo "== 앞 이미지로 되돌림: $PREV"
  up "$PREV"
  healthy "$PREV" && echo "== 되돌림 OK" || echo "!! 되돌린 이미지도 /health 실패"
fi
exit 1
