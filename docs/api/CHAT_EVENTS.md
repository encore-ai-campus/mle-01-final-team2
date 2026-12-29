<!-- 자동으로 만든 파일이다. 고치지 말고 `python tools/export_contracts.py`를 돌린다 -->

# 채팅 이벤트와 에이전트 사이 데이터

`POST /api/chat`은 이벤트를 차례로 흘려보낸다(SSE). 한 이벤트는 `event: <종류>` 줄과 `data: {"type": "<종류>", ...}` 줄이다. 기준은 [`agent/events.py`](../../agent/events.py)이고 요청 형식은 [openapi.json](openapi.json)의 `ChatRequest`다.

## 순서

```mermaid
sequenceDiagram
  participant W as 웹
  participant O as 오케스트레이터
  participant A as 하위 에이전트
  W->>O: POST /api/chat
  O-->>W: route
  loop 계획의 에이전트마다
    O-->>W: agent (start)
    O->>A: 요청
    A-->>W: 근거 (verdict · retrieval · definition …)
    A-->>W: token
    A->>O: done (단계 결과)
    O-->>W: agent (end)
  end
  O-->>W: done
```

- 하위 에이전트의 `done`은 웹으로 나가지 않는다. 오케스트레이터가 모아 마지막에 한 번만 보낸다.
- 입력 가드에 걸리거나 범위 밖이면 하위 에이전트 없이 `token`과 `done`만 나간다(범위 밖은 `route`도 나간다).
- 도중에 예외가 나면 `error`로 끝나고 `done`은 오지 않는다.

## 이벤트

| 이벤트 | 보내는 곳 | 뜻 | 웹이 쓰나 |
|---|---|---|---|
| [`route`](#route) | 오케스트레이터 | 실행 계획. 도중에 바뀌면 `method=replan`으로 다시 나간다 | 예 |
| [`agent`](#agent) | 오케스트레이터 | 하위 에이전트의 시작과 끝 | 예 |
| [`ask`](#ask) | 자격 판정 | 조건이 하나도 없어 되묻는다(최대 2회) | 예 |
| [`verdict`](#verdict) | 자격 판정 | 공고 하나의 판정. 판정 순위대로 나간다 | 예 |
| [`requirement`](#requirement) | 자격 판정 | 공고의 조건 하나를 평가한 값 | 예 |
| [`path`](#path) | 자격 판정 | 사용자 지역에서 조건 지역까지의 경로 | 예 |
| [`definition`](#definition) | 자격 판정·용어 정의 | 용어의 정의와 법령 조문 | 예 |
| [`retrieval`](#retrieval) | 공고 질의·그래프 질의 | 검색 결과. 답보다 먼저 나간다 | 예 |
| [`grade`](#grade) | 공고 질의 | 찾은 구역의 관련성 등급(모델 채점을 켠 모드만) | 아니요(평가·관측용) |
| [`expand`](#expand) | 공고 질의 | 이웃 구역까지 넓힌 묶음(넓히기를 켠 모드만) | 아니요(평가·관측용) |
| [`graph_rows`](#graph_rows) | 그래프 질의 | 그래프에서 찾은 공고 목록. 화면이 링크와 마감일로 그린다 | 예 |
| [`token`](#token) | 모든 에이전트 | 답 글 조각. 출력 가드를 통과한 문장만 나간다 | 예 |
| [`citation`](#citation) | 공고 질의 | 답이 인용한 구역 | 예 |
| [`banner`](#banner) | 모든 에이전트 | 안내 띠 | 예 |
| [`usage`](#usage) | 모든 에이전트 | 모델 토큰 수 | 예 |
| [`done`](#done) | 오케스트레이터 | 끝. 늘 마지막에 한 번만 나간다 | 예 |
| [`error`](#error) | API·웹 중계 | 답을 끝내지 못했다. `done`이 오지 않는다 | 예 |

### route

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `plan` | 예 | 에이전트 이름 순서. 범위 밖이면 빈 목록 |
| `method` | 예 | `rule`·`llm`·`default`·`forced`·`replan`·`scope`·`llm_scope` |
| `intent` | 예 | 의도 이름 |
| `reason` | 예 | 그렇게 정한 까닭 |
| `resolved_notice_ids` | 때에 따라 | "그 공고"를 푼 공고 id |
| `reference` | 때에 따라 | 후보가 여럿일 때 고른 방식 |
| `missing` | 때에 따라 | 답에서 빠져 다시 찾는 항목 |

### agent

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `name` | 예 | 에이전트 이름 |
| `status` | 예 | `start`·`end` |
| `step` | 예 | 몇 번째 단계(1부터) |
| `outcome` | 때에 따라 | 끝일 때 결과 |
| `reason_code` | 때에 따라 | 끝일 때 사유 코드 |
| `elapsed_ms` | 때에 따라 | 걸린 시간(ms) |
| `requested_agent` | 때에 따라 | 계획에 있던 에이전트 |
| `runner` | 때에 따라 | 실제로 돈 에이전트 |
| `fallback` | 때에 따라 | 다른 에이전트가 대신했나 |
| `fallback_reason` | 때에 따라 | 대신한 까닭 |
| `graph_query_executed` | 때에 따라 | 그래프 질의가 실제로 돌았나 |

### ask

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `fields` | 예 | 물어볼 항목 이름 |
| `ask_count` | 예 | 지금까지 되물은 횟수 |
| `text` | 예 | 사용자에게 보일 글 |

### verdict

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `notice_id` | 예 | 공고 id |
| `title` | 예 | 공고 제목 |
| `verdict` | 예 | `ELIGIBLE`·`NEEDS_CHECK`·`NOT_ELIGIBLE` |
| `reasons` | 예 | 판정 사유 코드 |
| `unknown` | 예 | 확인하지 못한 조건 id |
| `source` | 예 | 수집한 포털 |
| `detail_url` | 예 | 원문 주소 |
| `fetched_at` | 예 | 수집 시각 |
| `deadline` | 예 | 마감일 |
| `unparsed_text` | 예 | 자동으로 해석하지 못한 요건 원문 구역 |
| `maybe_other_region` | 예 | 다른 지역 공고일 수 있음 |
| `browse` | 예 | 조건 없이 둘러보는 목록인가 |
| `basic_met` | 예 | 확인 필요 중 기본 조건은 모두 충족했나 |

### requirement

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `notice_id` | 예 | 공고 id |
| `cond_id` | 때에 따라 | 조건 id |
| `attribute` | 때에 따라 | 조건 종류 |
| `status` | 때에 따라 | `SATISFIED`·`UNSATISFIED`·`UNKNOWN` 등 |
| `strength` | 때에 따라 | `hard`·`soft` |
| `reason` | 때에 따라 | 사유 |
| `evidence` | 때에 따라 | 원문 근거 |
| `flags` | 때에 따라 | 주의 표시 |

### path

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `notice_id` | 예 | 공고 id |
| `cond_id` | 예 | 조건 id |
| `source` | 예 | `neo4j`·`evaluator` |
| `reached` | 예 | 이어졌나 |
| `nodes` | 예 | 거친 개념 |
| `rels` | 예 | 거친 관계 |
| `edge_evidence` | 예 | 관계의 근거 |
| `evidence_status` | 예 | 근거 상태 |
| `target` | 때에 따라 | 조건 지역 id |
| `target_name` | 때에 따라 | 조건 지역 이름 |

### definition

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `notice_id` | 예 | 공고 id(용어 질문이면 null) |
| `cond_id` | 예 | 조건 id(용어 질문이면 null) |
| `term` | 예 | 용어 |
| `concept` | 예 | 개념 id |
| `law` | 예 | 법령 이름 |
| `article_no` | 예 | 조문 번호 |
| `article_title` | 예 | 조문 제목 |
| `law_url` | 예 | 법령 주소 |
| `needs_review` | 예 | 사람 확인이 필요한가 |
| `broken` | 예 | 법령 연결이 끊겼나 |
| `agent` | 때에 따라 | 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다 |
| `text` | 때에 따라 | 정의 원문(용어 질문일 때) |
| `review_status` | 때에 따라 | 검수 상태 |
| `delegated_basis` | 때에 따라 | 위임된 하위 법령 |

### retrieval

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `agent` | 예 | 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다 |
| `mode` | 예 | `hybrid`·`bm25`·`graph`·`metadata`·`brief`·`intent`·`error` |
| `query` | 때에 따라 | 검색에 쓴 글 |
| `rewritten` | 때에 따라 | 질의를 다시 썼나 |
| `chunks` | 때에 따라 | 찾은 원문 구역 |
| `scope` | 때에 따라 | 좁힌 공고 수 |
| `elapsed_ms` | 때에 따라 | 걸린 시간(ms) |
| `error` | 때에 따라 | 실패한 예외 이름 |
| `graph_applied` | 때에 따라 | 그래프 신호가 순위에 들어갔나 |
| `graph_source` | 때에 따라 | 그래프 신호의 출처 |
| `graph_error` | 때에 따라 | 그래프 신호 실패 이름 |
| `timings_ms` | 때에 따라 | 검색 단계별 시간 |
| `count` | 때에 따라 | 그래프 질의 결과 수 |
| `notice_ids` | 때에 따라 | 그래프 질의가 찾은 공고 |

### grade

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `agent` | 예 | 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다 |
| `method` | 예 | 채점 방식 |
| `labels` | 예 | 구역별 등급 |

### expand

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `agent` | 예 | 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다 |
| `groups` | 예 | 묶음 |

### graph_rows

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `agent` | 예 | 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다 |
| `total` | 예 | 전체 결과 수 |
| `relations` | 예 | 질의가 거친 관계 |
| `rows` | 예 | 보여 줄 행 |

### token

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `text` | 예 | 글 |
| `agent` | 때에 따라 | 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다 |
| `source` | 때에 따라 | `template`이면 고정 문구 |

### citation

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `agent` | 예 | 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다 |
| `chunk_ids` | 예 | 화면에 보일 구역 id |
| `actual_chunk_ids` | 예 | 모델이 실제로 인용한 구역 |
| `supplemental_chunk_ids` | 예 | 인용이 없어 대신 붙인 구역 |

### banner

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `code` | 예 | 아래 배너 코드 |
| `text` | 예 | 사용자에게 보일 글 |
| `notice_ids` | 때에 따라 | 해당 공고 |

### usage

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `prompt_tokens` | 때에 따라 | 입력 |
| `completion_tokens` | 때에 따라 | 출력 |

### done

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `outcome` | 예 | 아래 결과 값 |
| `reason_code` | 예 | 사유 코드. 없으면 null |
| `tools_used` | 예 | 거친 단계 |
| `provider` | 예 | 답한 모델 제공자 |
| `fallback_depth` | 예 | 몇 번째 예비 모델인가(0이면 1순위) |
| `prompt_version` | 예 | 프롬프트 버전 |
| `agents` | 때에 따라 | 실행한 에이전트 |
| `plan` | 때에 따라 | 마지막 계획 |
| `route_method` | 때에 따라 | 계획을 정한 방법 |
| `intent` | 때에 따라 | 의도 이름 |
| `runs` | 때에 따라 | 단계별 결과 |
| `failures` | 때에 따라 | 복구한 장애 |
| `failure_log` | 때에 따라 | 장애 기록 |
| `disclaimer` | 때에 따라 | 고지 문구 |
| `limited` | 때에 따라 | 질문 일부만 답했으면 `{code, note}`(막은 사유 코드, 붙인 안내 이름). 아니면 null |
| `timing` | 때에 따라 | 전체·첫 글자·단계별 시간 |
| `llm_metrics` | 때에 따라 | 모델 호출 요약 |
| `handoff` | 때에 따라 | API가 붙인다. 유보나 복구 실패를 사람 검수 목록에 남겼나 |
| `run_id` | 때에 따라 | 실행 id |
| `case_id` | 때에 따라 | 사례 id |
| `own_model_only` | 때에 따라 | `우리 모델만 쓰기`를 켠 요청인가 |
| `cited` | 때에 따라 | 하위: 인용 구역 |
| `notice_ids` | 때에 따라 | 하위: 다음 단계로 넘길 공고 |
| `context` | 때에 따라 | 하위: 모델에 넘긴 구역 |
| `rail_flags` | 때에 따라 | 하위: 검색 레일이 뺀 문장 수 |
| `term` | 때에 따라 | 하위: 찾은 용어 |

### error

| 필드 | 늘 있나 | 뜻 |
|---|---|---|
| `code` | 예 | `SERVICE_DEGRADED`·`UPSTREAM_TIMEOUT`·`UPSTREAM_BROKEN` |
| `message` | 예 | 사용자에게 보일 글 |

## 결과 값(`outcome`)

| 값 | 뜻 |
|---|---|
| `answered` | 답했다 |
| `degraded` | 장애로 일부만 답했다 |
| `held` | 근거나 조건이 부족해 유보했다 |
| `refused` | 안전 규칙이나 서비스 범위 때문에 답하지 않았다 |
| `failed` | 처리하지 못했다 |

## 배너 코드

| 코드 | 뜻 |
|---|---|
| `SERVICE_DEGRADED` | 모델이나 저장소 장애로 일부만 보인다 |
| `OUTPUT_BLOCKED` | 답 일부를 안전 문구로 바꿨다 |
| `OUTPUT_REGENERATED` | 설명 일부를 다시 만들었다 |
| `EVIDENCE_MISSING` | 출처나 근거 표시가 없다 |
| `EVIDENCE_WEAK` | 딱 맞는 원문이 없어 일부 관련된 구역으로 답한다 |
| `GRAPH_UNAVAILABLE` | 그래프 DB 대신 내장 사전을 썼다 |
| `STALE_DATA` | 수집이 늦었다 |

## 오케스트레이터가 하위 에이전트에 넘기는 값

하위 에이전트는 서로 직접 부르지 않는다. 오케스트레이터가 앞 단계 결과에서 공고 범위와 판정을 꺼내 다음 단계에 넘긴다.

### 공통

| 필드 | 뜻 |
|---|---|
| `question` | 질문 |
| `include_closed` | 마감 공고도 보나 |

### eligibility 요청

| 필드 | 뜻 |
|---|---|
| `profile` | 사용자 조건 |
| `notice_id` | 공고 하나만 판정할 때 |
| `top` | 보여 줄 공고 수 |
| `ask_count` | 되물은 횟수 |
| `released` | 낱말만 보고 막은 것을 입력 점검 모델이 풀었을 때 그 사유 코드(있을 때만) |
| `defer_content` | 공고 내용은 뒤의 notice_qa가 답하나 |

### notice_qa 요청

| 필드 | 뜻 |
|---|---|
| `notice_ids` | 검색할 공고 범위. null이면 모집 중 전체 |
| `eligibility_verdicts` | 앞 단계 판정. 답이 이것과 어긋나면 막는다 |
| `history` | 가드를 통과한 앞 대화 |
| `assumed` | 여러 공고 중 고른 방식 |
| `general` | 공고를 고르지 않은 질문(답에 어느 공고 기준인지 밝힌다) |

### graph_query 요청

| 필드 | 뜻 |
|---|---|
| `notice_id` | 기준 공고 |

### definition 요청

공통 값만 받는다.
