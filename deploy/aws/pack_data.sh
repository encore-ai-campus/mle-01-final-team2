#!/usr/bin/env bash
# API가 판정·검색에 쓰는 data/만 묶는다(전체 data/는 3GB, 이 묶음은 약 150MB). 저장소 루트에서 실행한다.
#   bash deploy/aws/pack_data.sh            -> dist/jiwongak-data.tar.gz
# 서버에 올린 뒤 배포 폴더에서: tar -xzf jiwongak-data.tar.gz
# 원문 첨부·추출 텍스트(data/bizinfo/extracted의 본문)는 넣지 않는다. 추출 보고서(extraction_report.json)만 넣는다(운영 화면 대기열).
set -euo pipefail
cd "$(dirname "$0")/../.."
LATEST=$(cat data/cleaned/LATEST)
PATHS=(
  "data/cleaned/LATEST"
  "data/cleaned/$LATEST"          # 공고·조건·청크(엔진 입력)
  "data/goldsets/conditions/v1.1" # 개발용 정답 v1.1(U-1)
  "data/reviews/requirements"     # 요건 검수 큐
  "data/ref"                      # 용어·별칭·정의 검수
  "data/graph"                    # 정의 규칙 등 그래프 내보내기
  "data/지원사업_법령"             # 정의 원문 조문
  "data/사전"                     # 지역 코드표
  "data/index"                    # 검색 벡터 색인(없으면 BM25만)
)
for p in "${PATHS[@]}"; do
  [ -e "$p" ] || { echo "없음: $p (건너뜀)"; continue; }
done
EXISTING=()
for p in "${PATHS[@]}"; do [ -e "$p" ] && EXISTING+=("$p"); done
REPORTS=$(find data/bizinfo/extracted -name extraction_report.json 2>/dev/null || true)
mkdir -p dist
# shellcheck disable=SC2086
tar -czf dist/jiwongak-data.tar.gz "${EXISTING[@]}" $REPORTS
ls -lh dist/jiwongak-data.tar.gz
