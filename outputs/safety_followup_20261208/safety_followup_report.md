# 1-4A 보완: 안전성 잔여 문제 후속 보고서

## 변경 내용

- 미확정(assumed/unresolved) 결합에서는 hard 조건의 UNSAT만으로 공고 탈락을 만들지 않습니다. 독립 필수성이 확인된 조건의 hard UNSAT와 검수된 explicit AND의 hard UNSAT는 기존 정책대로 `NOT_ELIGIBLE`입니다.
- 논리 root에 연결되지 않은 미변환 필수 조건을 별도 `UNKNOWN` 요건으로 보존합니다. 여러 미확정 조건을 추정 AND로 합치지 않으며, `PREFERENCE`는 별도 제거 정책을 유지합니다.
- 빈 Gold 조건, 전체 변환 실패, 논리 파일 부재/공백, false eligibility gate 및 잘못된 논리 트리는 `ELIGIBLE`이 되지 않도록 gate 처리합니다.
- 같은 ID가 평가 문맥 충돌을 일으키면 최종 `conditions`와 요건 집계 모두 `UNKNOWN`을 반환하고 occurrence를 보존합니다.
- 본문 우선 적용은 검수된 명시적 논리, 검증된 근거·역할, 동일한 전체 적용 범위 등 보수적 조건을 요구합니다.

## R2 정책 변경 및 팀 합의 필요

기존 테스트는 근거 없이 assumed AND로 묶인 요건 중 hard UNSAT가 있으면 `NOT_ELIGIBLE`을 허용했습니다. 이를 수정해 assumed 요건 묶음(UNSAT+SAT, UNSAT+UNKNOWN, SAT+SAT)은 모두 `NEEDS_CHECK`입니다. 독립 필수성이 검수로 입증된 요건과 explicit AND/OR 동작은 유지합니다. 기대값 변경은 정책의 의미 변경이므로 팀 합의가 필요합니다.

## R1-R8 회귀 테스트 경로

- 신규 종합 안전성 테스트: `tests/test_engine_safety_1_4a.py`
- 기존 3값 논리 및 R1-R8 테스트: `tests/test_three_valued_logic.py`
- Gold bridge / R1-R8 테스트: `tools/test_graphrag.py`
- 검수 요건 큐 회귀: `tests/test_requirement_review_queue.py`
- assumed 논리 회귀: `tests/test_entity_rule_audit.py`
- API 및 재검토 회귀: `tests/test_review_api.py`, `tests/test_rule_recheck.py`

## 검증 결과

- 집중 회귀: 211 passed, 30 subtests passed.
- 전체 저장소: 1,669 passed, 36 skipped, 446 subtests passed, 1 failed.
- 유일한 실패는 `tools/test_silver_v2_and_synthetic.py::WriteSftTests::test_default_file_unchanged_and_extra_appended`입니다. 생성 파일의 LF와 저장 파일의 CRLF 바이트 차이이며 엔진 변경과 무관한 기존 이슈입니다. SFT 데이터는 수정하지 않았습니다.
- `git diff --check` 통과.

## 해결 제한 및 잔여 위험

- 트랙 일치/불일치/미선택은 모두 보수적으로 UNKNOWN입니다. 트랙별 실제 실행 기능은 아직 없으므로 실행 성공으로 주장하지 않습니다.
- N06/N14는 구조 검사만 수행했습니다. 실제 판정 실행 준비 완료로 분류하지 않습니다.
- 본문 우선 정책의 적용 범위를 속성 일치에서 전체 적용 범위·역할·근거 일치로 좁혔습니다. 기존 팀 정책과 차이가 있으므로 팀 검토가 필요합니다.
- Gold 전체 근거 완전성을 외부 원문까지 자동 증명하지는 않습니다. 신뢰할 수 있는 검수 메타데이터가 필요합니다.

운영 Gold, 평가셋, v4 전체 후보, 공식 점수 및 신규 프로필 속성은 변경·적용하지 않았습니다. SOURCE_INSUFFICIENT 23건, N02/N08 HOLD, N17-C05 보류를 유지했습니다.
