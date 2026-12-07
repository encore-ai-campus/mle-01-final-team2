# 2026-12-07 검수 작업 인계 자료

이 폴더에는 원문을 포함하지 않는 집계, ID 대응 및 로컬 보존 파일 해시만 저장한다. 원문/첨부 파생 텍스트, 검수 사유, XLSX, JSONL 후보는 `local_artifact_inventory.json`의 기존 로컬 경로에 보존했다. `.gitignore`와 원문 로컬 전용 정책을 변경하지 않았다.

원본103 조건은 승인38/수정55/보류10이며 공식 상태는 UNREVIEWED다. v1 120후보/119Gold, v2 144후보/143Gold다. N02/N08 HOLD 및 N17-C05 Gold 부재 유지. 점수 재평가 없음.

재현 시 팀의 허가된 로컬 자료를 inventory 경로로 제공하고 SHA-256을 확인한다. 원문 자료는 Git이나 공개 배포로 새로 확보하지 않는다. `tools/normalize_reviewed_condition_semantics.py`와 원래 경로의 생성 코드만 선별 반입했다. outputs 경로의 코드 5개만 명시적 예외로 스테이징하며 데이터/주석 TSV/payload/캐시/미리보기/node_modules는 제외했다.

원문 대조 생성기는 로컬 source_annotations.tsv와 coverage_annotations.tsv가 필요하다. 이 두 파일은 원문 파생 검수자료이므로 Git에 넣지 않고 inventory 해시로 추적한다. Excel 작성은 @oai/artifact-tool 및 별도 런타임이 필요하며 verify.py는 로컬 스프레드시트 스킬 경로를 사용한다.

핵심 검증:
```
python -m unittest tests.test_normalize_reviewed_condition_semantics tests.test_new_evalset_schema_adapter tests.test_evaluate_new_condition_extraction tests.test_condition_evaluation tests.test_condition_evaluation_v11 -v
```
총69건이며 정규화기12건 중2건은 위 로컬 정규화 v1/진단 자료가 필요하다. 로컬 자료가 없는 환경에서69건 전체 재현을 주장하지 않는다. 테스트에 skip을 새로 넣지 않았다.

추가 회귀: `python -m unittest tests.test_condition_extractor tests.test_condition_extraction_diagnostics tests.test_condition_extractor_context tests.context_extraction_regression_tests -v` (21건).
별도 기존 입력검증: `python -m unittest tests.test_condition_inputs -v` (7건 중 기존3실패 유지).
