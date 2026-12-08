# 조건 사실 매핑 보정 보고서

기존 1-4B 매핑과 v4 입력은 보존하고 별도 v2 파일을 생성했다. 기존 매핑의 `notice.track_selection` 42건은 전부 적용 범위 사실로만 기록하고, 실제 자격 사실과 분리했다. 트랙 선택만으로 자격을 충족시키지 않는다.

## 주요 판정

- 휴업/폐업은 신청 기준일과 상태가 명시된 조건만 프로필 운영 상태 enum 집합(`SUSPENDED`, `CLOSED`)과 연결한다. 제외 조건에서는 원시 상태를 한 번 반전한다.
- 국세와 지방세는 별도 fact ID를 사용한다. 한 문장에 함께 제시된 경우 논리 관계가 검수 자료로 확정되지 않았으므로 자동 실행하지 않는다.
- 법적 형태와 기업 규모, 가업승계 진행과 승계 의사는 서로 다른 사실이다. 자동 의미 연결이 불명확한 후보는 보류한다.
- 신청자 선언은 출처 플래그에 표시되며, 이 조건 실행에서는 정부 확인 사실만 허용한다. 미입력·충돌·오류·기준일 불명·미해당은 UNKNOWN이다.
- 신청 자격 원자 조건 수준의 테스트만 수행했다. 공고 논리, 트랙 전체 자격, Gold 연결 및 공식 재평가는 수행하지 않았다.

## 상태별 건수

- NEEDS_REVIEW: 118
- RUNTIME_SUPPORTED: 2

## Mapping comparison

- Semantic fact IDs corrected: 58 of 120; retained: 62.
- All 42 previous track_selection mappings are now scope-only.
- Two actual v4 atomic conditions are runtime-supported; other mappings remain blocked or under review.
