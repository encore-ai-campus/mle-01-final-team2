# LLM 호출 목적별 계측 구현 보고서

- 작성일: 2026-12-29
- 브랜치: `codex/20261229-latency-optimization`
- 최초 측정 기준 커밋: `a7abd4222e746003b375936848852ecf0fc1a3a1`

## 작업 환경과 보존 상태

- 승인된 권한으로 `git fetch origin main`을 재시도했고, sparse 작업 브랜치를 최신 `origin/main`까지 fast-forward 했다. 현재 `HEAD`와 `origin/main`은 모두 `a7abd4222e746003b375936848852ecf0fc1a3a1`이다.
- 기존 사이트 개선, v4, 원본 worktree는 수정하지 않았다. Git 설정과 파일 권한도 변경하지 않았다.
- 새 sparse worktree의 코드 파일 점유량은 약 22.1 MB이다. C 드라이브 사용 가능 공간은 확인 시점에 7,383,007,232 bytes(약 6.88 GiB)였다.
- 모델, 데이터, 평가셋, 프론트엔드 및 LFS 파일은 체크아웃하거나 복제하지 않았다. 기존 `.venv`를 재사용했고 패키지 설치는 하지 않았다.

## 구현 내용

`LLM_CALL_TRACE_ENABLED=1`일 때만 `jiwongak.llm.call_trace` INFO 로그로 구조화된 메타데이터를 남긴다. 기본값은 비활성이다. 프롬프트, 답변 전문, 프로필 원문, 예외 메시지, 인증정보는 기록하지 않는다.

LLM 호출 기록에는 요청 ID, 순번, 목적, Agent, 호출 위치, role/kind, provider/model, 성공·실패·timeout·cancel 상태, 호출 시간, 첫 모델 출력 시간, fallback/retry 횟수, provider 시도별 시간·상태 및 사용 가능한 토큰 수를 포함한다. 스트리밍은 해당 호출 시작부터 첫 chunk까지, 비스트리밍은 completion이 돌아온 시점을 기록한다. 기존 `llm_metrics` 공개 요약 형태는 유지했다.

추적 목적 라벨은 입력 가드, QA chunk 가드, 출력 문장 가드, intent route, 검색 질의 재작성, Text2Cypher, QA 질의 재작성·근거 평가·답변 생성, 정의 답변, 그래프 답변 및 안전 검증 후 재생성에 연결했다. 공고 스캔의 기존 LLM 진입점도 스캔 목적 및 retry로 표시한다.

Chat SSE 경로에는 요청 시작 후 첫 SSE 이벤트까지의 시간과 handoff 대기 누적 시간을 별도 로그로 추가했다. SSE 이벤트 payload와 순서는 바꾸지 않았다. 로그는 요청 종료 시 한 번 기록된다.

## 검증 결과

- LLM trace 및 SSE 계측 집중 테스트: **13 passed**.
- 계측 관련 및 Agent/Orchestrator/Guardrails/QA/Text2Cypher 집중 회귀: **277 passed, 1 deselected**, 75 subtests passed. 제외한 한 테스트는 sparse에서 빠진 retrieval 평가 JSONL을 요구한다.
- 별도 orchestration/agent 집중 회귀: **241 passed**, 70 subtests passed.
- 수정한 Python 파일 `py_compile`: 통과.
- `git diff --check`: 통과.
- 변경 파일 Ruff: **11개 기존 지적**. 지적 위치는 이번에 추가·수정한 코드 줄에 있지 않으며, 일괄 수정하지 않았다. 주요 기존 항목은 unused `noqa`, `PIE810`, `C408`, `SIM102`, `RUF007`, FastAPI `Depends` 및 broad exception 관련 지적이다.
- 전체 pytest: 테스트 수집 중 **10개 모듈이 FileNotFoundError로 중단**, 3 skipped. 누락 자료는 지역 코드 CSV, judgment goldset manifest, schema 문서 등 sparse checkout에서 제외한 데이터/문서다. 이는 본 계측 테스트 실패가 아니라 sparse 환경의 전체 수집 제약이다.

## 측정값과 한계

실서비스 API, DB, 외부 LLM 또는 실제 사용자의 요청은 실행하지 않았다. 현재 측정은 기존 테스트의 Mock provider를 통한 호출 경로 검증이며 실서비스 응답 성능으로 해석할 수 없다. 집중 pytest 실행은 약 28초, trace/SSE 계측 전용 테스트는 약 2.2초 걸렸다. 이는 테스트 실행 시간이지 서비스 응답시간이 아니다.

기존 Mock 기반 통합 trace 실행에서 관찰된 예시로 graph 답변 provider 호출 약 1.16초, definition 답변 약 7ms가 기록된 적이 있다. Mock 스케줄링과 테스트 환경의 변동이 포함되므로 대표 서비스 성능 수치로 사용하지 않는다. P50/P95, 첫 답변 토큰, DB/검색 단계 분해, 동시 사용자 처리량은 실측하지 않았다. 계측 자체를 켠/끈 상태의 요청 지연 차이도 실서비스 환경에서 측정하지 않았다.

## 병목 해석 및 후속 후보

현재 확인된 것은 목적별 호출을 식별할 수 있는 계측 경로다. 대표 실서비스 질의에서 병목이 특정되었다고 주장할 수는 없다. 다음 단계에서는 실제 접근이 승인된 서비스 또는 안전한 staging에서 trace를 수집한 후 아래 순서로 검토한다.

1. 같은 요청 안에서 동일 목적·동일 입력이 반복되는지 확인하고, 재사용 안전성이 입증된 결과만 요청 범위 안에서 재사용한다.
2. 서로 독립적인 검색·메타데이터 작업의 span을 확인해 병렬화 후보를 선정한다. 순차 누적시간과 병렬 구간의 wall time을 구분한다.
3. route, guard, rewrite, evidence check, answer 및 fallback별 호출 횟수와 지연 분포를 비교한다. 필수 안전 검사와 근거 검증은 제거하지 않는다.
4. TTFT와 전체 완료 시간, provider attempt, 토큰, 검색/DB span을 충분한 표본으로 수집한 뒤 품질 회귀 지표와 함께 최적화 효과를 검증한다.

현재 단계에서는 LLM 호출 제거, 병렬화, 검색 정책 또는 프롬프트 변경을 수행하지 않았다. 로그 상세 수준은 INFO이며, 운영에서 활성화하려면 해당 logger를 수집하는 환경과 로그 보존·접근 정책을 확인해야 한다.

## 2026-12-29 로컬 실제 서비스 측정 시도

사용자 승인 후 기존 프로젝트 `.env`를 subprocess에서만 읽고, sparse 브랜치 코드를 기존 프로젝트 데이터 디렉터리에 런타임 참조하도록 설정해 `127.0.0.1:18765`에서 로컬 Uvicorn API를 기동했다. `.env`, 인증 설정, DB 데이터는 수정하지 않았다. API 인증 의존성은 이 로컬 측정 harness 내부에서만 합성 비관리자 사용자로 대체했고, 오류 핸드오프 저장소는 no-op으로 두어 측정 과정의 보고서 저장을 막았다. API 프로세스에서만 `LLM_CALL_TRACE_ENABLED=1`로 설정했다.

| 확인 항목 | 실제 결과 |
| --- | --- |
| `/health/ready` | ready; 기존 로컬 snapshot `20261129`, 공고 5,259건, chunk 34,311건 로드 |
| `/health/graph` | 설정됨, Neo4j `reachable=false` |
| `/health/index` | `dense=false`, indexed 0; 검색은 BM25 경로로 제한 |
| `/health/llm` | `vllm_primary`, `vllm_notice`, `vllm_example`, `openai_default` 모두 unhealthy; `rule_template`만 healthy |
| Supabase | 이번 health endpoint에서 실제 연결 검증을 하지 않음. DB 쓰기 요청도 하지 않음 |
| 질의 / 토큰 | 실제 chat 질의 0회, LLM 토큰 0. 승인된 15회 중 0회 실행 |
| 프로세스 | 검사 후 이번 작업에서 띄운 로컬 API 프로세스 종료 확인 |

연속된 provider 및 Neo4j 연결 실패가 확인되어 승인된 중단 조건에 따라 chat 요청을 보내지 않았다. 따라서 이번 승인 세션의 전체 응답시간, P50/P95, 첫 SSE/모델 출력, handoff, 호출별 실제 토큰·fallback/retry 통계는 산출할 수 없다. 연결 실패 상황에서의 예상 지연도 정상 서비스 성능과 혼동할 수 있어 수치로 만들지 않았다.

현재 실제 병목으로 확인된 것은 모델 응답시간이 아니라 dependency availability다. 순위는 (1) vLLM provider 연결 복구, (2) Neo4j 연결 복구 후 GraphBoost 및 그래프 경로 복구, (3) dense index의 공급 경로 및 readiness 점검이다. 연결 복구 뒤에도 실제 토큰 생성 15회를 실행하기 전에는 모델/네트워크 지연, 단계별 병목 또는 P95를 결론 내릴 수 없다.
## 승인 네트워크 재검증 및 15회 실제 측정 (최종 추가)

이 절은 앞의 “로컬 실제 서비스 측정 시도” 절에 기록된 당시 실패 상태를 갱신한다. 해당 절은 승인 네트워크 재검증 전의 관찰로 보존한다.

### 의존 서비스 연결 진단

| 의존성 | 승인 네트워크에서 확인한 결과 | 분류 및 의미 |
| --- | --- | --- |
| `vllm_primary`, `vllm_notice`, `vllm_example` | 설정된 `/v1/models` 요청이 HTTP 404 | endpoint/route 설정 불일치. 인증 거부나 전체 네트워크 차단으로 볼 근거는 없으며, 요청 경로가 해당 서버에서 제공되지 않음 |
| `openai_default` | 접근 가능, 실제 측정 요청 처리 | 외부 LLM 경로 정상. 설정된 자체 vLLM 경로의 fallback으로 사용됨 |
| Neo4j | 읽기 전용 `RETURN 1` 성공 | 이전 제한 네트워크 측정과 달리 승인 네트워크에서는 연결 확인. 서버 장애 증거 없음 |
| Supabase | 읽기 전용 REST 조회 HTTP 200 | 연결 정상. DB 쓰기나 데이터 변경은 수행하지 않음 |
| Dense index | 비활성, indexed count 0 | 공급자 장애가 아니라 embedding 설정 부재. 런타임 `config_from_env()`가 `None`, embedder 미구성이라 인덱스 pull 경로에 진입하지 않음. 현재 `.env`에 embedding model 설정이 없고, `VECTOR_STORE`도 명시적인 Supabase 공급 설정으로 확인되지 않음. 서비스는 BM25 경로를 사용함 |

`/health/ready`는 로컬 Engine의 공고/chunk 적재와 BM25 검색 가능 여부를 확인하는 readiness다. Neo4j, Supabase, LLM provider 상태를 종합하는 의존성 health check가 아니므로 외부 의존성이 unhealthy여도 `ready`를 반환할 수 있다. Graph/index/LLM health endpoint는 각각 해당 의존성을 별도로 확인한다. 이번 측정 환경에서 `.env`, 인증정보, DB 데이터, 서버 설정은 바꾸지 않았다.

### 측정 조건과 안전 범위

- 기존 `.env`를 subprocess 안에서만 읽었다. 값이나 토큰은 출력·기록하지 않았다. DB 검사는 읽기 전용이었고, API 요청에서는 테스트 harness의 합성 사용자와 no-op handoff 저장소를 사용해 DB/파일 쓰기를 막았다.
- 기존 정리 snapshot `20261129`(5,259 notices, 34,311 chunks)를 사용했다. sparse worktree에 데이터 사본을 만들지 않고 기존 프로젝트 데이터 경로를 런타임에서 참조했다.
- 서버는 `127.0.0.1:18766`에서 이번 측정용으로만 실행했고 종료했다. 종료 확인 시 해당 포트의 listener는 0개였다. 기존의 다른 프로세스는 건드리지 않았다.
- 다섯 시나리오(단순 질의, 검색/추천, 특정 공고 QA, 자격 판정, 비교)를 각 3회, 총 15회 실행했다. 각 시나리오의 첫 요청을 “cold”, 다음 두 요청을 “warm”으로 표기했다. 프로세스 전체에서 진짜 process-cold였던 것은 첫 요청뿐이며 나머지 시나리오의 첫 요청은 이미 기동된 프로세스의 첫 질의다. provider 내부 cold 상태는 측정하거나 보장하지 않았다.
- 추적은 subprocess에서만 활성화했다. 15개 요청 모두 HTTP 200, `answered`; DB 변경은 없었다. 실행 전후 C 드라이브 여유는 약 6.86 GiB 수준이었으며 4 GiB 중단 기준보다 높았다.

### 실제 응답 측정

단위는 초다. P95는 표본이 15개(하위 집단은 5개 또는 10개)뿐이라 참고값이며, nearest-rank 계산상 최대값이 되는 집단이 있다.

| 지표 | 전체 P50 | 전체 P95(참고) | 범위 |
| --- | ---: | ---: | ---: |
| HTTP 전체 응답 | 6.101 | 23.478 | 4.442–23.478 |
| 클라이언트에서 첫 SSE 이벤트 수신 | 1.029 | 16.048 | 0.828–16.048 |
| 클라이언트에서 첫 실제 token 이벤트 수신 | 5.523 | 23.307 | 3.583–23.307 |
| 서버 내부 첫 SSE 이벤트 계측 | 1.024 | 4.550 | 0.824–4.550 |
| handoff 대기 | 0.020 | 0.215 | 0.010–0.215 |

| 분류 | n | 전체 응답 P50 | P95(참고) |
| --- | ---: | ---: | ---: |
| 시나리오 첫 요청(cold 표기) | 5 | 6.930 | 23.478 |
| 반복 요청(warm 표기) | 10 | 5.955 | 8.782 |

시나리오별 전체 응답 중앙값은 단순 질의 5.809초, 검색/추천 7.610초, 공고 QA 5.544초, 자격 판정 4.625초, 비교 7.308초였다. 각각 3회에 불과해 비교나 일반화에 쓰기 어려운 작은 표본이다.

전체 첫 SSE의 긴 꼬리는 단순 질의 첫 실행(클라이언트 기준 16.048초, 첫 token 23.307초)에서 발생했다. 같은 질의의 반복은 5.304초, 5.809초였다. 첫 요청에서는 서버 내부 첫 SSE가 4.550초인데 클라이언트 첫 SSE가 16.048초로 차이가 커, 요청 시작 이후 첫 이벤트 생성 전에 cold 초기화/의존성 준비가 있었을 가능성이 있다. 이는 관측만으로 원인을 확정할 수 없으므로 코드 span별 후속 계측이 필요하다.

### LLM 호출량과 병목 관찰

- 15개 요청에서 논리 LLM 호출 127회(요청당 평균 8.47회), 입력 토큰 115,782, 출력 토큰 8,674(합계 124,456)가 추적됐다. 호출 수는 요청별 `[6, 6, 6, 9, 8, 8, 11, 10, 12, 5, 6, 6, 12, 11, 11]`이었다.
- 자체 vLLM `vllm_primary` 시도 6회와 `vllm_notice` 시도 5회가 404/ProviderUnavailable로 실패해 총 11회 fallback이 기록됐다. 최종 127개 성공 호출은 모두 `openai_default`에서 끝났고 retry는 0회였다. fallback/endpoint 오류가 정상 응답 경로에도 추가 시도와 대기 위험을 만든다.
- 목적별 집계(호출별 경과시간 합)는 다음과 같다. 이 값은 병렬 호출 구간을 포함하므로 행 간 또는 전체 합을 HTTP wall time에 더하면 안 된다.

| 호출 목적 | Agent | 호출 수 | 호출별 경과시간 합 | 평균 | 입력/출력 토큰 | fallback |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `answer_generate` | graph | 3 | 5.714초 | 1.905초 | 4,860 / 569 | 0 |
| `answer_sentence_guard` | notice | 74 | 80.423초 | 1.087초 | 28,324 / 2,648 | 1 |
| `answer_sentence_guard` | verdict | 11 | 11.464초 | 1.042초 | 5,375 / 588 | 0 |
| `input_guard` | orchestrator | 15 | 19.180초 | 1.279초 | 11,031 / 349 | 3 |
| `notice_answer_generate` | notice_qa | 12 | 36.426초 | 3.036초 | 31,119 / 4,380 | 6 |
| `qa_chunk_guard` | notice_qa | 12 | 16.887초 | 1.407초 | 35,073 / 140 | 1 |

호출별 합계는 약 170.1초지만 요청 간/요청 내 병렬성을 반영한 critical-path 시간이 아니며 실제 사용자 지연 기여분이 아니다. QA 출력 검사에는 `asyncio.create_task`/`gather` 병렬 구간이 있어 단순 누적은 특히 부정확하다. 이번 trace에는 각 호출의 요청 상대 시작·종료 span이 없어 병렬 중첩을 제거한 critical path를 계산할 수 없다. 클라이언트/서버 SSE 시각과 전체 wall time을 실제 지연 지표로 사용하고, 호출 목적 통계는 부하량/후보 식별 용도로만 해석한다.

### 우선순위 및 후속 확인

1. **P1 — vLLM endpoint 설정 확인:** 404를 내는 세 base URL 및 `/v1/models` 경로가 배포 서비스의 실제 route와 맞는지 서비스 소유자가 확인해야 한다. 서비스 자체의 장애라고 단정할 수는 없다. 올바른 URL 확인 뒤에만 fallback 비율과 응답 시간 재측정이 의미 있다.
2. **P1 — 첫 요청 지연 원인 분해:** 서버 request-start, dependency setup, retrieval init, 첫 provider attempt까지의 상대 span을 연결해 cold 요청의 11초가량의 SSE 전달 전 격차를 좁혀야 한다. 현재는 초기화 지연 가능성만 관측됐다.
3. **P1 — 반복 sentence guard 호출 검토:** notice agent `answer_sentence_guard`가 74회로 가장 많다. 안전성 검사를 제거하지 말고 문장 단위 검사의 병렬도/필요 조건/중복 결과 재사용을 추적 span으로 확인한 후 판단한다.
4. **P2 — Dense 공급 설정:** Supabase 연결은 정상이나 embedding 설정이 없어 dense retrieval을 사용하지 않는다. embedding 모델과 index의 호환성 및 공급 경로를 소유자가 확인해야 하며, 이번 진단에서 설정이나 DB를 변경하지 않았다.
5. **P2 — 실제 서비스 관측성:** 측정은 local API + 기존 실제 DB/LLM 연결을 사용했지만 합성 사용자/no-op 저장소와 단일 로컬 프로세스에서 수행됐다. 운영 인증, 운영 저장소 write path, 동시 사용자 처리 및 실제 운영 서버 장애 여부는 검증하지 않았다.

이번 재검증에서는 최적화 코드, DB, `.env`, 배포 설정을 수정하지 않았다. 커밋, 푸시, PR도 수행하지 않았다.

## 응답 속도 최적화 검토 (2026-12-29)

### vLLM 404 원인

`config/models.yaml`은 `VLLM_BASE_URL`을 OpenAI 호환 API의 base URL(`/v1` 포함)로 사용하고, `vllm_primary`와 `vllm_notice`가 같은 base URL 환경변수를 공유한다. health probe는 OpenAI SDK의 `models.list()`를 호출하므로 최종 경로는 설정 base URL에 `/models`가 붙은 `/v1/models`다. 승인 네트워크에서 이 경로가 404를 반환했다. 따라서 현재 증거로는 서버가 응답하지 않는 문제가 아니라 base URL의 경로 또는 그 앞의 proxy route가 OpenAI 호환 `/v1/models`를 제공하지 않는 설정 문제다. 모델 ID 오류는 보통 chat completion 요청의 응답에서 확인되므로, 현재 확인된 `/v1/models` 404의 직접 원인으로 단정하지 않는다. `.env` 값을 노출하거나 바꾸지 않았고 endpoint 소유자 확인 없이는 수정할 수 없다.

LLM router는 실패 provider로 fallback하고, 반복 오류에는 provider circuit breaker를 적용한다. 하지만 역할별 provider가 같은 host를 공유하며 404는 host-down 상태(502–504)와 다르게 분류된다. 따라서 서로 다른 provider 이름이 동일 endpoint를 반복 시도할 수 있고, breaker cooldown 경과 뒤 재시도가 다시 나타날 수 있다. 실측 11 fallback은 이 구조와 일치한다. 영구 404를 더 오래 차단하는 변경은 정상적인 endpoint 복구 뒤 회복을 늦출 수 있어 이번에는 적용하지 않았다.

### 첫 요청 지연 분리 결과와 한계

- 코드 경로에서 `APP_WARMUP` 기본 정책은 local 환경에서 warm-up을 끈다. `api/main.py`의 `warm_up()`은 판정 엔진, retriever, notice service, 정리 원문 등을 미리 만들며 코드 주석은 엔진 cold load가 약 6–9초 걸릴 수 있다고 기록한다. 첫 요청 시 `get_orchestrator()`가 lazy dependency를 만들므로 첫 요청 지연 후보가 된다.
- 기존 측정에서 첫 전체 응답은 23.478초, 클라이언트 첫 SSE는 16.048초, 서버 내부 첫 SSE 계측은 4.550초였다. 클라이언트 첫 SSE가 내부 첫 SSE보다 약 11.498초 늦다. 이는 handler 진입 전 dependency 로딩 또는 ASGI 전달 경로를 우선 조사할 근거지만, 그 시간에 엔진·provider·검색 중 무엇이 얼마를 차지했는지는 기존 로그에 span이 없어 분할할 수 없다.
- LLM provider 호출별 elapsed와 목적별 집계는 확보했으나 각 span의 요청 상대 시작/종료시각은 보존하지 않았다. 그래서 병렬 호출의 겹침을 제거해 첫 응답 critical path에 연결할 수 없다. 관측된 answer generation과 guard 시간의 합을 실제 wall delay로 부르지 않는다.
- 검색·Agent 단계는 실제 호출 trace의 개별 시작/종료 span이 없으며, SSE 이벤트만으로도 dependency setup과 retrieval 실행 시간을 분리할 수 없다. 정확한 분해에는 opt-in stage span을 추가해야 한다. 이번 작업에서는 측정 신뢰성이 없는 값을 만들지 않았다.

### 안전한 최적화 후보 평가

| 후보 | 코드/관찰 | 결정 | 위험 |
| --- | --- | --- | --- |
| vLLM 404 반복 시도 줄이기 | 역할 provider가 같은 endpoint를 공유하나 오류가 host-down이 아니라 provider 오류로 분류됨 | 미적용. 지속 오류 전용 cooldown은 endpoint 복구 감지를 늦출 수 있고, 먼저 올바른 endpoint를 운영 소유자가 확인해야 함 | fallback 지연 감소 가능성, 정상 복구 후 자체 모델 사용 지연 위험 |
| output guard 병렬화 | `guard_check.ordered_check()`는 sentence 순서를 유지하며 선행 문장 검증 task를 스트림 도착과 겹쳐 실행. notice QA도 출력 guard task를 만들고 완료 순서에 맞춰 drain함 | 이미 구현되어 있어 변경 없음 | 동시성 한도를 높이면 provider 과부하 또는 취소 복잡도 증가 |
| grade/독립 검사 병렬화 | QA grade vote는 `asyncio.gather`로 실행됨 | 이미 병렬이므로 변경 없음 | 불필요한 재병렬화만 추가할 수 있음 |
| 같은 LLM 호출 결과 재사용 | 동일 role이라도 sentence, chunk, 목적/스키마가 다름. trace에는 동일 payload가 중복됐다는 증거가 없음 | 미적용. exact prompt cache는 무작위 생성 및 사용자/근거 경계에 영향 가능 | 잘못된 답변 또는 근거 재사용 위험 |
| 시작 시 warm-up | 이미 구현돼 있고 local은 기본 비활성. 배포 환경은 기본 활성 | 코드 변경 없음. local 실행 시 subprocess에서만 warm-up 켠 비교는 cold/warm 조건을 바꾸므로 동일 조건 A/B가 아님 | 시작 시간/자원 사용 증가 |

실제 기록과 코드 흐름에서 품질을 그대로 보존할 수 있는 중복 LLM 호출이나 순차 독립 호출은 확인되지 않았다. 따라서 Guardrails/판정/근거의 의미를 바꾸지 않는 저위험 코드 변경으로 확정할 후보가 없다. 효과가 입증되지 않은 cache, circuit-breaker 정책 확대, warm-up 기본값 변경은 추가하지 않았다.

### 회귀 검증 및 재측정 판단

기존 sparse worktree의 `.venv`로 계측·LLM failover·Orchestrator·Guardrails·QA·Text2Cypher·판정 관련 집중 테스트를 실행했다. 결과는 **265 passed, 95 subtests passed, 1 failed, 15 errors**다. goldset 오류 15건은 v1/precheck5 개발 fixture의 `condition_review.jsonl` 부재 8건과 v1.1/remaining25 개발 fixture의 `condition_review.jsonl` 부재 7건이다. 유일한 fail인 `test_verdict_summary.py::TestVerdictSummary::test_fit_question_picks_met_notices_first`는 sparse checkout에서 `data/.../지역코드.csv`가 없어 setup 단계에서 실패했다. 이 검증에서는 production code fail로 판정할 결과가 없으며, 누락 평가 자료를 복사하지 않았다.

기존 15회 측정의 정확한 질문 문자열과 실행 harness는 worktree에 보존되어 있지 않다. `tools/measure_service_latency.py`는 Neo4j 읽기 경로 전용 도구로 해당 요청 15개를 재현하지 않는다. 새 질의를 임의로 만들어 재측정하면 “기존과 동일한 질의” 조건을 충족하지 않고, 변경된 호출 흐름도 없으므로 외부 LLM 호출 비용만 발생한다. 이에 post-optimization 15회 재측정은 수행하지 않았다. vLLM endpoint 상태도 기존과 동일하게 404였으므로 provider recovery 효과와 코드 개선 효과를 섞은 비교는 없다.

이번 단계에서 기존 계측 구현을 제외한 기능 코드 변경은 없다. 따라서 기존 고정 평가셋에서 판정 품질이나 오확정이 변할 수 있는 코드 변경도 없었다. 다만 고정 평가셋 재실행은 sparse 데이터 부재로 완료되지 않았다. 보고서/기존 변경사항은 보존했고, 커밋·푸시·PR은 하지 않았다.
## 최종 단계: 초기 요청과 기존 Warm-up 비교

`tools/measure_chat_warmup.py`로 별도 Python 프로세스 두 개를 순서대로 실행했다. 각 실행은 임의의 loopback 포트에 실제 FastAPI 앱을 띄우고 종료한다. 기존 `.env`는 프로세스 내부에서 읽고 정리 스냅샷 `20261129`를 원래 위치에서 읽었다. 합성 사용자와 읽기 전용 측정 대역을 두어 검수·제보 저장과 비용 파일 쓰기를 막았다. 두 실행에서 서비스에 응답한 provider는 모두 `openai_default`였으며 자체 vLLM fallback은 그대로 관측됐다. Dense 및 GraphBoost가 정상인 배포 환경의 수치로 확대할 수 없다. 이번 로컬 실행에서는 GraphBoost 준비 중 sparse 데이터 경로에서 파일 누락이 기록됐다.

재현 명령은 worktree에서 기존 Python 환경으로 실행한다. 도구에 세 요청의 입력을 고정했다. 새 프로세스에서 수출 바우처 검색을 먼저 요청하고, 같은 검색을 반복한 뒤 `KSTARTUP:179740` 자격을 묻는다. 이전 15건에서 읽을 수 있는 것은 정리된 기준선이며, 아래 결과는 새로 고정한 질의에 대한 비교다.

```powershell
& ..\..\.venv\Scripts\python.exe tools/measure_chat_warmup.py --project ../.. --warmup off
& ..\..\.venv\Scripts\python.exe tools/measure_chat_warmup.py --project ../.. --warmup on
```

| 측정값 | Warm-up 끔 | Warm-up 켬 |
| --- | ---: | ---: |
| 실행 시작부터 HTTP 수신 가능 | 4.18초 | 3.23초 |
| 실행 시작부터 Warm-up 전체 완료 | 해당 없음 | 28.37초 |
| 첫 검색 요청부터 첫 SSE | 17.99초 | 1.27초 |
| 첫 검색 요청부터 첫 답변 토큰 | 23.32초 | 6.72초 |
| 첫 검색 요청부터 완료 | 23.55초 | 7.25초 |
| 실행 시작부터 첫 검색 완료 | 27.84초 | 35.65초 |
| 반복 검색 요청부터 완료 | 7.17초 | 6.82초 |
| 자격 질의 요청부터 완료 | 6.60초 | 4.41초 |

ON 측정은 기존 백그라운드 Warm-up 작업이 끝날 때까지 기다린 뒤 첫 사용자 요청을 보냈다. HTTP 수신 가능 시점과 Warm-up 완료 시점은 별개다. `/health/ready`는 세 요청 뒤 양쪽에서 200이었다. 첫 요청 전에 호출하면 꺼진 프로세스에서도 엔진을 먼저 적재할 수 있어 초기에 폴링하지 않았다. 시작 직후 실제 트래픽과 Warm-up이 경쟁하는 조건은 측정하지 않았다.

- **초기화:** OFF의 첫 검색에서 엔진 생성 4.80초, 첫 LLM 클라이언트 생성 2.94초, 검색기 준비 5.32초, 오케스트레이터 조립 0.07초였다. 클라이언트 첫 SSE 17.99초와 서버 스트림 내부 첫 SSE 4.22초의 약 13.77초 차이 대부분이 이 준비 구간과 맞는다. ON에서는 해당 작업이 백그라운드에서 수행됐다. Warm-up 자체가 약 25.12초 걸렸다.
- **Provider 연결:** OFF 첫 요청에서 최초 OpenAI TCP 15ms, TLS 17ms였고, 최초 vLLM TCP 25ms와 TLS 27ms가 관측됐다. 클라이언트 생성과 원격 연결을 각각 기록했다. 추론을 포함한 응답 헤더 대기와 모델 첫 출력은 원본 JSON에 별도 시각으로 남겼다.
- **검색과 Agent:** 첫 검색의 실제 Hybrid 검색은 OFF 46ms, ON 99ms였다. 공고 QA Agent 전체는 각각 5.53초와 5.96초로, LLM과 근거 검사 등 하위 구간을 포함한다. Agent 구간과 그 안의 검색·모델 구간을 합산하지 않는다.
- **SSE 전달:** ASGI 진입부터 첫 body 생성까지 OFF 17.96초, ON 1.26초였다. 서버가 첫 body를 생성한 시각과 loopback 클라이언트 수신 시각의 차이는 각각 약 0.6ms와 7ms였다. 운영 프록시·브라우저 전달 시간은 이 수치에 포함되지 않는다.

| 관측값 | OFF 사용자 3건 | ON 사용자 3건 | ON 준비 질의 |
| --- | ---: | ---: | ---: |
| 논리 LLM 호출 | 21 | 20 | 9 |
| 입력 / 출력 토큰 | 19,292 / 1,317 | 19,050 / 1,421 | 6,105 / 668 |
| fallback / retry | 5 / 0 | 2 / 0 | 4 / 0 |

측정한 여섯 요청 모두 `answered`였고 두 모드에서 검색의 route·retrieval·citation·done 이벤트를 확인했다. 자격 질의는 양쪽 모두 `NEEDS_CHECK`였고 요건 이벤트 5건을 반환했다. 생성된 토큰 수와 분할은 달랐다. 한 쌍의 실행으로 전체 답변 품질 동등성, 오확정률, 또는 반복 요청의 속도 차이를 판정할 수 없다. Warm-up 실행 이후 첫 검색이 빨라진 관측에는 백그라운드 초기화와 provider circuit breaker 상태가 함께 반영돼 있다.

### 회귀 검증 및 결정

Warm-up, handoff, LLM 계측, 오케스트레이션, Guardrails, 공고 QA, 판정 요약 및 Gold 스키마 집중 회귀에서 수집한 154건이 통과했다. 이 중 153건과 subtest 5건은 같은 실행에서 통과했고, 한 건은 나라장터 원본 경로를 읽기 전용으로 연결해 개별 재실행했다. 누락됐던 지역 코드표, Gold fixture와 공고 원본은 기존 파일을 직접 읽었으며 복제하지 않았다. 신규 측정 도구는 Ruff와 `py_compile`, 기존 추적 파일은 `git diff --check`를 통과했다.

고정 47건은 입력 해시 확인 후 기준일 2026-12-04, 확보된 검수 스냅샷과 판정 경로로 읽기 전용 재평가했다. Accuracy **46.81% (22/47)**, Macro F1 **0.3251**, 틀린 확정 **0건**이었다. 신청 불가 6건, 확인 필요 41건이다. 이는 이번 코드 기준의 판정 품질 점검이며 Warm-up에 따른 품질 향상 수치로 해석하지 않는다.

기존 Warm-up은 서버 준비 후의 첫 요청 지연을 줄였다. 이번에는 콜드 시작부터 첫 답변 완료까지의 시간과 모델 사용량이 늘었으므로 서비스 기본값 변경을 적용하지 않는다. 이 작업은 측정 도구와 결과로 종료한다. 운영 환경에 남은 과제는 자체 vLLM의 `/v1/models` 경로 확인, Dense 공급 설정과 GraphBoost 입력 점검, 그리고 배포 직후 실제 트래픽이 준비 작업과 겹칠 때의 측정이다. 원본 JSON 두 건은 로컬 작업본 밖의 `tmp/latency-warmup-local-results-20261229/`에 보관했다.

## 푸시 전 판정 회귀 비교

같은 고정 입력 47건, 원본 정리 데이터와 검수 스냅샷, 기준일 2026-12-04를 사용했다. 각 코드를 별도 프로세스에서 읽기 전용으로 실행했다. 기준 커밋 `a7abd42`, 계측 적용 작업본, 최신 main `0a42c5d`가 모두 47건의 개별 판정에서 일치했다. Accuracy는 46.81% (22/47), Macro F1은 0.3251, 틀린 확정은 0건이었다. 과거 보고서의 다른 시점 수치와의 차이는 이 계측 변경에서 재현되지 않았다.

최신 main의 Text2Cypher 조회 검증과 쿼리 정규화를 반영했다. 계측 변경은 모델 호출 위치의 추적 정보와 import 추가 두 구간으로 제한된다. 통합 직후 고정 47건을 다시 실행해 동일한 판정을 확인했다.

최종 집중 회귀는 447건과 subtest 95건이 통과했다. sparse 환경의 용어 사전 누락으로 실패한 `test_company_size_called_a_formality_still_counts` 한 건은 기존 원본을 직접 읽어 개별 재실행에서 통과했다. Python 파일 13개를 컴파일했고 Ruff 신규 지적은 0건, 기존 지적은 11건이었다.
