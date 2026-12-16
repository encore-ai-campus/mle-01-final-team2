# Multi-Agent 입출력·상태 전달·도구 호출 시험 · 2026-12-16

강사 가이드 "에이전트별 입력, 출력, 상태 전달, 도구 호출 검증"에 맞춰 시험 파일을 하나 더 만들었다.

- 시험 파일: `tests/test_agent_contracts.py` (26개, CI `tools-tests`에 넣음)
- 기준 명세: `docs/plan/SPEC_멀티에이전트_역할입출력_하이브리드검색구조_v0.1.md` §2.1(에이전트별 입출력), §2.3(단계 사이 전달)
- 실행: `python -m pytest tests/test_agent_contracts.py tests/test_orchestration.py tests/test_agent.py -q` → 103개 통과

## 어떻게 시험했나

- 모델과 외부 저장소는 모두 가짜로 바꿨다. 네트워크·GPU·Aura·Supabase·OpenAI·vLLM을 쓰지 않는다.
- 가짜는 "누가, 몇 번, 어떤 인자로 불렀는지"를 남긴다(spy). 판정 함수, 하이브리드 검색기, 용어 사전, Cypher 작성 모델, 그래프 저장소 다섯 가지다.
- 두 층으로 본다.
  - 슈퍼바이저 층: 하위 에이전트를 가짜로 두고, 노드가 상태에 쓰는 키와 하위 에이전트가 받는 요청을 본다. 노드 단위 기록은 LangGraph `stream_mode="updates"`로 받았다.
  - 하위 에이전트 층: 실제 하위 그래프(판정·공고 질의·정의·그래프 질의)를 그대로 쓰고 그 안의 도구만 가짜로 바꿨다.
- 기존 시험 도우미(`tests/test_orchestration.py`의 가짜 임베딩·검색기·`FakeGuardRouter`)를 그대로 가져다 썼다.

## 노드·에이전트별 계약과 시험

| 노드/에이전트 | 입력(읽는 것) | 출력(상태에 쓰는 것·이벤트) | 도구 | 실패 처리 | 시험 |
|---|---|---|---|---|---|
| input_guard | question | reason_code, outcome, tools_used | 정규식 가드 | 걸리면 reply_template → finalize, 계획·도구로 가지 않음 | `TestNodeStateContract.test_blocked_path_writes`, `TestBlockedInputNeverReachesTools.*` |
| input_check | question | (수상할 때만) reason_code, reply_code, outcome, failures, tools_used | 모델 self-check(route 역할) | 모델 장애면 막음(GUARD_UNAVAILABLE 문구, outcome=degraded) | `TestFailureHandling.test_guard_model_down_fails_closed`, `TestBlockedInputNeverReachesTools.test_model_block_calls_no_tool` |
| plan | question, profile, notice_id, agent, history, last_notice_ids | plan, route_method, intent, step, ref_ids, (ref_how), route 이벤트 | 규칙 → 애매하면 분류 모델 | 분류 모델 장애면 기본 계획(공고 지목 없음 → eligibility, 있음 → notice_qa) | `test_chain_node_order_and_writes`, `TestFailureHandling.test_route_model_down_uses_default_plan`, `test_history_and_reference_reach_notice_qa` |
| run_agent → eligibility | question, include_closed, profile, notice_id, top, ask_count, defer_content | last, runs, carry(불가 빼고 상위 3개), eligibility_verdicts | 판정 함수(search_candidates) 1회 | 판정 함수 예외 → SERVICE_DEGRADED, 뒤 notice_qa는 범위가 없어 건너뜀 | `TestStateHandoff.test_plan_to_eligibility_to_notice_qa`, `TestToolCalls.test_eligibility_then_qa_tools`, `TestFailureHandling.test_judge_exception_inside_eligibility` |
| run_agent → notice_qa | question, include_closed, notice_ids(지목 > 지시어 > carry > 없음), eligibility_verdicts, (history, assumed) | last, runs, retrieval·citation·token | 하이브리드 검색(search_detailed) | 검색 예외 → mode=error, 근거 없이 답하지 않음(held, NO_EVIDENCE) | `test_screen_notice_wins_over_carry`, `TestToolCalls.test_notice_qa_scope_without_carry_uses_open_ids`, `TestFailureHandling.test_retriever_exception_inside_notice_qa` |
| run_agent → definition | question, include_closed | last, runs, definition 이벤트 | 용어 사전 조회 1회 | 사전에 없음 → NO_DEFINITION → reflect가 notice_qa 덧붙임. 설명 모델 없어도 정의 원문은 냄 | `TestStateHandoff.test_definition_request_and_replan`, `TestToolCalls.test_definition_lookup_called_once`, `TestFailureHandling.test_answer_model_down_keeps_definition` |
| run_agent → graph_query | question(내용 질문이 뒤에 있으면 공고 찾는 부분만), include_closed, notice_id | last, runs, done.notice_ids → carry(G3(a)) | Cypher 작성 모델 1회, 그래프 조회 1회 | 모델 장애 → degraded, 그래프 조회 없음, notice_qa로 넘어감. 그래프 저장소 장애 → CYPHER_FAILED, notice_qa로 넘어감 | `TestStateHandoff.test_graph_query_ids_handoff_g3a`, `TestToolCalls.test_graph_query_tools_and_handoff`, `test_graph_query_passes_screen_notice`, `TestFailureHandling.test_cypher_model_down_falls_back_to_notice_qa`, `test_graph_store_down` |
| run_agent(공통) | plan, step | 하위 done은 밖으로 안 내고 agent(end)로 바꿈, token에 agent 이름 붙임 | — | 하위 예외·done 누락 → banner SERVICE_DEGRADED, outcome=failed, failures에 이름, 뒤 단계 안 부름 | `TestFailureHandling.test_runner_exception_becomes_failed`, `test_runner_without_done_becomes_failed`, `test_profile_and_failure_paths_writes` |
| reflect | last, plan, step, carry, runs | plan(재계획), step, (outcome=`__end__`) | — | 실패·되묻기면 멈춤 | `test_chain_node_order_and_writes`, `test_no_candidates_skips_notice_qa` |
| profile | profile | last, runs, token(source=template) | 없음 | — | `test_profile_and_failure_paths_writes` |
| reply_template | reason_code, reply_code | outcome, token(source=template) | 없음 | — | `test_blocked_path_writes` |
| finalize | runs, plan, tools_used, failures | outcome, done 이벤트 1회(runs·tools_used·timing 포함) | — | — | `test_plan_to_eligibility_to_notice_qa` |

노드가 쓰는 키는 `OrchState`에 선언된 키 안에 있어야 하고, 위 표에 없는 키를 쓰면 시험이 실패한다(`NODE_WRITES`). 하위 에이전트가 받는 요청 키도 같은 식으로 묶어 두었다(`ELIG_KEYS`·`QA_KEYS`·`DEF_KEYS`·`GRAPH_KEYS`). 코드에서 키를 늘리거나 빼면 명세와 이 시험을 같이 고친다.

## 결과

- 26개 모두 통과. 기존 시험(`test_orchestration`·`test_agent`)과 합쳐 103개 통과.
- 운영 코드는 바꾸지 않았다. 시험 중 계약과 다르게 움직이는 곳은 찾지 못했다.

## 참고할 점

- graph_query 워커가 통째로 예외를 내면(Cypher 앱 자체가 죽으면) 다른 워커처럼 outcome=failed로 끝나고 notice_qa로 넘어가지 않는다. 모델·그래프 저장소 장애는 Cypher 앱 안에서 degraded로 바뀌므로 notice_qa로 넘어간다(시험으로 확인). 앱 자체 예외까지 notice_qa로 넘길지는 팀 결정으로 남긴다.
- 차단 입력은 화면에서 에이전트를 직접 골라도(agent=graph_query) 입력 가드가 먼저 막고, 다섯 가지 도구 모두 한 번도 불리지 않는다.
