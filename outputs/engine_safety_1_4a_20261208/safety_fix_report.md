# 1-4A 판정 엔진 안전성 개선

## 구현

- 미변환 필수 조건과 dangling CONDITION_REF를 제거하지 않고 UNKNOWN으로 평가한다. 명시적 PREFERENCE는 기존 비자격 정책에 따라 논리식에서 제외한다.
- 명시된 전체 검수 여부는 JSON boolean `true`일 때만 인정한다. 논리 오류, 미변환 필수 조건, 명시되지 않은 완전성은 신청가능 판정을 막는다.
- Gold EXCLUSION의 기존 단일 반전 계약을 보존한다. AST NOT과 충돌할 때는 임의로 양쪽 중 하나를 지우지 않고 UNKNOWN으로 차단한다. v4 raw-positive 트리는 운영 bridge에 연결하지 않았다.
- 조건의 phase/role/scope/track 메타데이터를 bridge가 넘긴다. 사후 이행 의무는 신청 판정 목록에서 분리해 안내로 반환하고, 미래 이행 가능성은 현재 사실로 판정하지 않는다.
- 본문 우선 대체를 속성 비교에서 명시 범위 비교로 좁혔다. 범위가 같다는 자료가 없으면 구조화 조건을 유지한다.
- 동일 조건을 동일 문맥에서 여러 요건이 참조할 때 평가는 재사용하고 결과 목록은 한 건으로 집계한다. 요건별 occurrence는 남긴다. 같은 ID가 한 요건 안에서 서로 다른 scope를 가리키면 UNKNOWN 처리한다.

## R1–R8 상태

| 위험 | 상태 | 제한 |
|---|---|---|
| R1 미변환 필수 조건 제거 | 해결 | 누락 참조는 UNKNOWN placeholder 및 gate로 보존 |
| R2 미확정 논리 | 해결 범위 제한 | UNRESOLVED는 UNKNOWN. 독립 검수된 hard 불충족은 기존 정책 유지 |
| R3 제외 극성 | fail-closed | 명시적 Gold EXCLUSION은 한 번 반전. AST 충돌은 UNKNOWN이며 별도 계약 검토 필요 |
| R4 트랙·범위 | 부분 방어 | 메타데이터 보존 및 잘못된 hard fail 방지. 실제 트랙별 실행/중립값은 미지원 |
| R5 근거·완전성 gate | 해결 범위 제한 | local review 플래그를 엄격하게 검사. 외부 원문 전체 coverage 연결은 미완료 |
| R6 평가 단계 분리 | 방어 적용 | 사후 의무 안내 분리. 자동 상태 전이 없음. 혼합 phase 논리는 UNKNOWN |
| R7 본문 우선 범위 | 방어 적용 | 명시된 동일 범위만 대체. 속성 단위 기존 팀 정책과의 합의 확인 필요 |
| R8 대표 참조 집계 | 해결 범위 제한 | evaluator 내부 exact-context memoization 및 중복 결과 방지. 다른 서비스 집계기는 별도 확인 필요 |

## 검증

- 변경 전 전체 저장소 기준선: 1,654 passed, 36 skipped, 1 failed, 446 subtests passed. 실패 1건은 `train_plus_silver.jsonl` 생성물의 LF와 저장 파일의 CRLF 비교로, 엔진과 무관하다.
- 변경 전 엔진 관련 네 모듈: 88 passed.
- R1–R8 및 연계 기존 테스트: 186 passed, 30 subtests passed.
- 전체 저장소: 1,664 passed, 36 skipped, 1 failed, 446 subtests passed. 단일 실패는 SFT 생성 파일 LF와 저장 파일 CRLF 비교이며 변경 전 기준선에서도 발생했다.
- N06·N14는 별도 합성 트랙 문맥과 v4 구조만 확인했다. 모든 공고의 실행 준비 상태를 바꾸지 않았다.
- 공식 Gold 최종 재평가, 점수 산출, Gold 승격은 수행하지 않았다.
