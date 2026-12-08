# 1-4C-4 객체 및 인증 제한 실행

실제 v4 후보 7개를 서버 소유 SHA-256 binding으로 고정하고 원문 좌표·인용·해시를 검증한 뒤 실행한다. 프로필의 객체 ID는 호출자가 명시하며 객체를 자동 선택하지 않는다. 후보 원본과 운영 API는 변경하지 않았다.

## 지원 범위

- N02-SRC-005: 제조기업, 공장등록증명서, 제조시설 면적 LT 500 M2, 건축물 용도 FACTORY/MANUFACTURING_PREMISES. 기업 ID와 신청 사업장 ID를 각각 명시한다.
- N11-SRC-002: 연구소/전담부서 종류와 동일 연구조직의 KOITA 인정. 인증 사실은 종류별 fact ID, 발급기관, 대상 객체, 기준일, 유효기간을 갖는다.
- 인증 유효기간 종료일은 포함한다. 기간 또는 기준일 불명은 UNKNOWN, 명시적 미보유는 UNSATISFIED이다.
- 기존 프로필 사실 envelope를 재사용하며 nested dict나 임의 Boolean 조건을 추가하지 않았다. 신규 입력은 기존 value/object_id/object_type/issuer/valid_from/valid_until 필드를 사용한다.
- 실제 v4 추가 binding 0→7개. 합성 fixture의 임시 ID는 실제 지원 건수에 포함하지 않는다. 기존 휴업/폐업 2건과 트랙 scalar 경로는 보존한다.

## 결과

execution_results.jsonl에 실제 후보와 합성 프로필의 제한 실행을 기록했다. N02 499㎡는 SATISFIED, 500/501㎡는 UNSATISFIED, 다른 사업장 속성 혼합은 UNKNOWN이다. N11 종료일 당일은 SATISFIED, 전일 만료는 UNSATISFIED, 유효기간 미입력은 UNKNOWN이다. 이는 대상 하위 논리의 결과이며 공고 전체 신청 가능 판정이 아니다. N02 HOLD는 그대로 반환한다.

## 실행기 최소 보완

공통 track=None을 선택 트랙에 포함할 수 있게 했고, 여러 공통 영역의 미확정 관계를 임의 AND로 합치지 않는다. TRACK_EXCLUSION은 별도 검수 섹션의 복합 제외 루트로 실행하여 결과를 따로 제공한다. 차단 원자는 evaluator 호출 없이 UNKNOWN이다. 실제 로더는 index_atoms로 중복 ID를 거부한다. hard/soft 혼합 그룹은 hard 판정을 확정하지 않는다.

## 신뢰 및 잔여 차단

새 객체 binding의 GOVERNMENT_VERIFICATION은 사용자 라벨이나 server_verified Boolean으로 승인하지 않으며, 별도 서버 검증 해시 집합이 있어야 한다. 신청자 선언은 선언값 비교로만 사용하며 기관 검증으로 승격하지 않는다. 기존 휴업/폐업 경로의 server_verified 표시는 API 스키마에서 허용하지 않는 내부 표시이며, 새 객체 경로는 이를 재사용하지 않는다.

객체 선택 API, 주소 정규화 및 지역 포함관계, 인증 전체 종류에 대한 포괄 binding, 영구 인증의 유효기간 생략 정책, 공통·트랙·제외 영역 간 미확정 결합은 후속 작업이다. 소재지는 명시적 문자열 EQ/IN 비교 인터페이스까지만 제공하며 실제 지역 v4 binding 지원 건수에는 포함하지 않는다. KOITA 인정을 법적으로 추론하거나 기관 확인을 자동 생성하지 않는다.

Gold·평가셋·v2/v3/v4 및 HOLD·SOURCE_INSUFFICIENT·R2/R7 상태는 protected_before/after.json의 전후 파일별 SHA-256으로 검증한다. N02/N08 HOLD, N17-C05 보류, SOURCE_INSUFFICIENT 23건, R2/R7 합의 대기 상태를 변경하는 실행 경로는 없다. 운영 API 연결 및 공식 점수 평가는 수행하지 않는다.

테스트 명령: `.venv\Scripts\python.exe -m pytest -q` 및 객체·트랙·binding·안전성 관련 선택 테스트. 최종 결과는 validation.json과 pytest_full.txt를 참조한다.
