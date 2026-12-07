# 조건 추출 프로젝트 정리 보고서

작성일: 2026-12-07

## 결과와 집계 범위

이번 작업에서 생성된 캐시 9개만 삭제했다. 원본·평가 결과·코드·테스트는 모두 보존했다. 이동/압축/코드 수정/커밋/push는 하지 않았다. ARCHIVE는 아래 기존 경로에 보존한 이력 자료라는 분류이며, 참조를 깨는 물리적 이동은 하지 않았다.

집계는 지정 6개 데이터 폴더, 관련 Python 18개 및 합성 fixture 2개, 삭제한 관련 pyc 9개를 포함한다. 저장소 전체나 .git/.venv/다른 작업의 캐시는 포함하지 않는다.

| 범위 | 정리 전 | 정리 후 |
|---|---:|---:|
| 기존 대상 파일 수(보고서 제외) | 101 | 92 |
| 기존 대상 용량(byte) | 4,958,350 | 4,852,260 |
| 이번 보고서 포함 파일 수 | — | 93 |
| 이번 보고서 포함 총 용량(byte) | — | 4,860,821 |

삭제 용량: 106,090 byte. 캐시 디렉터리에는 다른 작업 파일이 있어 디렉터리 자체는 남겼다.

## 파일 분류 및 의존 근거

모든 집계 대상은 다음 표와 목록에 의해 분류된다. KEEP 76개, ARCHIVE 16개, DELETE 9개. HOLD는 정리 범위에서 발견했으나 이번 작업 소유/의존성을 확정할 수 없어 집계·삭제에서 제외한 항목이다.

| 대상 | 파일 수 | 분류 | 보존/보관 이유 |
|---|---:|---|---|
| data/eval/condition_review_30_20261207/ 전체 | 24 | KEEP | Gold30 무결성·복구·3개 입력 실패·오류 분석·진단·A/B/C 비교/보류·사람 검수 자료 |
| data/eval/new_three_value_20261207/ 전체 | 5 | KEEP | v2 준비기·v3 빌더가 읽는 원본 변환 초안·기대 판정 이력 |
| data/eval/new_three_value_review_v2_20261207/ 전체 | 8 | KEEP | 고정 원문/청크128건 및 v3 input_hashes가 참조하는 이전 검수 자료 |
| data/eval/new_three_value_review_v3_20261207/ 전체 | 11 | KEEP | 최신 103원자 조건·AST·60프로필·60판정·74건 대응·이슈/manifest |
| data/eval/new_three_value_adapter_draft_20261207/ 전체 | 11 | ARCHIVE(기존 경로) | 13/102/2 변환의 전후 비교 기준; validation_summary의 output hash 및 Adapter 기본 경로 보존 |
| data/eval/new_three_value_adapter_comparison_20261207/ 전체 | 13 | KEEP | 최신 18/102/8 결과와 단일 보류 33건/평가 경로 분석 |

다음 도구 5개는 재현용 ARCHIVE로 기존 tools 경로에 보관한다. 실행되지 않는다는 이유로 삭제하지 않았다.

- tools/audit_new_three_value_evalset.py
- tools/build_condition_input_review.py
- tools/build_new_evalset_v3.py
- tools/prepare_new_evalset_review.py
- tools/triage_new_evalset_v3.py

나머지 코드/테스트/fixture는 KEEP이다.

- tools/compare_context_extraction.py
- tools/condition_extraction_diagnostics.py
- tools/condition_extractor_context_v1.py
- tools/extract_condition_candidates.py
- tools/new_evalset_schema_adapter.py
- tools/run_condition_extraction_diagnostics.py
- tests/context_extraction_regression_tests.py
- tests/test_condition_extraction_diagnostics.py
- tests/test_condition_extractor.py
- tests/test_condition_extractor_context.py
- tests/test_condition_inputs.py
- tests/test_condition_rules_v2.py
- tests/test_new_evalset_schema_adapter.py
- tests/fixtures/condition_extractor_context/development.jsonl
- tests/fixtures/condition_extractor_context/validation.jsonl

의존성 조사: context 회귀 테스트가 compare_context_extraction._combine과 context 모듈을 import한다. 진단 테스트/CLI가 diagnostics 모듈을 import한다. Adapter 테스트가 현재 Adapter를 import한다. audit → 이전 비교 predictions, prepare_v2 → 최초 변환, build_v3 → v2/최초 verdict, Adapter → v2 고정 원문/v3, triage → v2/v3의 경로 참조가 남아 있다. manifest의 input_hashes/output_hashes/files/schema_hashes도 확인했다. 초기 Adapter의 동일 내용 파일도 manifest hash와 변경 전후 비교 때문에 삭제하지 않았다.

## 실제 삭제 목록

모두 이번 대화에서 만든 모듈/테스트의 Python 3.12 bytecode 캐시다. 대응 .py 원본을 보존했고 import 시 재생성 가능하다. Git 추적 파일이 아님과 workspace 내부 절대 경로를 확인했다. manifest의 데이터/코드 hash 대상이 아니며 기준선 입력이 아니다. LiteralPath로 파일별 삭제했다.

- tools/__pycache__/compare_context_extraction.cpython-312.pyc (22,121 byte)
- tools/__pycache__/condition_extraction_diagnostics.cpython-312.pyc (9,452 byte)
- tools/__pycache__/condition_extractor_context_v1.cpython-312.pyc (13,125 byte)
- tools/__pycache__/new_evalset_schema_adapter.cpython-312.pyc (31,808 byte)
- tools/__pycache__/run_condition_extraction_diagnostics.cpython-312.pyc (2,578 byte)
- tests/__pycache__/context_extraction_regression_tests.cpython-312.pyc (5,716 byte)
- tests/__pycache__/test_condition_extraction_diagnostics.cpython-312.pyc (7,516 byte)
- tests/__pycache__/test_condition_extractor_context.cpython-312.pyc (5,032 byte)
- tests/__pycache__/test_new_evalset_schema_adapter.cpython-312.pyc (8,742 byte)

## HOLD 및 범위 밖 보존

- tools/tests의 나머지 pyc 227개: 생성 주체·이전 작업 여부 불명확하여 그대로 보존. .pytest_cache는 조사한 root/tools/tests 경로에서 발견되지 않았다.
- 기존 tracked 사용자 변경: agent/rag/cypher_scope.py, pilot manifest/request ledger, 프로필 파일, Gold 라벨링 가이드, tools/labeler/labeler.html 등 모두 보존했다. 기존 추출기 A의 계측 변경도 그대로 유지했다.
- dense API 후보, LLM/logic/normalization 실행 폴더·lock/claim, 루트 diagnosis_run_output.json/logic_adapter_run_output.json/normalization_run_output.json/p10_prepare_output.json/p12_prepare_output.json 및 00_파일럿_키트_사용법.txt: 이번 정리 소유가 입증되지 않아 변경하지 않았다.
- 복구 비교용 TEMP의 snapshot_input_compare.py는 workspace 밖 기존 파일이므로 보존했다. TEMP 전체를 청소하지 않았다.

## 정리 후 검증

- Adapter 13건 + 기존 추출기/진단/context/rule v2/평가기 v1/v1.1 회귀: **92건 통과**. 캐시 삭제 후 재실행했으며 PYTHONDONTWRITEBYTECODE=1로 실행했다.
- 입력 재현성 3건: **기존과 같은 3건 실패**. deterministic_recreation(v1 해시), current_data_version(v2 기대 605910a4… vs 실제 12140bde…), evidence_and_candidate_references_resolve(raw_text와 현 snapshot 불일치). 테스트를 수정/skip하지 않았다. 신규 실패로 집계하지 않는다.
- 데이터·코드·스키마·Gold·평가 입력·원본 XLSX 등 보호 대상 **385개 파일**의 정리 전후 SHA-256 일치. 한글 XLSX 경로의 shell 인코딩 문제는 glob으로 재검사해 실제 파일 보존을 확인했다.
- v2/v3/양 Adapter manifest 및 final30 Gold/기준선 참조 **108개 검사, 불일치 0개**. 고정 원문/청크, Gold와 기존 extracted v1/logic v1 파일을 보존했다. 최신 검수/Adapter 참조도 유지된다.
- 복구 스냅샷의 과거 TEMP 파일은 정리 시작 시부터 없었다. 복구 보고서의 Git blob 24b8fe5218bd50952568555116b32929d40130fd를 읽기 전용으로 스트리밍하여 **1,355,443,748 byte**, SHA-256 **2cbcf09df66f8ba2c2c906451b228dad18ef0b562ed4ac9ad7e2d4042cc5a901** 일치를 재확인했다. Git 객체/이력/LFS는 건드리지 않아 재복구 근거가 유지된다. 정리 검증을 위해 새 1.35GB 복사본이나 공식 점수를 생성하지 않았다.
- 기존 strict 기준선의 입력/Gold/hash 및 복구 객체를 보존했다. 현 checkout snapshot의 기존 mismatch와 과거 chunk 미확보는 계속 미해결이다. baseline 재채점이나 공식 성능 승인으로 해석하지 않는다.
- 정리 전후 git status는 보고서 추가 전까지 동일했다. git diff는 기존 사용자 변경 그대로이며 추적 파일 삭제 0개. 이 보고서 1개만 새로 추가했다.
- 신규 회귀 오류 없음. 모든 UNREVIEWED와 N02/N08 HOLD 및 N17-C05 근거 부족 상태를 보존했다.

## 후속 작업을 위한 위치

최신 검수는 new_three_value_review_v3_20261207, 고정 입력은 new_three_value_review_v2_20261207/input_sections.jsonl·input_chunks.jsonl, 최신 변환은 new_three_value_adapter_comparison_20261207이다. adapter_draft는 비교 이력이다. 신규 조건-only 평가 진입점 구현은 별도 작업이며 이번 정리에서 운영 기능/스키마/평가 로직을 변경하지 않았다.
