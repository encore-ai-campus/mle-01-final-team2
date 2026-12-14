# Multi-Agent 실행 구조 및 병목 진단 (2026-12-14)

## 범위

- `multi-1214`의 현재 소스와 기존 오프라인 테스트를 조사했다.
- Golden Set, 운영 데이터, Neo4j 설정 및 임베딩 파이프라인은 사용하거나 변경하지 않았다.
- 서비스 모델/DB에 연결하는 성능 측정은 수행하지 않았다. 수치는 기존 fake provider 및 합성 fixture에서 확인되는 범위로 제한한다.
- 기존 미커밋 변경과 검수 자료는 보존했다.

## 실행 구조

```text
입력
  → input_guard (PII/정책 거부)
  → input_check (규칙 및 필요 시 LLM 자가 점검)
  → plan (규칙 라우팅, 애매할 때 LLM 분류, 실패 시 기본 경로)
  → run_agent (계획 순서대로 순차 실행)
  → reflect (결과에 따라 재계획, 최대 3단계)
  → finalize
```

| 에이전트/단계 | 역할 및 호출 조건 | 전달 정보와 근거 | 모델·검색·오류 흐름 |
|---|---|---|---|
| input guard/check | 모든 정상 요청의 선행 검사 | 질문, 프로필 | 체크 실패 시 계획·하위 에이전트 전에 응답 종료. 입력 체크는 조건에 따라 LLM 호출 가능 |
| router/plan | 규칙으로 eligibility, notice_qa, graph_query, definition, profile 경로 선택; 분류가 애매하면 router LLM; 실패 시 기본 경로 | 질문, 프로필 유무, 공고/지시어 해소 결과 | 계획은 최대 3단계. 강제 agent 지정은 해당 에이전트만 선택 |
| eligibility (`agent/graph.py`) | 신청 자격 질문 | 프로필·공고 범위 → judge 조건 판정 → 추적/정의/근거 검증 → 답변 | 여러 그래프 노드가 순차 실행. 공고 judge 경로에서 판정 엔진 실행. 모델이 없거나 실패하면 degraded 경로. 기존 판정 규칙 유지 대상 |
| graph_query (`agent/agents/graph_query.py`) | 그래프/관계 질의 또는 명시 라우트 | 공고 ID 및 Cypher 조회 결과·관계 근거 | Orchestrator 결과가 empty/held/degraded이고 다음 QA가 없으면 notice_qa 재계획 가능. Cypher 앱 미구성 시 `make_runners`에서 QA runner로 대체될 수 있음 |
| notice_qa (`agent/agents/notice_qa.py`) | 공고 내용 질의 | 범위는 지정 ID, 지시어 참조, 직전 eligibility/graph 결과의 최대 3개 후보. QA에만 대화 이력 전달 | 기본 CRAG v1. retrieve→grade→최대 1회 rewrite/retrieve→answer/abstain. v2는 설정 시 LLM 근거 등급 투표/refine 경로. 검색 오류는 실패 상태 이벤트로 남김 |
| definition | 용어/정의 질의 | 로컬/그래프 용어 자료 | 정의 부재 시 notice_qa로 재계획 가능 |
| profile | 프로필 요약 질의 | 사용자 프로필 | 템플릿 기반. 에이전트/LLM 호출 없이 응답 |

Orchestrator는 에이전트를 순차 실행한다. 이는 앞 단계에서 얻은 판정 후보/공고 ID를 다음 QA 범위에 전달하는 의존성을 반영한다. 그래프 조회 후 QA 조회도 목적·인덱스가 다른 작업이므로 현재 근거만으로 중복 검색이라 볼 수 없다. 한편 QA 자체의 rewrite는 약한 근거를 보완하기 위한 명시적 최대 1회 재검색이다.

## 계측 및 기준선

| 항목 | 현재 측정 가능성 | 확인된 범위/제약 |
|---|---|---|
| agent 호출 횟수·순서 | 가능 | `agent` start/end 이벤트와 `done.agents/runs`; 오케스트레이션 테스트가 실제 순서/분기 검증 |
| 검색 호출·방식·결과·시간 | 부분 가능 | QA retrieval 이벤트에 query, mode, elapsed_ms, scope, chunk ID/순위/점수 기록. graph_query도 retrieval 이벤트 제공. `service_metric_adapter.py`가 이벤트를 보존 |
| LLM 호출 횟수 | 테스트/관측기에서 부분 가능 | CRAG v2 fake router 테스트는 역할별 generate 횟수를 직접 검사. 일반 Run의 표준 결과에는 모든 provider 호출 수가 보장되지 않음 |
| 재시도·fallback | 부분 가능 | `LLMRouter`는 역할 provider chain, circuit breaker, fallback_depth/tried를 관측기에 기록. Orchestrator `done`은 마지막 provider 요약만 제공하며 표준 metric contract의 필드로 항상 연결되진 않음 |
| 단계/전체 시간 | 가능 | Orchestrator `done.timing`에 total, first token, stage별 ms. 검색 이벤트에 개별 검색 시간. mock 테스트는 값의 존재/순서만 검증하고 성능 분포는 만들지 않음 |
| 토큰/비용 | 제한적 | Provider completion usage 및 observability에 존재할 수 있으나 전체 agent run에 통합되어 있지 않음. fake 테스트는 실제 비용/토큰 기준선이 아님 |
| fallback 및 실행 실패 | 가능 | `done.failures`, agent 종료 outcome, 검색 error 이벤트, 검색 실패를 기록하는 service adapter 존재 |

기존 mock 검증에서 `tests/test_notice_qa_crag.py`의 근거 부족 사례는 CRAG v2 설정에서 route grade 2회와 rewrite 후 grade 1회, 총 3회의 fake `generate` 호출을 확인한다. 검색은 rewrite 이전/이후 두 차례 진행하는 의도된 경로이며 무제한 반복은 없다. 같은 파일의 `GRADE_VOTES=2` 사례는 rewrite 없이 route grade 두 차례를 확인한다. 실제 외부 모델 호출, latency, token, 비용은 이 수치에 포함되지 않는다.

## 재현 테스트

실행 명령:

```powershell
$env:LANGFUSE_ENABLED='0'
.venv\Scripts\python.exe -m pytest tests/test_orchestration.py tests/test_notice_qa_crag.py tests/test_notice_qa_final_grade.py tests/test_graph_query.py tests/test_agent.py -q
```

결과: **118 passed, 24 warnings, 8 subtests passed (7.09s)**. 네트워크/운영 의존성을 가진 외부 모델 기준선이 아니라 선택 오프라인 테스트 결과다. 24개 경고는 FastAPI `on_event` deprecation이다.

테스트에서 재현/검증된 동작:

- 자격 판정 후 QA 실행 시 판정 후보 공고로 검색 범위를 제한하고 순서를 유지한다.
- graph_query가 empty/held/degraded이면 지정 공고를 범위로 QA 재계획한다.
- 그래프 결과 공고 ID는 중복 제거 후 최대 3개로 QA에 전달한다.
- profile 요약은 agent runner/LLM을 호출하지 않는 템플릿 경로다.
- CRAG v2의 근거 부족 rewrite 상한 및 다중 grade 투표 횟수가 테스트에서 검증된다.
- grading LLM 실패 또는 후보 ID 누락·중복·미등록 시 규칙 grade fallback을 수행한다.
- graph 조회 실패/결과 없음 후 QA 재계획은 테스트에서 검증된다.

## 병목 및 개선 후보

아래에서 “관찰”은 코드/테스트로 확인된 사실이며 “잠재 문제”는 운영 영향이 아직 측정되지 않은 항목이다.

| 우선순위 | 대상 | 확인 근거 및 문제 | 최소 개선안 | 정확도 영향 / 난이도 / 위험 |
|---|---|---|---|---|
| P1 계측 | `agent/llm/router.py`, `agent/orchestrator.py`, `tools/service_metric_adapter.py` | **관찰:** provider 시도와 usage는 observability span에 있고 Run 이벤트는 검색 시간/agent 실행은 기록한다. **잠재:** 이 데이터가 하나의 Run/Case 결과로 항상 합쳐지지는 않아 호출 수·재시도·토큰 비교가 불완전 | 기존 span 및 metric adapter의 확장점으로 역할별 시도 수, 성공 provider, usage를 연결. 별도 평가기 재구축 금지 | 판정 영향 없음 예상 / 낮음~중간 / 낮음. 스키마 호환성 검토 필요 |
| P1 라우팅 fallback 확인 | `agent/orchestrator.py: make_runners` | **관찰:** cypher 앱이 없으면 graph_query가 notice_qa runner를 참조한다. 구성 누락 때 agent 이름과 실제 작업이 달라질 가능성이 있음. 직접 발생 테스트는 alias만 확인하고 운영 오류를 입증하지 않음 | startup 진단에 runner 구성/출처를 표시하고, 테스트에 graph_query 경로가 QA fallback임을 식별하는 assertion 보강 | 판정 정확도 직접 영향 낮음, 작업 의미에는 영향 가능 / 낮음 / 중간 |
| P2 호출 수집 | `agent/agents/notice_qa.py` CRAG v2 | **관찰:** GRADE_VOTES만큼 동시 route grade 호출, 근거 부족 시 rewrite 후 재검색. 고정 상한은 존재. **미확인:** 운영 질의에서 빈번성·지연 비중 | 합성 fixture에서 검색 수, route call 수, 실패/재시도, latency를 이벤트로 계측해 호출 분포 확인. vote 수 조정은 승인 라벨 평가 이후 | 수 변경 시 근거 선택/정확도 영향 가능 / 낮음 / 중~높음. 공식 평가 전 정책 변경 금지 |
| P2 응답 시간 분해 | Orchestrator 및 각 agent 이벤트 | **관찰:** agent 총 stage 시간과 QA 검색시간은 존재. **잠재:** agent 내부 모델 호출·graph query 세부 지연은 모든 경로에서 동일한 필드로 노출되지 않음 | 현재 trace를 활용해 route/grade/answer 및 graph query별 timing을 선택적으로 기록 | 의미 변경 없음 / 중간 / 낮음 |
| P3 컨텍스트 비용 | `agent/orchestrator.py`, `agent/agents/notice_qa.py` | **관찰:** history는 QA에만 전달, 검색 context 상한 6, retrieve top_k 8, 후속 후보 상한 3. **미확인:** 실제 prompt 토큰 및 잘린 이력 영향 | mock token-count가 아닌 provider usage 포함한 승인된 비-Golden synthetic 실행에서 분포를 측정 | 자르기/요약 변경은 정확도 영향 가능 / 중간 / 중간. 측정 전 최적화 보류 |
| 제외 | 임베딩/검색 알고리즘/판정 기준 | 이번 범위에서 성능 병목을 측정하지 않았고 담당·보호 범위임 | 변경하지 않음 | 별도 소유자/공식 평가 필요 |

## 후속 순서

1. 기존 observer와 `service_metric_adapter.py`가 Run/Case 기준으로 agent·retrieval·LLM 시도/usage를 연결하는지 확인하고 부족한 필드만 추가한다.
2. 고정 합성 케이스로 profile, eligibility→QA, graph→QA, rewrite, grade fallback 각각의 이벤트 수와 단계 시간을 기록한다. 실제 운영 모델 기준과 mock 기준을 별도로 표기한다.
3. graph_query runner 대체 설정과 실패·fallback 이벤트가 최종 응답에서 식별되는지 회귀 검증한다.
4. 지연/토큰 상위 경로를 확인한 뒤에만 호출 축소나 병렬화 후보를 평가한다. 데이터 의존 단계는 병렬화하지 않는다.
5. 판정·검색·투표 정책을 바꾸는 최적화는 Golden Set 승인 후 별도 공식 평가로 검증한다.

## 제한 및 결론

실제 서비스에서 중복 검색, 불필요한 모델 호출, timeout 병목 또는 토큰 과다 사용이 재현되었다고 확인할 근거는 없다. 확인된 구조적 사실은 QA의 한 번 제한된 rewrite, v2 grade vote 호출, 순차적 의존 단계, graph_query 미구성 시 runner alias, 그리고 호출 단위 계측과 Run 결과 연결의 간극이다. 이번 진단에서 제품 코드/평정 로직은 수정하지 않았으며, 공식 성능 수치도 산출하지 않았다.
