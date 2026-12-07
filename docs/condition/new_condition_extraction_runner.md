# 신규 조건 추출 전용 실행기

AST·프로필 입력 없이 `tools/evaluate_new_condition_extraction.py`를 사용한다. 운영 평가기·추출기·스키마는 변경하지 않는다.

## 현재 준비 결과

`data/eval/new_condition_extraction_preflight_20261207/`:

- `input_manifest.json`: 파일별 경로·SHA-256·레코드 수, matcher 버전/소스 해시, 고정 입력 provenance
- `predictions_A.jsonl`: 고정 128구역에 기존 A를 적용한 후보. 추출 규칙/값/원문 span은 변경하지 않음
- `predictions_A_original.jsonl`: 변경 없는 원래 후보와 문서 대응. transport 복사본은 문서별 ID·좌표 이름 및 알려진 CHUNK 출처만 부여
- `notice_scope.jsonl`: 20공고 검수·완전성·HOLD 상태
- `preflight.json`, `notice_availability.jsonl`: 실제 차단 원인 및 공고별 상태

현재 전체 BLOCKED, scores_computed=false. 후보 생성은 점수 산출이 아니다. 모든 기존 UNREVIEWED, N02/N08 HOLD, N17-C05 Gold 누락을 보존한다. 누락 조건을 평가 분모에서 제거하지 않고 Gold/mapping coverage 오류로 차단한다.

```powershell
# 현재 미검수 자료 준비 + Preflight만 실행 (차단이면 종료코드 2)
.venv/Scripts/python.exe tools/evaluate_new_condition_extraction.py --prepare-unreviewed --out data/eval/new_condition_extraction_preflight_20261207

# 기존 manifest 검사만 수행
.venv/Scripts/python.exe tools/evaluate_new_condition_extraction.py --manifest data/eval/new_condition_extraction_preflight_20261207/input_manifest.json --out data/eval/new_condition_extraction_preflight_20261207/preflight.json
```

## 사람 검수 후 실행 계약

기존 자료를 덮어쓰지 않는 승인 입력 패키지에 sections/chunks/atoms/mapping/gold/predictions/notices/prior_ids 역할을 JSONL로 제공한다. manifest는 각 파일의 path/sha256/records, runner_version, matching_policy, matcher_sha256, kind, evaluation_scope를 포함한다. 현재 생성 manifest가 예시다. AST·프로필은 필수 역할이 아니다.

Gold는 운영 v1.1 goldCondition node 전체 스키마와 원문 round-trip을 통과해야 한다. 독립 사람 검수 후에만 Gold/notice VERIFIED, notice adjudication_status=REVIEWED_COMPLETE(또는 제공 텍스트에 조건이 없음을 확인한 기존 허용 상태), independent_human_review/source_condition_coverage_reviewed/provided_scope_complete를 기록한다. 단순히 실행하려고 상태를 바꾸면 안 된다. 기존 승인 전 데이터는 보존한다. 모든 atom과 Gold의 일대일 대응, 원본 조건 대응, prior ID 비중복과 사업 유사 중복 CLEARED가 필요하다. HOLD가 한 건이라도 남으면 전체 실행 차단이며 선택적 제외로 점수를 높이지 않는다.

`evaluation_scope=PROVIDED_MATERIALS`는 **고정 제공 구역 안의 조건 전체가 검수됨**을 뜻한다. 전체 공고·첨부 확보를 뜻하지 않는다. WHOLE_NOTICE는 추가로 whole_notice_complete=true가 필요하다. 불완전한 제공 구역 자체의 라벨링도 완료되지 않았으면 두 범위 모두 차단한다.

Gold와 후보는 근거를 가진 section의 `chunk_id + ':text'`를 source_field로 사용해야 한다. 좌표는 그 section의 Unicode code point / end-exclusive다. 기존 matching이 document_id 자체를 보지 않으므로 필드 이름을 문서별로 분리해 서로 다른 문서의 동일 좌표가 매칭되는 일을 차단한다. 원문 좌표를 전체 공고 좌표로 변환하지 않는다. 현재 Adapter Gold의 단순 `text`는 차단 상태이며, 검수 후 명시적인 좌표 이름 부여가 필요하다.

승인 패키지에 대해서만 다음과 같이 실행한다. 실행 직전에 같은 Preflight를 다시 수행하며 실패 시 metrics를 만들지 않는다.

```powershell
.venv/Scripts/python.exe tools/evaluate_new_condition_extraction.py --manifest <승인패키지/input_manifest.json> --out <새결과.json> --execute
```

## 재사용 정책과 평가 범위

기존 evaluate_condition_pipeline.py의 evaluate_conditions → match_conditions → semantic_signature/evidence_exact/_maximum_matching 및 prf를 그대로 호출한다. TP는 FULL만, PARTIAL은 FN 1 + FP 1이고 중복 후보는 별도 FP다. micro는 전체 TP/FP/FN 합계, macro는 정의 가능한 공고별 지표 평균이다. 해당 코드 해시가 바뀌면 manifest를 다시 검토해야 한다. 신규 조건 추출 전용 정책이며 기존 v1.1 final30 기준선의 승인·점수와 혼합하지 않는다.

1. 조건 탐지: 검수된 제공 원문의 원자 조건을 분모로 하는 strict 결과. 논리/자격 충족 성능과 구분한다.
2. 속성 분류, 3. 값/연산자, 4. 근거 정확성, 5. 적용 범위/기준일: 기존 결과의 field_accuracy 및 PARTIAL 차이로 진단한다. field_accuracy는 매칭된 쌍에 대한 진단이며 전체 조건의 독립 탐지 정확도가 아니다.

기존 semantic_signature가 비교하는 범위는 condition_type/category/field/operator/value/value_type/unit/reference_date_type/reference_date/applicability_scope다. v1.1의 fulfillment_phase/requirement_kind/temporal_constraint 전체 의미 평가는 이 정책의 점수 범위 밖이다. 이들을 비교했다고 주장하지 않는다. 미확정 값/연산자/구조화 불가 항목은 Preflight에서 차단한다. 미래 의무의 신청자격 판정은 별도 3값 평가 경로에서 준비한다.

기존 evaluate_condition_pipeline.py의 Preflight는 기존 패킷/논리 검수와 결합돼 있고 v1.1 분기는 실행 미구현으로 차단한다. evaluate_condition_pipeline_v11.py는 고정 final30 계약이다. 이 실행기는 신규 데이터의 조건-only Preflight를 별도로 구현하고 matching만 재사용한다. 기존 검수 절차/manifest를 위조하거나 우회하지 않는다.

검증: 합성 11건(완전/부분/누락/오추출/속성·연산자/근거/중복/검수·해시·scope 차단/재현성) 및 Adapter·기존 평가기 회귀 포함 57건 통과. 실제 신규 점수 없음. 기존 입력 재현성 실패 3건은 이 실행기로 해결되지 않으며 그대로 조사 대상이다.
