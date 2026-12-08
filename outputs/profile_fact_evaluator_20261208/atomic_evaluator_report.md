# 원자 조건 평가 보고서

기존 `Profile`과 요청 계약은 선택형 `fact_contract` 확장으로 유지했다. 조건별 서버측 allowlist binding만 사용하며, 요청 데이터의 binding 필드는 무시한다. 조회 정책은 API 모델과 evaluator가 공통 resolver를 사용한다. 적용 순서는 공고 전용 사실이 공통 사실보다 우선하고, 해당 공고 안에서는 트랙 전용 사실이 공통 범위 사실보다 우선한다. 승리 범위에 CONFLICT/INVALID 등 미확정 상태가 있으면 더 넓은 범위로 fallback하지 않는다. 같은 범위에서 복수 사실 또는 복수 객체가 모호하면 UNKNOWN이다.

## 실제 v4 조건 연결 결과

- `V4A:37C485EF55D1BEE83408A37B` — 신청일 현재 휴업 (`SUSPENDED`); 근거 `- 신청일 현재 휴업 또는 폐업 중인 업체`, `BIZINFO:PBLN_000000000126184#att_exclusion@f0-297:0`, 10–33.
- `V4A:F7815EA90C7BCAC0735FEF2C` — 신청일 현재 폐업 (`CLOSED`); 같은 인용 근거 및 좌표.
- 각 조건의 상태 재현: 제외 사실 일치 → UNSATISFIED, ACTIVE → SATISFIED, 사실 누락/충돌 → UNKNOWN. v4 원자 조건 adapter와 실제 evaluator 경로를 거쳤으며 Gold 연결은 없다.
- 두 원자 조건은 각각 휴업과 폐업 하나씩 평가한다. 휴업 OR 폐업 관계를 공고 논리 트리에 연결하는 전체 트랙/공지 실행은 수행하지 않는다.

## 범위 및 차단 사항

- 합성 조건 회귀는 `test_profile_fact_evaluator.py`, 실제 v4 ID·원문 연결 검증은 `test_v4_profile_fact_bindings.py`에 분리했다.
- 세금 AND/OR, 법적 분류 세부 체계, 트랙별 AST 실행, 사업장 객체 결합은 차단 상태로 유지한다.
- N02/N08 HOLD, N17-C05 Gold 보류, SOURCE_INSUFFICIENT 23건 및 R2/R7 정책 합의 대기 상태를 유지한다.

세부 상태와 실제 조건별 3값 결과는 CSV/JSONL 및 `artifact_validation.json`에 기록했다.
