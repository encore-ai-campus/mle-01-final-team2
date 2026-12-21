# 2026-12-21 운영 검수 인수인계

## 반영 범위

| 공고 | 검수 및 판정 변경 | 재현에 필요한 로컬 자료 |
|---|---|---|
| N03 | 동구 소재와 기업 유형 연결. 영업기간 기준일과 미지원 조건 보류 | 운영 행, HWPX 원본과 추출본, 출처 manifest, 상세 검수 기록 |
| N07 | 충남 본사 또는 공장의 등록 주소와 중소·중견기업 유형 연결. 수출액과 지원 유형별 세부 조건 보류 | 출처 manifest, DOCX·HWP 원본 및 추출본, 상세 검수 기록 |
| N13 | 사업자 미등록이 입증된 경우 기존 필수 조건 불충족 경로 적용. 등록일과 사업 개시일은 구분 | 운영 행과 논리 행, 공식 HWPX 원본 및 추출본, 출처 manifest |
| N16 | 승인된 신청 범위만 운영 검수에 반영. 업력 7년의 문서 간 불일치와 배점은 보류 | 운영 행과 논리 행, 공식 HWP 원본 및 추출본, 출처 manifest |
| N17 | 운영 요약문 지문을 복구해 독립 제외 조건을 다시 로드. P17C는 NOT_ELIGIBLE. 신규 업력 입력과 제외 사유의 미지원 항목은 보류 | 이름을 포함한 상세 검수 기록, 상세 페이지 및 보관 첨부 근거 |
| N18 | 예비창업자 분기와 한국 창업·시장 진출 의향 연결. 이용시작일 기준 업력 판정 보류. P18B는 기존 NOT_ELIGIBLE 유지 | 상세 검수 기록, 한글·영문 PDF 원본 및 추출본 |
| N19 | 승인 신청 유형 5개는 OR. 출시 준비와 홍보 소재 등 미입력 사실은 UNKNOWN | 검수 큐 원본 |
| N20 | 서울 본사 또는 지사의 등록 주소를 사용. 일반 지역 입력만으로 위치를 확정할 수 없음 | 검수 큐 원본 및 공식 상세·첨부 근거 |

## Git 배포 범위와 로컬 복원

- 저장소에는 공유 가능한 운영 행과 논리 행을 싣는다. 추가 행의 검수자 성명은 역할 표기로 치환했다. 조건 ID, 인용 범위와 출처 해시는 원본 그대로다. 실제 검수자 성명과 상세 답변이 들어 있는 감사 기록은 제한 경로에서 보관한다.
- N03·N13·N16의 오늘 운영 행은 원문·연락처·첨부 링크의 제한 때문에 원본을 로컬에 보관한다. N01·N08·N09의 기존 로컬 변경도 이번 커밋에서 제외했다. Git에 이미 있는 기준 행은 그대로 유지한다.
- 제한 자료의 작업 사본은 `data/reviews/requirements/queue.jsonl`, 로컬 `data/reviews/requirements/service/`의 두 검수 JSONL과 `ingest_report.json`, 해당 공고의 `docs/reviews/` 상세 기록으로 구성한다. 접근 권한이 있는 팀원에게 기존 사내 경로로 전달한다.
- 첨부 검증에 필요한 파일은 로컬 운영 행의 `source_manifest.path`, `source_artifacts[].path`, `source_artifacts[].text_path`에 적힌 경로로 복원한다. N03·N07·N18의 출처는 `outputs/official_source_comparison_20261209/`, N13·N16은 `outputs/service_review_sources_20261218/`, 기존 N01·N08·N09는 `outputs/reviewer_bundle_n01_n09_n08_20261217/`에서 확인한다. 생성한 12월 21일 manifest는 `outputs/service_review_sources_20261221/`에 있다. 링크 식별자, 바이트와 해시는 그대로 유지한다. 내려받기 토큰이나 접근 제한 첨부는 Git에 추가하지 않는다.
- 권한이 있는 환경에서 위 로컬 파일을 같은 상대 경로로 복원하고 `python -m tools.requirement_review_queue ingest`를 실행한다. `rejected`와 보류된 논리 루트를 확인한다. 제한 파일 없이 받은 Git 사본에는 로컬 운영 검수 전체가 포함되지 않아 아래 기준 점수의 재현 범위와 다르다.

## 로컬 운영 검증 기록

- 고정 입력은 `data/evaluations/core_goldset_baseline_20261215/frozen_profile_labels_47_fixed.jsonl`이다. 평가는 `python -m tools.run_service_reviewed_queue_eval`로 실행한다. 이 명령은 기존 독립 비교 파일 `outputs/service_eval_v2_47_20261217_history.json`을 사용하며 기본 출력 파일을 갱신한다. 기존 결과를 보존하려면 모듈의 `OUT`을 새 경로로 지정해 실행한다.
- 최종 로컬 보고서는 `outputs/service_eval_v2_47_N18_only_20261221.json`이다. Accuracy 59.57%, Macro F1 0.4377, 28/47 정답, 오확정 0건이다. 고정 입력 해시 검사를 통과했다.
- 전체 pytest 재실행은 2,839 passed, 40 skipped, 536 subtests passed였다. 해당 결과는 제한 자료가 복원된 로컬 운영 사본 기준이다. `git diff --check`를 통과했다.
