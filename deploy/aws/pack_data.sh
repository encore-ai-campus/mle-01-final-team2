#!/usr/bin/env bash
# API가 판정·검색에 쓰는 data/만 묶는다(전체 data/는 3GB, 이 묶음은 약 150MB). 저장소 루트에서 실행한다.
#   bash deploy/aws/pack_data.sh            -> dist/jiwongak-data.tar.gz
# 서버에 올린 뒤 배포 폴더에서: tar -xzf jiwongak-data.tar.gz
# 원문 첨부·추출 텍스트(data/bizinfo/extracted의 본문)는 넣지 않는다. 추출 보고서(extraction_report.json)만 넣는다(운영 화면 대기열).
#
# 첨부 추출 텍스트만 따로 묶기(2026-12-15, 사용자 결정·팀 검토 전):
#   bash deploy/aws/pack_data.sh --attachments  -> dist/jiwongak-attachments.tar.gz (data/bizinfo/extracted/*/*.txt, 약 30MB)
# 서버 정리 단계(tools/preprocess_notices.py)는 추출 보고서의 text_file을 열어 첨부 청크를 만든다. 위 기본 묶음은 보고서만 넣어
# 서버에서 예전 공고의 첨부 청크가 생기지 않았다(정리 보고서 bizinfo_attachment_text_unreadable). 보고서는 넣지 않는다:
# 서버 보고서에는 서버가 새로 읽은 항목이 더해져 있어 덮으면 안 된다. 서버에서 풀 때 이미 있는 파일은 건너뛴다(--skip-old-files).
# 서버에 추출 텍스트가 없을 때만 쓴다(2026-12-16 확인: 운영 서버에는 이미 있다). docs/guides/GUIDE_배포점검_v0.1.md §9 "첨부 추출 폴더 고르기".
set -euo pipefail
cd "$(dirname "$0")/../.."
if [ "${1:-}" = "--attachments" ]; then
  mkdir -p dist
  find data/bizinfo/extracted -mindepth 2 -maxdepth 2 -type f -name "*.txt" -print0 \
    | tar --null -czf dist/jiwongak-attachments.tar.gz -T -
  echo "파일 $(tar -tzf dist/jiwongak-attachments.tar.gz | wc -l)개"
  ls -lh dist/jiwongak-attachments.tar.gz
  exit 0
fi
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
  "data/guard"                    # 공고 숨은 지시 미리 점검 결과(없으면 질문 때 점검)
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
