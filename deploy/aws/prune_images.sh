#!/usr/bin/env bash
# 예전 API 이미지를 지워 서버 디스크가 차지 않게 한다(2026-12-19: 배포마다 1.3GB짜리 이미지가 쌓여 디스크 95% → SSM 배포 실패).
# deploy.sh가 배포 앞뒤로 부른다. 손으로도 같게 쓴다.
#
#   bash deploy/aws/prune_images.sh <저장소:태그> [더 남길 저장소:태그 ...]
#
# - 같은 저장소(태그 앞부분)의 이미지 중 최근 KEEP_IMAGES개(기본 2)와 인자로 준 이미지는 남긴다. deploy.sh는 새·직전 이미지를 주므로 모두 4개까지 남는다
# - 컨테이너가 쓰는 이미지는 docker가 지우지 않는다(-f를 쓰지 않는다)
# - 지운 이미지는 ECR에서 다시 받을 수 있다
# - 빌드 캐시는 BUILD_CACHE_UNTIL(기본 72h)보다 오래된 것만 지운다
set -uo pipefail
REF="${1:?저장소:태그를 주세요}"
REPO="${REF%:*}"
KEEP_N="${KEEP_IMAGES:-2}"
KEEP=" $* "

n=0
kept=0
# docker images는 만든 시각 최신순으로 나온다
while read -r ref; do
  [ -n "$ref" ] || continue
  case "$KEEP" in *" $ref "*) continue ;; esac
  if [ "$kept" -lt "$KEEP_N" ]; then
    kept=$((kept + 1))
    continue
  fi
  docker rmi "$ref" >/dev/null 2>&1 && n=$((n + 1))
done < <(docker images --format '{{.Repository}}:{{.Tag}}' "$REPO" 2>/dev/null)

docker image prune -f >/dev/null 2>&1 || true
docker builder prune -f --filter "until=${BUILD_CACHE_UNTIL:-72h}" >/dev/null 2>&1 || true
echo "== 예전 이미지 정리: ${n}개 지움(최근 ${KEEP_N}개와 지정 이미지는 남김)"
exit 0
