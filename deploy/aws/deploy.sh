#!/usr/bin/env bash
# 서버에서 API 이미지를 바꿔 띄우고 준비 상태(/health/ready)를 확인한다. 실패하면 앞 이미지, 그래도 안 되면 앞 .env로 되돌린다.
# GitHub Actions(deploy-aws)가 SSM Run Command로 부른다. 손으로도 같게 쓴다.
#
#   bash deploy/aws/deploy.sh <ACCOUNT_ID>.dkr.ecr.ap-northeast-2.amazonaws.com/jiwongak/api:<커밋>
#   (ECR은 ~/.docker/config.json의 credHelpers=ecr-login이 EC2 역할로 인증한다. GUIDE_배포점검 §6-1)
#
# - 비밀 값은 저장소 루트 .env(서버에만)에서 읽는다. 이 스크립트는 값을 출력하지 않는다(Actions 로그가 공개다)
# - 지금 띄운 이미지는 루트 .deploy_image에 적는다(되돌릴 때 쓴다, git에 안 올라감)
# - 배포에 성공한 .env를 루트 .deploy_env_ok(권한 600, git에 안 올라감)에 한 벌 둔다. .env만 바꾼 재배포가 실패하면
#   실패한 .env는 .env.failed로 옮겨 두고 이것으로 되돌린다(2026-12-22). 처음 성공한 배포부터 쓸 수 있다
# - 준비 상태는 이 서버의 엔진·데이터만 본다. Aura·Supabase·모델 장애로는 되돌리지 않는다
# - 데이터(data/)는 바꾸지 않는다. 데이터가 바뀌면 pack_data.sh로 따로 올린다(GUIDE_배포점검 §6)
# - 어느 쪽으로 되돌렸든 배포는 실패(종료 코드 1)다
set -euo pipefail
IMAGE="${1:?이미지 이름:태그를 주세요}"
cd "$(dirname "$0")/../.."
[ -f .env ] || { echo "!! 저장소 루트에 .env가 없다"; exit 1; }

COMPOSE=(docker compose --env-file .env -f deploy/aws/docker-compose.yml)
PREV="$(cat .deploy_image 2>/dev/null || true)"
GOOD_ENV=.deploy_env_ok
HEALTH_WAIT="${HEALTH_WAIT:-150}"  # 준비를 기다리는 초(엔진 적재 약 10초, 느린 서버 여유)

# 배포 중에는 watchdog.sh가 컨테이너를 재시작하지 않는다
exec 8>"${DEPLOY_LOCK:-/tmp/jiwongak-deploy.lock}"
flock -w 120 8 || { echo "!! 다른 배포가 돌고 있다"; exit 1; }

if ! API_IMAGE="$IMAGE" "${COMPOSE[@]}" config --quiet >/dev/null 2>&1; then
  # compose 오류에는 .env 줄이 섞일 수 있어 그대로 찍지 않는다
  echo "!! .env나 docker-compose.yml을 읽지 못했다. 돌던 서비스는 그대로 두었다. 서버에서 직접 확인한다(내용은 찍지 않음)"
  exit 1
fi

umask 077
TRY_ENV="$(mktemp .deploy_env_try.XXXXXX)"
trap 'rm -f "$TRY_ENV"' EXIT
cat .env > "$TRY_ENV"  # 배포하는 동안 .env가 바뀌어도 실제로 확인한 내용만 남긴다

up() {  # 함수가 if 안에서 불리면 set -e가 듣지 않아 단계마다 확인한다
  # 되돌릴 때 레지스트리가 안 되더라도 서버에 이미지가 남아 있으면 그것으로 띄운다
  API_IMAGE="$1" "${COMPOSE[@]}" pull api || docker image inspect "$1" >/dev/null 2>&1 || return 1
  # 임베딩 서버(프로필 embed)는 레지스트리에 올리지 않고 서버에서 빌드한다. 바뀐 게 없으면 캐시로 바로 끝난다
  if API_IMAGE="$1" "${COMPOSE[@]}" config --services | grep -qx embed; then
    API_IMAGE="$1" "${COMPOSE[@]}" build embed || return 1
  fi
  API_IMAGE="$1" "${COMPOSE[@]}" up -d --no-build --remove-orphans || return 1
}

healthy() {
  local why="" end=$((SECONDS + HEALTH_WAIT))
  while :; do
    if why="$(API_IMAGE="$1" "${COMPOSE[@]}" exec -T api python - < deploy/aws/ready_check.py 2>/dev/null)"; then
      return 0
    fi
    [ "$SECONDS" -lt "$end" ] || break
    sleep "${HEALTH_POLL:-2}"
  done
  echo "!! 준비 확인 실패: ${why:-컨테이너가 뜨지 않음}"
  return 1
}

echo "== 배포: $IMAGE (앞 이미지: ${PREV:-없음})"
df -h / | tail -1 || true
# 받기 전에 예전 이미지를 지워 둔다(디스크가 차면 pull·SSM이 죽는다). 지금 이미지와 새 이미지는 남긴다
bash deploy/aws/prune_images.sh "$IMAGE" ${PREV:+"$PREV"} || true
if up "$IMAGE" && healthy "$IMAGE"; then
  echo "$IMAGE" > .deploy_image
  mv -f "$TRY_ENV" "$GOOD_ENV"
  bash deploy/aws/prune_images.sh "$IMAGE" ${PREV:+"$PREV"} || true
  echo "== OK: 준비 상태 정상"
  exit 0
fi

echo "!! 배포 실패. 최근 로그(설정 값은 가림):"
API_IMAGE="$IMAGE" "${COMPOSE[@]}" logs --tail 50 api 2>&1 | sed -E 's/input_value=.*/input_value=<가림>/' || true

if [ -n "$PREV" ] && [ "$PREV" != "$IMAGE" ]; then
  echo "== 앞 이미지로 되돌림: $PREV"
  if up "$PREV" && healthy "$PREV"; then
    echo "== 되돌림 OK(앞 이미지, .env는 그대로)"
    exit 1
  fi
fi

if [ ! -f "$GOOD_ENV" ]; then
  echo "!! 되돌릴 앞 .env가 없다. GUIDE_배포점검 §6-3의 수동 절차를 따른다"
elif cmp -s "$GOOD_ENV" .env; then
  echo "!! .env는 마지막 성공 때와 같다. 이미지·설정이 아닌 원인(데이터, 디스크, 메모리)을 본다. GUIDE_배포점검 §6-3"
else
  echo "== .env를 마지막으로 성공한 것으로 되돌림(실패한 것은 서버의 .env.failed)"
  # 임시 파일을 다 채운 뒤 바꿔 끼운다(디스크가 차도 .env가 비지 않게). cp -p로 권한을 지킨다
  if cat .env > .env.failed && cp -p .env .deploy_env_new && [ -f .deploy_env_new ] && cat "$GOOD_ENV" > .deploy_env_new \
     && mv -f .deploy_env_new .env && up "${PREV:-$IMAGE}" && healthy "${PREV:-$IMAGE}"; then
    echo "== 되돌림 OK(앞 .env). 그 사이 새로 발급한 키가 있으면 .env에 다시 넣고 배포를 다시 돌린다"
  else
    echo "!! 앞 .env로 되돌리지 못했거나 준비 확인 실패. GUIDE_배포점검 §6-3의 수동 절차를 따른다"
  fi
fi
exit 1
