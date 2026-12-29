# Multi-Agent 역할·입출력 명세와 하이브리드 검색 구조 v0.1 · 2026-12-11

- 목적: 중간발표 뒤 강사 피드백(`docs/reviews/2026-12-11_강사피드백_중간발표후_대응.md`) 가이드 4·5·6번과 다음 주 개발 1~3번에 답한다. 지금까지 docstring에만 있던 명세를 표로 옮긴다.
- 범위: **지금 코드에 있는 것만** 적는다(2026-12-11 `main` 기준). 운영 서버 `.env` 값은 저장소에 없으므로 코드 기본값을 적고, 운영값이 다를 수 있는 곳은 "운영값 확인 필요"로 표시한다.
- 상태: 팀 검토 전. 성능 우위 주장은 넣지 않는다(측정이 있는 수치만 출처와 함께).

---

## 1. 한 장 요약

| 구분 | 지금 구조 |
|---|---|
| 진입점 | `POST /api/chat`(SSE) → `run_orchestrated` (`api/routers/chat.py:25`, `agent/orchestrator.py:412`) |
| 슈퍼바이저 | LangGraph `StateGraph(OrchState)` 9노드: input_guard → input_check(막히면 partial: 답할 부분만 남겨 다시 가드) → plan → run_agent ⇄ reflect → finalize (+profile, reply_template) (`agent/orchestrator.py:395-409`) |
| Planner | 규칙(정규식) 라우팅 → 애매할 때만 `route` 역할 모델 분류(`RoutePlan`) → 실패 시 기본값 (`agent/orchestrator.py:229-261`) |
| Reflection | 하위 에이전트 outcome을 보고 멈춤·계속·재계획(정의 없음 → notice_qa 추가 등). **규칙 기반**이며 모델을 부르지 않는다 (`agent/orchestrator.py:331-365`) |
| 하위 에이전트 4개 | eligibility(규칙 판정 + Aura 근거 경로), notice_qa(하이브리드 RAG + CRAG + 인용 검증), definition(법령 정의 사전), graph_query(Text2Cypher, Aura 읽기 전용) |
| 상한 | `MAX_STEPS=3`, 계획 길이 ≤3, recursion limit 30/20/20/12, 되묻기 ≤2, 질의 재작성 ≤1, Cypher 재작성 ≤1, 그래프 ≤3 hop·≤50행 |
| 판정 원칙 | 판정은 eligibility의 규칙 평가기만 한다. 모델은 설명·분류·추출만 하고 판정을 바꾸지 못한다(출력 가드가 확정·수혜 표현을 막음) |

### 1.1 슈퍼바이저 그래프(코드의 노드·간선 그대로)

```mermaid
flowchart TD
    S([START]) --> IG[input_guard<br/>정규식 1층]
    IG -- "reason_code 있음(차단)" --> RT[reply_template<br/>고정 문구]
    IG -- 통과 --> IC[input_check<br/>수상할 때만 모델 self-check]
    IC -- "reason_code 있음(차단·모델 장애)" --> RT
    IC -- 통과 --> P[plan<br/>Supervisor/Planner]
    P -- "plan == [profile]" --> PR[profile<br/>입력 조건 요약 템플릿]
    P -- 그 밖 --> RA[run_agent<br/>plan[step] 실행]
    RA --> RF[reflect<br/>Reflection·재계획]
    RF -- "outcome != __end__" --> RA
    RF -- "outcome == __end__" --> F[finalize<br/>done 1회]
    PR --> F
    RT --> F
    F --> E([END])
```

간선 정의: `agent/orchestrator.py:400-408`. run_agent가 부르는 실행 함수는 `make_runners`(`agent/orchestrator.py:475-484`)가 묶는다. 하위 그래프가 없으면 대체한다(notice_qa 없음 → eligibility, definition 없음 → notice_qa, graph_query 없음 → notice_qa).

### 1.2 라우팅 규칙(`rule_plan`, `agent/orchestrator.py:168-200`)

| intent | 조건(요약) | plan |
|---|---|---|
| MY_PROFILE | "내 조건 뭐야" 말투, 판정 말투 없음 | `[profile]` |
| DEFINITION | 용어 뜻 말투만 | `[definition]` |
| MIXED_DEFINITION | 뜻 + 판정/내용 | `[eligibility?, notice_qa?, definition]` |
| NOTICE_QA | (공고 지목 또는 미지목) 내용 말투만 | `[notice_qa]` |
| JUDGE_AND_QA / FIND_AND_QA | 판정 말투(또는 조건 입력) + 내용 말투 | `[eligibility, notice_qa]` |
| JUDGE_NOTICE / FIND_CANDIDATES | 판정 말투만 | `[eligibility]` |
| UNKNOWN | 위에 안 걸림 | 모델 분류(`RoutePlan`, 판정 먼저 정렬) → 실패 시 `default_plan`: 공고 지목이면 `[notice_qa]`, 아니면 `[eligibility]` |

- `agent` 요청값이 `auto`가 아니면 그 에이전트 하나만 실행(method=`forced`).
- **graph_query는 규칙으로는 선택되지 않는다.** 모델 분류(규칙이 애매할 때) 또는 `agent=graph_query` 강제일 때만 실행된다(§6 참조).
- 대화 이력(최근 3턴)이 있으면 "그 공고" 같은 지시어를 앞 답변의 공고 하나로 풀어 지목한 것처럼 계획한다(`reference_detail`, `agent/history.py:93`).

---

## 2. 에이전트별 명세

### 2.1 요약 표

| 이름 | 역할 | 입력 | 출력(outcome·이벤트·쓰는 필드) | 모델 역할 | 실패·차단 처리 | 상한 | 코드 |
|---|---|---|---|---|---|---|---|
| **Supervisor**(orchestrator) | 입력 가드, 계획, 실행, 성찰, 최종 done | `ChatRequest`: question, profile, notice_id, top(1~20), include_closed, ask_count(0~2), agent, history(≤6메시지·500자), last_notice_ids(≤10) (`api/schemas/chat.py`) | 이벤트 route·agent·done(+하위 이벤트 중계). OrchState에 plan, route_method, intent, step, carry, runs, tools_used, failures, outcome | `route`: 입력 self-check, 애매할 때 의도 분류(`RoutePlan`) | 입력 차단 → reply_template. self-check 모델 장애 → 차단(fail-closed, outcome=degraded). 하위 예외·done 누락 → banner SERVICE_DEGRADED + outcome=failed. 분류 모델 실패 → 기본 계획 | MAX_STEPS=3, plan ≤3, recursion 30, CARRY_TOP=3 | `agent/orchestrator.py:203-409` |
| **eligibility** | 규칙 평가기로 자격 판정 + 근거 경로·정의·설명 | question, profile, notice_id(지목 또는 지시어 1개), top, include_closed, ask_count, defer_content(뒤에 notice_qa가 있으면 True) (`agent/orchestrator.py:266-270`) | verdict(공고별), requirement(조건별), path, definition, ask, banner, token, usage, done. outcome: answered·held(NO_MATCH·INSUFFICIENT_PROFILE)·degraded·failed·refused | `answer`: 판정 설명만(판정 불변, `[cond_id]` 인용) | 조건 전무 → ask(되묻기) 후 종료. 후보 없음 → 템플릿. 판정 함수 예외 → SERVICE_DEGRADED. Aura 장애 → banner GRAPH_UNAVAILABLE, 경로는 평가기 결과로 대체. 설명 문장 가드 위반 → 1회 재생성 → 또 걸리면 안전 템플릿 | MAX_ASK=2, 프롬프트 공고 ≤3, recursion 20 | `agent/graph.py:223-470` |
| **notice_qa** | 공고 원문 RAG(하이브리드 검색, CRAG, 인용 검증) | question, notice_ids(지목 > 지시어 > eligibility carry > 없음=모집 중 전체), include_closed, history(재작성에만), assumed(여러 공고 중 고른 방식) (`agent/orchestrator.py:271-278`) | retrieval, grade(v2만), expand(켰을 때), token, citation, banner, usage, done(cited, notice_ids, context). outcome: answered·held(NO_EVIDENCE)·degraded | `route`: 질의 재작성, CRAG v2 근거 판정. `answer`: 원문 근거 답(`[chunk_id]` 인용) | 검색 예외 → mode=error → abstain. 근거 없음 → 재작성 1회 → abstain(링크 안내). 모델 없음·장애 → 의도별 추출형 답(원문 발췌). 금지 표현 문장은 빼고 계속, 지어낸 인용·모순은 중단 후 안전 문구 | TOP_K=8, MAX_CONTEXT=6, CONTEXT_CHARS=1200, MAX_REWRITE=1, GRADE_TOP=8, recursion 20 | `agent/agents/notice_qa.py:758-1346` |
| **definition** | 법령 용어 정의(수집한 법령 원문만) | question | definition(법령·조문·원문 ≤1500자·검수 상태), token, banner, usage, done(term). outcome: answered·held(NO_DEFINITION)·degraded | `answer`: 정의 풀어쓰기(`[def#용어]` 인용) | 사전에 없음 → NO_DEFINITION → reflect가 notice_qa 추가. 모델 없음·장애 → 원문 위치 템플릿. 출력 가드 위반 → 안전 문구 | 사전 최장 일치 1개 | `agent/agents/definition.py:130-400` |
| **graph_query** | Text2Cypher 다중 홉 그래프 조회(읽기 전용) | question, notice_id(지목 또는 지시어 1개), include_closed (`agent/orchestrator.py:279-281`) | retrieval(mode=graph, count), token(행을 "필드: 값" 목록으로, ≤10행 표시), banner, done. outcome: answered·empty·held(NO_CYPHER·CYPHER_BLOCKED)·degraded(CYPHER_FAILED·SERVICE_DEGRADED) | `extract`: Cypher 작성(설명 모델은 안 부름) | 검사 거부 → 사유 붙여 1회 재작성 → 또 거부면 held. 모델이 NONE → 재작성 없이 held. 실행 예외 → degraded. empty·held·degraded → reflect가 notice_qa 추가 | MAX_ATTEMPTS=2, ≤3 hop, 패턴당 관계 ≤8·전체 ≤16, LIMIT ≤50, 쿼리 ≤3000자, 서버 시간 제한 10초, recursion 12 | `agent/agents/graph_query.py:100-157`, `agent/rag/text2cypher.py:555-640` |
| **profile**(노드) | 입력해 둔 조건 요약(판정 안 함) | profile | agent, token(source=template) | 없음 | — | — | `agent/orchestrator.py:367-373` |

모델 역할 → 공급자 순서(`config/models.yaml:61-74`): answer = vLLM → vLLM 대체 → OpenAI → 규칙 템플릿 / extract·route = vLLM → vLLM 대체 → OpenAI. 서킷 브레이커: 연속 3회 실패 시 30초 차단(`config/models.yaml:102`). 공급자 시간 제한: OpenAI 120초, vLLM은 `VLLM_TIMEOUT_S`(없으면 60초, `agent/llm/router.py:334`).

### 2.2 하위 에이전트 내부 흐름

| 에이전트 | 노드 순서(코드 그대로) |
|---|---|
| eligibility | input_guard → classify_query → search_candidates → trace_path → fetch_definition → explain_gap → verify_evidence → answer → finalize. 차단·NO_MATCH → reply_template, INSUFFICIENT_PROFILE → finalize, SERVICE_DEGRADED → finalize (`agent/graph.py:452-470`) |
| notice_qa v1(코드 기본) | START → meta_route → (meta → reflect) 또는 retrieve → grade(규칙) → answer/rewrite/abstain; rewrite → retrieve; answer → reflect → finalize (`agent/agents/notice_qa.py:1312-1346`) |
| notice_qa v2(`NOTICE_QA_CRAG=v2`) | retrieve → grade(모델 3분류) → refine(지식 정제) → answer / rewrite / use_ambiguous / abstain. 모델 판정 실패 → 규칙 grade로 내려감 |
| definition | lookup_definition → explain_definition(정의 있을 때) → finalize |
| graph_query | generate_cypher → validate_cypher(정규식 검사 → 공개 스키마 허용 목록 → 모집 중 범위 강제 → 재검사) → run_cypher → finalize |

운영값 확인 필요: `NOTICE_QA_CRAG`(코드 기본 v1), `NOTICE_QA_EXPAND`(기본 끔), `RERANKER_MODEL`(기본 없음=끔)은 서버 `.env`에서 정한다. 저장소에는 운영값이 없고 `retriever.status()`에도 나오지 않는다.

### 2.3 단계 사이 데이터 전달

| 앞 단계 → 뒤 단계 | 넘기는 것 | 코드 |
|---|---|---|
| eligibility → notice_qa | `carry`: 판정이 NOT_ELIGIBLE이 아닌 공고 상위 3개 id → notice_qa 검색 범위 | `agent/orchestrator.py:318-321` |
| eligibility(후보 0) → notice_qa | 공고 질의를 계획에서 뺀다(전체 검색으로 범위가 넓어지지 않게) | `agent/orchestrator.py:335-347` |
| definition(NO_DEFINITION) → notice_qa | 계획에 notice_qa를 덧붙인다(재계획). 앞에서 eligibility가 후보 0이면 덧붙이지 않음 | `agent/orchestrator.py:352-356` |
| graph_query(empty·held·degraded) → notice_qa | 계획에 notice_qa를 덧붙인다. **그래프 결과 행(공고 id)은 넘기지 않는다** | `agent/orchestrator.py:357-361` |
| 모든 단계 | 하위 `done`은 밖으로 내지 않고 `agent(status=end)`로 바꾸며, runs에 outcome·reason_code·provider·prompt_version을 쌓는다 | `agent/orchestrator.py:302-329` |

최종 outcome은 runs 중 answered > degraded > held > refused > failed 순으로 고른다(`agent/orchestrator.py:380-393`). 답변 본문은 각 에이전트의 token 이벤트가 순서대로 이어진 것이며, **여러 에이전트 결과를 합쳐 다시 쓰는 종합 단계는 없다.**

### 2.4 가드레일

| 층 | 무엇을 | 위치 |
|---|---|---|
| API | 사용자별 요청 수 제한(429), 주입 반복 사용자 기록 | `api/routers/chat.py:33-37` |
| 입력 1층(정규식) | ROLE_DENIED → PII_BLOCKED → INJECTION_BLOCKED → LEGAL_ADVICE → OUT_OF_SCOPE 순 | `agent/guards.py:146-160` |
| 입력 2층(모델 self-check) | 위험 낱말·영어 위주 질문만(`needs_self_check`), 모델 장애 시 차단 | `agent/guard_check.py:62-97`, `agent/orchestrator.py:214-227` |
| 이력 | 사용자 이전 턴에도 입력 가드, 걸린 턴은 버림 | `agent/history.py:37` |
| 검색 레일 | 검색된 원문 청크·미해석 요건 원문에서 지시문 문장 제거(rail_flags 기록) | `agent/guards.py:264`, `agent/graph.py:184`, `agent/agents/notice_qa.py:648` |
| 출력(문장 단위) | forbidden(확정·수혜 표현), contradiction(ELIGIBLE 없는데 신청 가능 단정), citation(컨텍스트에 없는 id 인용) | `agent/guards.py:187-205` |
| Cypher 실행 레일 | 쓰기 절·프로시저·긴 경로·끊긴 패턴 거부, 공개 스키마 허용 목록, 결과 필드 재검사, READ_ACCESS 세션 | `agent/rag/text2cypher.py:234-526`, `api/repositories/graph.py:147-159` |

---

## 3. 이벤트(SSE) 명세

형식: `event: <type>` + `data: {"type": "<type>", ...}` (`api/routers/chat.py:21-22`). 하위 에이전트의 token·retrieval·citation·definition에는 오케스트레이터가 `agent`를 붙인다(`agent/orchestrator.py:310-311`).

| type | 내는 곳 | payload 키 |
|---|---|---|
| route | Supervisor plan·reflect(replan) | plan, method(rule·llm·default·forced·replan), intent, reason, resolved_notice_ids?, reference{how, position, candidates}? |
| agent | Supervisor run_agent·profile | name, status(start·end), step, outcome?, reason_code? |
| ask | eligibility | fields, ask_count, text |
| verdict | eligibility | notice_id, title, verdict, reasons, unknown, source, detail_url, fetched_at, deadline, unparsed_text, maybe_other_region |
| requirement | eligibility | notice_id, cond_id, attribute, status, strength, reason, evidence, flags |
| path | eligibility trace_path | notice_id, cond_id, source(neo4j·evaluator), target?, target_name?, reached, nodes[{id, name}], rels |
| definition | eligibility / definition | notice_id, cond_id, term, concept, law, article_no, article_title, law_url, needs_review, broken (+definition 에이전트: agent, review_status, delegated_basis, text) |
| retrieval | notice_qa / graph_query | agent, query, rewritten, mode(hybrid·bm25·metadata·intent·graph), scope, chunks[{chunk_id, notice_id, title, section, source, detail_url, fetched_at, score, dense, rank_bm25, rank_dense, text≤300}] / graph는 count만 |
| grade | notice_qa(CRAG v2) | agent, method, labels[{chunk_id, notice_id, label}] |
| expand | notice_qa(확장 켰을 때) | agent, groups[{chunk_id, mode, chunk_ids}] |
| citation | notice_qa reflect | agent, chunk_ids |
| token | 모두 | text, agent?, source?(template이면 모델 아님) |
| banner | 모두 | code(SERVICE_DEGRADED·GRAPH_UNAVAILABLE·EVIDENCE_MISSING·EVIDENCE_WEAK·STALE_DATA·OUTPUT_BLOCKED·OUTPUT_REGENERATED), text, notice_ids? |
| usage | 모델 호출한 에이전트 | 토큰 수(공급자 응답의 숫자 필드) |
| done | Supervisor finalize(1회) | outcome, reason_code, tools_used, agents, plan, route_method, intent, provider, fallback_depth, prompt_version, disclaimer, runs[], failures, timing{total_ms, first_token_ms, stages_ms} |
| error | API(스트림 예외) | code(SERVICE_DEGRADED), message |

참고: `api/schemas/chat.py` docstring의 이벤트 목록에는 grade·expand가 빠져 있다(문서 차이).

---

## 4. 하이브리드 검색 구조

### 4.1 그림(지금 연결된 것만 실선)

```mermaid
flowchart TD
    Q[질문 또는 재작성 질의] --> SC{검색 범위}
    SC -->|지목·지시어·eligibility carry| ALLOW[notice_ids 집합]
    SC -->|없음| OPEN[모집 중 공고 전체<br/>include_closed면 전체]
    ALLOW --> BM
    OPEN --> BM
    ALLOW --> DN
    OPEN --> DN

    BM[BM25 상위 POOL=100]
    Q --> EMB["질의 임베딩<br/>ft-nat(embeddinggemma-2 파인튜닝)<br/>query_prefix 붙임, deploy/embed_server"]
    SUPA[(Supabase pgvector<br/>dense_vectors)] -. API 시작 시 pull_to_cache .-> CACHE[(로컬 캐시 색인<br/>vectors.npy·ids·sha·meta)]
    CACHE --> DN
    EMB --> DN["Dense 상위 100<br/>프로세스 안 numpy 내적"]
    BM --> RRF["RRF: score = w_bm25/(k+rank_bm25) + w_dense/(k+rank_dense)<br/>ft-nat 설정 k=30, w_bm25=1, w_dense=8"]
    DN --> RRF
    RRF --> RR{RERANKER_MODEL}
    RR -->|"없음(코드 기본): 상위 TOP_K=8"| GR
    RR -->|"있음: 상위 30 → Cross-Encoder → 8"| GR
    GR{"grade<br/>v1: dense ≥0.56(범위 있으면 0.30)<br/>v2: 모델 relevant/ambiguous/irrelevant"}
    GR -->|근거 있음| ANS["answer<br/>[chunk_id] 인용 + 문장 가드"]
    GR -->|"없음, 재작성 0회"| RW[rewrite] --> Q
    GR -->|없음| AB[abstain + 원문 링크]
    ANS --> CV["reflect: 인용 id ∈ 근거 id 확인<br/>citation 이벤트"]

    subgraph Neo4j Aura 읽기 전용
      EV["evidence(notice_ids, 사용자 지역)<br/>지역 경로 WITHIN·MEMBER_OF ≤3 hop<br/>+ IS_A*0..2 → 정의 → 조문·별표 → 법령"]
      T2C["Text2Cypher<br/>read_cypher ≤50행·10초"]
    end
```

### 4.2 단계별 실제 값

| 단계 | 지금 값 | 코드 |
|---|---|---|
| 청크 | 공고 원문을 구역별로 나눈 청크(`chunk_id = 공고#구역:i`) | `agent/agents/notice_qa.py:663` |
| 임베딩 | `blanden77/jiwongak-embeddinggemma-2-ft-nat`, query_prefix `task: search result \| query: `, doc_prefix `title: none \| text: `. 운영 차원 768(환경변수 `EMBED_DIM`, 운영값). 서빙은 `deploy/embed_server`(AWS compose `embed`) | `config/models.yaml:97-100`, `deploy/aws/docker-compose.yml:49-62` |
| 벡터 원본 | `VECTOR_STORE=supabase`면 API 시작 때 Supabase `dense_vectors`를 내려받아 캐시 폴더에 파일 색인으로 쓴다. 실패하면 서버 파일 색인 | `agent/rag/hybrid.py:746-754`, `agent/rag/vector_store.py:196` |
| Dense 검색 | **pgvector SQL 검색이 아니다.** 내려받은 벡터로 프로세스 안에서 numpy 내적 + 부분 정렬. pgvector는 저장·배포 원본 역할 | `agent/rag/dense.py:341`, `agent/rag/hybrid.py:280-357` |
| 정합성 검사 | 모델·차원·접두어·청크 내용 해시가 다르면 Dense를 끄고 BM25만(사유를 `last_error`에) | `agent/rag/hybrid.py:771-832` |
| BM25 | 엔진의 BM25, 상위 100 | `agent/rag/hybrid.py:424-428` |
| RRF | k·가중치는 모델별 설정(없으면 k=60·1:1). ft-nat은 k=30, 1:8. 환경변수 `RAG_RRF_K`·`RAG_RRF_W_*`로 덮어씀 | `agent/rag/hybrid.py:490-515`, `agent/rag/embedder.py:114-136` |
| Dense 장애 | 질의 임베딩·검색 실패 → mode=bm25로 계속, grade는 낱말 겹침(≥0.50) 기준 | `agent/rag/hybrid.py:338-351`, `agent/agents/notice_qa.py:870-876` |
| 리랭커 | 코드 기본 끔. 켜면 RRF 상위 30을 로컬 Cross-Encoder로 재정렬(자동 내려받기 없음), 장애 시 RRF 순서 유지 | `agent/rag/rerank.py:20,184`, `agent/agents/notice_qa.py:833-839` |
| 근거 평가(CRAG) | v1 규칙: hybrid면 dense ≥ `DENSE_MIN=0.56`(범위 공고 있으면 0.30), bm25면 낱말 겹침 ≥0.50, 질문 의도 구역을 앞으로. v2 모델 3분류 + 공고 다양성 + 지식 정제 | `agent/agents/notice_qa.py:76-80,849-959` |
| 출처 인용 | 답 문장마다 `[chunk_id]`. 문장 가드가 컨텍스트 밖 id를 막고, reflect가 인용 id를 근거 목록과 대조, 인용이 없으면 EVIDENCE_MISSING + 상위 3개를 근거로 표시. retrieval 이벤트에 detail_url·fetched_at 동봉 | `agent/agents/notice_qa.py:1176-1210,1268-1277` |

### 4.3 eligibility의 후보 검색(같은 검색기를 다르게 씀)

1. 규칙 평가기가 모든 공고를 사용자 조건으로 판정(지역 계층은 **메모리의 RegionGraph**, Neo4j 아님) → NOT_ELIGIBLE 제외 (`tools/graphrag/engine.py:155-190`, `api/services/eligibility.py:176`)
2. 질문이 있으면 후보 공고 안에서 하이브리드 검색(`service.attach_retriever`로 붙인 같은 HybridRetriever, top×20) → 구조 조건 PASS 먼저, 그다음 검색 점수 순 (`tools/graphrag/engine.py:198-222`, `api/dependencies/__init__.py:120-132`)
3. 상위 공고 id로 Aura `evidence`를 **한 번** 조회 → path·definition 이벤트 (`agent/graph.py:293-327`, `api/repositories/graph.py:94-114,209`)

`agent/graph.py:12` docstring의 "후보 검색의 벡터·RRF(지금은 BM25)"는 지금 코드와 다르다(운영 DI는 하이브리드 검색기를 붙인다). 오프라인 평가용 `prepare_search_dependencies`만 BM25 전용 검색기를 쓴다(`api/dependencies/__init__.py:138-160`).

### 4.4 VectorDB ↔ Neo4j 연결 현황

| 연결 | 지금 | 근거 |
|---|---|---|
| 검색 결과 공고 id → Aura 근거 경로·정의 | **있음(eligibility만)**: 판정 상위 공고 id로 `evidence` 1회 | `agent/graph.py:300-307` |
| notice_qa 검색 결과 → Aura | **없음**. notice_qa는 그래프를 부르지 않는다 | `agent/agents/notice_qa.py` 전체에 그래프 호출 없음 |
| Aura → 검색 범위(그래프로 공고 좁히기) | **없음**. `region_candidates`(Aura 지역 후보 질의)는 저장소에 있으나 서비스 경로에서 부르지 않음(지연 측정 도구만 사용) | `api/repositories/graph.py:180`, `tools/measure_service_latency.py:108-109` |
| graph_query 결과 → notice_qa | **없음**. 재계획으로 notice_qa를 붙여도 그래프 행의 공고 id는 범위로 넘기지 않음 | `agent/orchestrator.py:357-361`, carry는 eligibility에서만 |
| 점수 결합(벡터 점수 + 그래프 점수) | **없음**. RRF는 BM25·Dense 두 순위만 섞는다 | `agent/rag/hybrid.py:490-509` |
| 그래프 장애 시 | eligibility: banner GRAPH_UNAVAILABLE, 경로는 평가기 결과. graph_query: degraded → notice_qa 재계획 | `agent/graph.py:308-316` |

---

## 5. Multi-hop 질의와 판정 근거

### 5.1 질의 분해

- **명시적 질의 분해 단계는 없다.** Planner가 하는 일은 "어느 에이전트를 어떤 순서로"(≤3개) 고르는 것뿐이며, 하위 질문을 만들지 않는다. 모든 에이전트는 **같은 원 질문**을 받는다(`_request`, `agent/orchestrator.py:263-282`).
- 다단계로 보이는 처리는 두 가지다.
  - 에이전트 연쇄: eligibility → notice_qa(판정 상위 3개 공고로 범위 축소). "조건에 맞는 공고 찾고 그 공고 서류 알려줘" 같은 질문.
  - 단일 Cypher 안의 다중 홉: Text2Cypher가 한 쿼리로 공고 → 요건 → 조건 → 개념 → 정의 → 조문 → 법령(관계 7개)까지 건넌다. 쪼개서 여러 번 묻지 않는다.
- notice_qa의 질의 재작성(≤1회)은 분해가 아니라 검색어 정리다(`agent/agents/notice_qa.py:880-895`).

### 5.2 그래프 경로 탐색

| 경로 | 방식 | 상한 | 코드 |
|---|---|---|---|
| 판정 근거 경로 | 템플릿 Cypher `Q_EVIDENCE`: 사용자 지역 →(WITHIN·MEMBER_OF)→ 조건 지역, 가장 짧은 경로 1개 + 개념 →(IS_A*0..2)→ 정의 → 조문·별표 → 법령 | 0..3 hop | `api/repositories/graph.py:94-114` |
| 대비 경로(evidence 없는 저장소) | `Q_COND_PATHS` + `Q_NOTICE_DEFS` 2회 | 0..3 hop | `api/repositories/graph.py:79-93` |
| 자유 다중 홉 | Text2Cypher(모델 작성 → 정규식 검사 → 공개 스키마 허용 목록 → 모집 중 범위 강제 → 읽기 실행) | ≤3 hop 가변 길이, 관계 ≤8/패턴·≤16/쿼리, ≤50행 | `agent/rag/text2cypher.py:458-631`, `agent/rag/cypher_scope.py:17` |

Text2Cypher는 자격 질문("34살이면 되는 공고")과 공고 본문 질문(서류·금액)을 NONE으로 돌린다(프롬프트 규칙 8·9, `agent/rag/text2cypher.py:55-58`). 자격은 eligibility, 본문은 notice_qa가 맡는다.

### 5.3 판정 근거가 화면까지 가는 길

| 근거 | 형태 | 이벤트 |
|---|---|---|
| 판정 | 공고별 verdict + 사유 코드 + 모르는 조건 id | verdict |
| 조건별 평가 | cond_id, attribute, status(SATISFIED·UNSATISFIED·UNKNOWN), strength, reason, evidence(원문 근거), flags | requirement |
| 지역 경로 | nodes[{id, name}] + rels(WITHIN·MEMBER_OF), reached, source=neo4j(그래프 장애 시 evaluator) | path |
| 개념 정의·법령 | term, law, article_no, law_url, needs_review, broken(정의는 있는데 법령 끊김) | definition |
| 설명 문장 | 모델이 쓰되 `[cond_id]`·미해석 원문 `[chunk_id]`만 인용 가능(그 밖은 문장 가드가 막음) | token |
| 공고 내용 답 | `[chunk_id]` 인용 + 인용 검증 결과 | retrieval, citation |
| graph_query 답 | 결과 행을 "필드: 값" 텍스트로. **경로·인용 구조 이벤트는 없다**(retrieval은 count만) | token |

---

## 6. 비어 있는 것(강사 다음 주 목록 대비)

| # | 강사 항목 | 비어 있는 것(코드 기준) | 제안(구체) |
|---|---|---|---|
| G1 | 질의 분해 | 하위 질문 생성 단계 없음. 모든 에이전트가 같은 원 질문을 받음 | plan 노드 뒤에 `decompose`(route 역할, Pydantic 출력 `[{agent, sub_question}]`)를 두고 `_request`가 sub_question을 쓰게 한다. 다홉 평가 문항(⑦ 확대분)으로 분해 전후 정답률 비교 |
| G2 | Multi-hop 라우팅 | graph_query는 규칙으로 선택되지 않음(모델 분류·강제만). 라우팅 평가셋(`data/eval/routing/v1/cases*.jsonl`)에 graph_query 정답 문항이 0개이고, 거꾸로 eligibility 문항 2개가 모델 분류로 graph_query에 잘못 간 기록이 있다(`data/eval/routing/v1/README.md:44`) | `rule_plan`에 관계 말투(같은 기관·근거 법령·권역·상위 개념) 패턴 추가, 라우팅 평가셋에 graph_query 문항 20개 이상 추가 후 정확도 측정 |
| G3 | VectorDB–Neo4j 연계 | 연결은 eligibility의 "공고 id → evidence" 한 방향뿐. notice_qa는 그래프 미사용, graph_query 결과 공고 id가 notice_qa로 안 넘어감, 그래프로 검색 범위를 좁히지 않음, 점수 결합 없음 | (a) graph_query의 notice_id 열을 carry로 넘겨 notice_qa 범위로 쓰기(가장 작은 변경) (b) notice_qa 근거 공고 id로 evidence를 불러 출처 카드에 법령 근거 덧붙이기. 둘 다 켬/끔 비교로 측정 |
| G4 | 재순위화 | 리랭커 코드 기본 끔. 마지막 측정은 2026-12-01(옛 임베딩, bge-reranker-base): nDCG@10 +0.013 이하, 질의당 +6초(`docs/adr/DECISIONS_사용자결정_팀검토전_v0.1.md` EVAL-4). ft-nat(12-11 운영 전환) 뒤에는 재지 않음 | `tools/retrieval_eval.py evaluate`로 ft-nat 기준 rrf vs rrf+rerank를 nDCG@10·Recall@5·지연으로 다시 잰다. 운영 켬 여부는 그 수치로 결정 |
| G5 | 원문 출처 인용 정확도 | reflect는 "인용 id가 근거 목록 안에 있는지"(형식)만 본다. 인용한 청크가 그 문장을 실제로 뒷받침하는지 재는 지표 없음 | done 이벤트의 `cited`·`context`를 로그로 모아 문장–인용 쌍 표본 100개를 사람(또는 판정 모델 + 사람 교차) 채점 → 인용 정밀도·재현율. RAGAS 충실도(⑤)와 따로 보고 |
| G6 | 근거 문턱 재보정 | `DENSE_MIN=0.56`·`SCOPED_DENSE_MIN=0.30`은 2026-12-04 격자로 정한 값이며 ft-nat 전환(12-11) 전 임베딩 기준. 임베딩이 바뀌면 코사인 분포가 달라진다 | 같은 48문항 격자(`docs/evaluation/REPORT_공고질의_근거기준값_격자_20261204_v0.1.md` 방법)를 ft-nat으로 재실행, 과잉 거절(⑥)과 함께 보고 |
| G7 | Reflection 고도화 | Reflection은 규칙(outcome·reason_code)만 본다. 답의 질(근거 충분성·질문 충족)을 에이전트 사이에서 다시 보지 않고, 여러 에이전트 답을 합치는 종합 단계도 없다 | 우선 "질문 의도 중 답하지 못한 것" 검사(규칙: notice_qa의 `answer_requirements` 재사용)를 reflect에 넣고, 빠졌으면 notice_qa 재시도 1회. MAX_STEPS 안에서 |
| G8 | 운영 설정 가시성 | `NOTICE_QA_CRAG`·`RERANKER_MODEL`·`NOTICE_QA_EXPAND` 운영값이 저장소·상태 API에 없음. 평가 결과가 어느 설정인지 추적 어려움 | `orchestrator.describe()` 또는 `retriever.status()`에 crag·reranker·expand·embedding 모델을 노출하고, 평가 기록(MLflow)에 같이 남김 |
| G9 | graph_query 근거 표시 | 그래프 답은 텍스트 목록뿐이고 실행한 Cypher·경로·행 구조가 이벤트로 나가지 않음 | `retrieval(mode=graph)`에 rows(공개 필드만)·notice_ids를 싣고 화면에 출처 카드로 표시. Cypher 원문은 관측 로그에만 |
| G10 | 도구 연계 | `agent/lc.py`의 `make_tools`(워커 → LangChain 도구)는 정의만 있고 Planner가 쓰지 않음(계획은 고정 목록). "도구 호출형 에이전트"라고 소개하면 사실과 다름 | 발표·문서에서는 "규칙 우선 + 모델 분류 슈퍼바이저"로 정확히 표현. 도구 호출형으로 바꿀지는 라우팅 정확도 비교 뒤 결정 |
| G11 | 문서 정합 | `agent/graph.py:12` docstring(후보 검색이 BM25만이라고 적힘), `api/schemas/chat.py` 이벤트 목록(grade·expand 빠짐)이 코드와 다름 | 다음 코드 변경 때 docstring 수정(이 문서 작성 범위 밖이라 고치지 않음) |

수치가 있는 비교는 출처 문서의 것만 인용했다. 하이브리드 대 단일 검색, 리랭커 효과, Graph 대 SQL 우위는 이 문서에서 주장하지 않는다(⑦: 5홉 이상 차이 2문항이라 우위를 말할 수 없음, 강사 피드백 정리 문서 §2).

## 7. 진행(2026-12-13)

- G3(a) 구현: graph_query 결과의 공고 id를 다음 단계(notice_qa) 범위로 넘긴다(최대 3개). `docs/evaluation/EVAL_강사피드백_후속측정_20261213.md` 6절
- G3 점수 결합: 그래프 신호를 RRF 셋째 순위로 섞는 오프라인 실험. nDCG@10 0.686 → 0.710. 운영 반영은 팀 결정. 같은 문서 4절
- G4 일부: ft-nat 전환 뒤 운영 설정 nDCG@10을 다시 쟀다(0.686, 질문 100개). 리랭커 비교는 아직

### 진행(2026-12-14 새벽)

- G2: 그래프 관계 말투 규칙(`_GRAPH`)을 넣었다. 라우팅 평가셋 바뀐 문항 0, 5 hop 이상 61문항은 모두 graph_query로 간다. graph_query 정답 문항 20개 추가와 검수는 남음
- G3 점수 결합: 판정 보강 뒤 nDCG@10 0.774 → 0.786(+0.012). 운영에는 `RAG_GRAPH_BOOST`(기본 0 = 끔)로 넣었다
- G4: ft-nat에서 bge-reranker-base는 −0.031에 질문당 12초. 계속 끈다
- G7: 답 품질 점검(`agent/answer_check.py`, `ORCH_ANSWER_CHECK`, 기본 끔). 120문항 중 실제로 빠진 것 1건을 다시 찾아 채움
- 자세한 내용: `docs/evaluation/EVAL_강사피드백_후속측정_20261213.md` 8~13절

### 진행(2026-12-14 오전)

- G2: 그래프 조회 문항 30개 초안(검수 전)으로 규칙만 0.633(첫 시험) → 0.833(보강 뒤), 규칙+모델 0.867. 기존 라우팅 평가셋 3개 변화 0
- G3(a): 그래프+내용 질문에서 그래프 단계가 내용 질문 때문에 거절하던 것을 고침. 로컬 API + 실제 Aura로 그래프 3건 → 공고 질의 범위 3건 확인
- G6: ft-nat에서 0.56은 정상 질문 잘못 거절 47.5% → **0.44로 변경**(12-14 사용자 결정, 팀 검토 전). 0.44는 잘못 거절 0/40, 부정 6/8 거절
- G7: 새 문항 76개에서 잘못 걸림 10.5%, 다시 찾기가 맞은 답을 바꾼 사례 있음. 기본 끔 유지
- 자세한 내용: `docs/evaluation/EVAL_강사피드백_후속측정_20261213.md` 14~18절
