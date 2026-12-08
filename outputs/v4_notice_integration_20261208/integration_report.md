# 1-5 격리된 v4 공고 판정 통합

## 결과와 실행 범위

기존 20개 공고를 읽기 전용으로 로드해 85개 합성 프로필 시나리오를 실행했다. 전체 공고 판정은 ELIGIBLE 0, NOT_ELIGIBLE 0, NEEDS_CHECK 85다. 원자 또는 하위 그룹이 충족되더라도 완전성 미확정 공고의 신청가능 판정을 허용하지 않는다. 실제 기관 검증이나 최종 성능 평가를 수행한 결과가 아니다.

서버 binding registry 19개(profile 2, 객체 7, 잔여 속성 10)는 ID 충돌 없이 통합됐다. 기존 scalar 경로를 포함해 35개 고유 원자 ID의 평가 함수를 호출했으며, 24개 ID에서 충족/불충족 결과를 재현했다. 함수 호출 35개와 등록 binding 19개, 입력으로 결과를 확정한 24개를 구분한다. binding 19개의 상위집합이 scalar 지원 전체를 뜻하지는 않는다.

기존 application_root 고유 참조 254개 및 development_required 차단 ID 187개를 입력에서 재계산했다. 그중 17개는 통합 경로에서 호출 및 SAT/UNSAT까지 재현됐고 170개는 개발 차단이 남았다. 이 해소는 원자 실행 기능 기준이며 공고 완전성이나 Gold 승격을 뜻하지 않는다. 동일 ID 문맥 충돌 6개를 사전 차단했고, 이 중 기존 개발 차단 목록 밖의 신규 차단 ID는 V4A:3E4C017A81EECCD3916420AA다. 정확한 ID 목록은 coverage_comparison.json에 있다.

## 판정 구조

v4_notice_runner는 기존 scalar evaluator, profile_fact_bindings, object_fact_evaluator, remaining_attribute_evaluator 및 v4_track_runner의 어댑터·검증 함수를 재사용한다. 공통/트랙 자격·제외·예외·미확보 근거 영역을 구분한다. 원자 상태는 raw_predicate_status와 자격 상태를 별도로 저장하며, 제외는 검수된 복합 섹션의 raw 논리를 평가한 뒤 전체를 한 번 반전한다. 객체 그룹의 원자는 그룹 평가에서 한 번 산출한 캐시에 연결하고 그룹 결과를 별도 필수 조건으로 중복 가산하지 않는다.

전역 사전 검사에서 누락·다른 공고/트랙 참조, AST 오류, 동일 ID의 극성/객체/단계 문맥 충돌을 기록한다. 미참조 필수 원자도 보고한다. 선택되지 않은 트랙의 원자는 평가하거나 집계하지 않는다. 선택 정책은 자동 확정하지 않는다. 기존 application AST가 여러 트랙과 공통 영역을 섞고 있어 선택 트랙의 치환 범위가 구조적으로 명시되지 않으면 공고 root는 UNKNOWN이다. 해당 트랙의 검수 섹션 자체는 별도로 실행한다.

명시된 논리만 실행하고 미확정 공통 루트들을 AND로 합치지 않는다. ELIGIBLE은 입력·근거·AST·관계·완전성·HOLD·미참조 원자·미확보 근거 gate를 모두 통과해야 한다. NOT_ELIGIBLE은 검수된 hard 논리 실패 또는 명시적으로 독립된 hard 필수 실패만 허용한다. hard/soft 혼합 그룹을 hard 실패로 승격하지 않는다. 실제 v4 공고 20건의 전체 검수/완전성 플래그는 모두 false로 보존됐다.

## 개별 공고 검증

- N02: 같은 사업장 499㎡ 충족, 500/501㎡ 불충족. 제조기업 및 소속 관계를 별도 기업 ID로 검증한다. 원자 4개의 결과가 N02-SRC-005 섹션에 연결되고 HOLD 때문에 공고 판정은 NEEDS_CHECK다.
- N04: 승계 진행 OR 의향 중 하나가 충족되면 기존 중소기업 조건과 결합한 검수 섹션을 충족한다. 둘 다 불충족이면 섹션 불충족이지만 soft 실패를 공고 신청불가로 승격하지 않는다.
- N06/N14: 실제 선택 트랙별 검수 섹션만 실행하고 다른 트랙 원자를 평가 목록에서 격리했다. 미입력·수동 판단·상위 관계 미확정은 UNKNOWN이다.
- N11: 연구조직 ID와 기업 소속 사실을 요구한다. 같은 조직의 KOITA 발급기관·유효기간만 연결한다. 만료·조직 불일치·소속 미확인은 UNKNOWN이다.
- 실제 납세 binding이 있는 공고에서 국세/지방세의 네 가지 조합 및 국세 미입력을 실행했다. 각 원자는 raw 상태와 제외 자격 상태를 따로 기록하고 기존 검수 AST의 결합을 유지했다.
- N03 휴업/폐업은 서버 검증 해시가 있는 ACTIVE/SUSPENDED/CLOSED 및 미입력 시나리오로 기존 binding 경로를 회귀 검증했다.

## 공통 사실 정책과 의미 변경

fact_policy.py가 모든 사실 기반 평가의 출처·유효기간·열거값 검증을 담당한다. 구체 범위의 AS_OF_UNKNOWN/CONFLICT/INVALID 또는 기준일 미입력 사실이 일반 사실로 대체되지 않게 resolver를 보완했다. 법적 형태·승계·운영 상태 등 Enum은 자료형을 먼저 검사하고 허용값을 비교한다. 잘못된 열거값과 만료된 일반 사실/인증 사실은 UNSATISFIED가 아니라 UNKNOWN이다. 연구조직도 research_org.enterprise_id로 신청 기업 소속을 확인한다.

잔여 속성 binding 10개는 후보 전체 SHA-256에 근거·범위·극성·기대값을 고정하고 허용 출처를 각각 선언한다. profile binding의 기존 GOVERNMENT_VERIFICATION 제한은 유지한다. 객체/잔여 속성 binding은 신청자 선언을 명시적으로 허용하되 기관 검증과 구분한다. GOVERNMENT_VERIFICATION은 API 문자열이나 server_verified Boolean만으로 인정하지 않으며 API 모델에 없는 Profile.verified_fact_hashes의 서버 해시를 확인한다. 기존 scalar Profile 입력은 기존 선언 입력 의미를 유지한다.

이 요청에 따른 기대값 변경은 API의 정부확인 라벨만 있는 사실을 UNKNOWN으로 바꾼 것과 만료 인증의 UNKNOWN 처리다. 정상 기관 검증 fixture에는 서버 검증 해시를 추가했고 N11 fixture에는 기업 소속 사실을 추가했다. 테스트를 완화한 것이 아니라 요청된 신뢰/시점 계약에 맞춰 구분했다. R2/R7 정책 합의 상태는 변경하지 않았다.

## 산출물과 재현

run_integration.py로 재현한다. notice_execution_results.jsonl은 20개 baseline 및 선택 트랙·객체·납세·승계 시나리오와 각 원자의 근거를 포함한다. completeness_matrix.csv는 공고별 완전성 검증표, coverage_comparison.json은 254/187 기준의 ID별 비교, remaining_blockers.jsonl은 잔여 ID·사유·근거다. 검증 함수 호출은 지원/실행 시도이며 UNKNOWN을 자동 해결로 세지 않는다.

관련 회귀 명령은 `.venv\Scripts\python.exe -m pytest -q tests/test_v4_notice_integration.py tests/test_v4_profile_fact_bindings.py tests/test_profile_fact_evaluator.py tests/test_object_fact_evaluator.py tests/test_v4_track_execution.py tests/test_remaining_attribute_evaluator.py tests/test_profile_fact_contract.py tests/test_engine_safety_1_4a.py tests/test_three_valued_logic.py tests/test_api.py`다. 전체 명령은 `.venv\Scripts\python.exe -m pytest -q`다. 최종 결과는 validation.json 및 pytest_full_final.txt에 기록한다.

## 잔여 차단과 후속 판단

프로필 사실 미입력/미지원, 정성 판단, 외부 근거 부족, 업종/지역/법적 범위, root 관계와 트랙 치환 범위, 동일 ID 문맥 충돌 및 미참조 필수 원자가 남았다. 완전성 미확정 20개 공고의 공식 Gold 확정 준비 완료로 해석할 수 없다. 1-6에서는 해당 근거와 논리를 검수하고 완전성 gate의 독립 증거를 확보해야 한다. N02/N08 HOLD, N17-C05 보류, SOURCE_INSUFFICIENT 23건, R2/R7 합의 대기는 보존했다. 운영 API 연결과 공식 Gold·평가셋·v2/v3/v4 원본 수정, 최종 성능 평가는 수행하지 않았다.
