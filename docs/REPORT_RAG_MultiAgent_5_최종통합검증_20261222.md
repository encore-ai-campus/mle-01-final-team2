# Multi-Agent·GraphRAG 고도화 최종 통합 검증

2026-12-22. 전체 회귀 기준 main은 `4ce2da6d248746f7397138e0506e7ad704c1fc29`다. 원래 작업 브랜치 `feature/multi-agent-graphrag-enhancement`의 HEAD는 `450f4c8`이며 시작 시 main보다 33커밋 뒤였다. 검증 worktree `tmp/stage5_integration`은 백업·데모 도구가 추가된 `407cf66`을 거쳐 가드·검수 변경을 포함한 `3cb04964ff731827edfa7f7b0bfde97aa66879af`로 fast-forward했다. 두 변경분 모두 커밋 후보와 파일이 겹치지 않았다.

## 종료 상태

| 항목 | 상태 | 확인 결과 |
|---|---|---|
| 최신 main 통합 | 완료 | 자체 변경을 선별 적용했다. main의 LLM 장애 전환, readiness, 저장소 오류를 포함해 검증했다. |
| 최신 main 전체 pytest | 완료 | `4ce2da6` 통합본 2,806 passed, 135 skipped, 실패 0. |
| Multi-Agent 계약 | 부분 완료 | Mock E2E 32/32, 1 skip. 실제 공고 데이터의 로컬 실행에서 복수 공고 선택과 추천 성공은 확인되지 않았다. |
| BM25·BM25+Graph | 완료 | 동일 qrels 48개와 2026-11-29 정리층에서 두 방식 모두 3.2 기준 지표를 재현했다. |
| 고정 자격 판정 | 완료 | 24/47, Accuracy 51.06%, Macro F1 0.3660, 오확정 0. |
| 코드 품질 | 완료 | 통합 변경의 import 정렬 지적 4건 수정. 변경된 줄의 Ruff 지적 0건, Python 컴파일 및 diff 검사 통과. |
| 실환경 모델 E2E | 외부 차단 | vLLM은 404. 외부 OpenAI에 실제 평가 요청을 전달하는 실행은 자동 승인 검토에서 거부됐다. |
| Dense·Dense 포함 Hybrid | 외부 차단 | 호환 임베딩 endpoint와 runtime 모델 설정이 미확정이다. |
| 운영 E2E 시나리오별 성공률·지연 | 미검증 | 로컬 서비스와 Mock 결과를 운영 지표로 합산하지 않았다. |

## 초기 상태와 단계별 변경

| 단계 | 문제와 수행 결과 |
|---|---|
| 0.5 | Neo4j·Supabase 읽기 경로와 데이터 제약을 확인했다. 0단계 추적 테스트 기준선은 2,362 passed였다. 격리 Gold 평가는 19/47, 운영 검수 적용 기준은 24/47이다. |
| 1 | Router·Supervisor·Agent의 공고 참조 전달과 시나리오 검증 공백을 찾았다. |
| 2 | Mock 경로와 성공 조건을 구체화했다. 서비스 범위 밖 질의가 자격 판정으로 들어가지 않도록 제어하고 미확정 판정 전달을 검사했다. |
| 2.5 | 32개 Mock 시나리오 검증 범위를 복원했다. 읽기 연결을 확인했으며 실데이터 추천·비교는 후보 부재와 경로 제약이 남았다. |
| 3 | Dense endpoint 및 검색 근거 부족, Neo4j 구조와 공고 근거의 연결 제약을 분리했다. |
| 3.1 | 비교 라우팅과 공고별 후보·판정 전달을 개선하고 BM25 보조 정규화를 도입했다. 초기 비교에서 Strict Recall이 0.3743에서 0.3726으로 내려갔다. |
| 3.2 | BM25 가중치를 0.05로 조정해 Strict Recall을 0.3743으로 회복했다. Dense 미설정 시에도 Graph rerank를 연결하고 404를 확인했다. |
| 4 | Graph 대체 QA에 공고 범위를 전달하고 이미 완료한 QA의 중복 실행을 제거했다. 공고별 Graph 점수 재사용과 검색 단계 계측을 추가했다. |
| 5 | 분리 worktree에서 최신 main과 통합하고 전체 회귀, Mock E2E, 검색과 고정 47건을 재실행했다. 새 기능 구현 없이 평가했다. |

12월 21일의 28/47과 59.57%는 검수 입력 버전이 다른 보존 수치다. 동일한 검수 입력에 대한 비교는 5단계의 24/47 기준을 사용한다.

## 통합과 PR 후보

main과 겹친 파일은 `.env.example`, `agent/agents/notice_qa.py`, `agent/orchestrator.py`, `api/dependencies/__init__.py`, `tests/test_orchestration.py` 다섯 개다. 네 파일은 3방향 병합됐다. API 의존성의 충돌은 `.env`에서 Graph 설정을 읽은 후 main의 `watch_retriever`를 적용하도록 병합했다. main의 4xx 장애 전환, 시간 상한, 저장소 503 및 계측을 포함했다. 자격 정책 파일과 고정 Gold는 변경하지 않았다.

| 역할 | 승인 후 커밋·PR에 포함할 후보 파일 |
|---|---|
| Router·Supervisor | `agent/orchestrator.py` |
| 검색·근거 전달 및 계측 | `agent/agents/notice_qa.py`, `agent/rag/graph_boost.py`, `agent/rag/hybrid.py`, `api/dependencies/__init__.py`, `tools/graphrag/search.py` |
| 런타임 설정 예시 | `.env.example` |
| Mock 시나리오 | `tools/eval_e2e.py`, `tests/eval_fake_api.py`, `tests/test_eval_e2e.py` |
| 계약 및 회귀 | `tests/test_agent_contracts.py`, `tests/test_bm25_query_fusion.py`, `tests/test_embed_prefix_rrf.py`, `tests/test_graph_boost_neo4j.py`, `tests/test_orchestration.py`, `tests/test_search_dependencies.py` |
| 검증 기록 | 이 보고서와 기존 단계별 보고서 중 PR 설명에 필요한 자료 |

격리 worktree의 `probes/`, 평가 실행용 `tmp/`, 로컬 `.env`, 비추적 N01·검수 자료는 커밋에서 제외한다. 5단계 검증에서 기존 작업 브랜치, stash 8개, 미커밋 변경, 팀원 작업을 보존했다. 최종 반영용 브랜치는 `feature/multi-agent-graphrag-final`이다.

## Multi-Agent 정합성의 성공 조건

| 검증 | 성공 조건과 관측 결과 |
|---|---|
| Router 및 실행 순서 | 예상 Agent와 순서가 일치하고 서비스 밖 요청은 판정에 넘기지 않는다. Mock 표본에서 통과. |
| 후보·프로필·근거 | 검색 후보, 후속 QA, 인용 공고가 같은 ID를 사용하고 이전 프로필을 재사용하지 않는다. Mock handoff·범위·후속 질문 검사 통과. 외부 모델 생성 문장 검증은 미실행. |
| 비교 | 둘 이상의 대상이 지정되어 각 공고의 조건과 판정이 분리되어야 한다. Mock 전달 검사 통과. 실제 공고를 사용한 대화형 비교는 두 대상에 대한 정상 답변을 확인하지 못했다. |
| 판정과 설명 | 엔진 verdict가 보존되고 `NEEDS_CHECK`나 `UNKNOWN`이 확정으로 변하지 않아야 한다. Mock 전달 및 47건 오확정 검사 통과. 자격·제외·우대 및 AND/OR는 기존 엔진 회귀 범위이며 실제 모델이 생성하는 설명의 논리 보존은 미검증. |
| Graph fallback | 원래 요청의 공고 범위를 QA에 넘기고 성공한 대체 QA를 반복하지 않아야 한다. 집중 및 전체 회귀에 관련 테스트를 포함했다. |
| 장애와 근거 부족 | 저장소·모델 장애와 정상 호출의 근거 부재를 구분해야 한다. 고장 주입과 검색 fallback 회귀에 포함했다. `NO_MATCH`나 `SERVICE_DEGRADED`를 추천·QA 성공으로 집계하지 않았다. |

Mock E2E는 기존 33개 전체를 실행 대상으로 두었다. 32개 통과, 외부 모델 장애를 직접 강제하지 않는 L01 1개 skip이다. 가짜 하위 Agent를 쓴 API/Supervisor 측정은 평균 22 ms, P95 34 ms였다. 실제 운영 DB와 LLM 지연, 처리량 및 요청 단위 비용은 미측정이다.

## 검색과 자격 평가

| 같은 qrels의 검색 방식 | Recall@5 | Strict Recall@5 | Precision@5 | nDCG@10 |
|---|---:|---:|---:|---:|
| 초기 BM25 | 0.2565 | 0.3743 | 0.7200 | 0.6335 |
| 최종 BM25 | 0.2588 | 0.3743 | 0.7250 | 0.6348 |
| 최종 BM25 + Neo4j Graph 재정렬 | 0.2787 | 0.4254 | 0.7750 | 0.6753 |

48개 중 일반 40개가 지표 분모이며 negative 8개는 별도다. GraphBoost는 Neo4j 소스로 실제 활성화됐고, 재정렬 풀에서 Graph 가산이 적용된 질의는 17개였다. 최적화 전후 동일 후보 48개 질의의 점수 및 순위가 모두 같았다. Graph 처리 평균은 로컬 warm 반복 측정에서 질의당 0.136 ms → 0.113 ms였다. Neo4j 초기 로딩은 5.45초였으며 실제 API 응답시간과 구분한다. 연결 실패·손상 인덱스 fallback, 공고 ID 보존과 공고당 한 번의 점수 계산은 회귀 테스트에 포함했다.

고정 47건은 2026-12-04 기준 프로필과 운영 검수 JSONL의 격리 복사 경로를 사용했다. 작업 트리의 4단계 결과와 사례별 판정 변경은 0/47이다. 24/47, Accuracy 51.06%, Macro F1 0.3660, 오확정 0건을 유지했다. 47개 중 39개 응답이 `NEEDS_CHECK`이므로 이 수치로 실환경의 오확정률을 일반화할 수 없다.

## 실환경 제한 및 대체 확인

사전 확인은 공급자별 짧은 합성 메시지 한 번이었다. vLLM primary는 HTTP 404, OpenAI fallback은 합성 메시지에 응답, Dense 설정은 비활성이었다. 자동 승인 검토는 실제 프로필과 공고 문맥을 외부 OpenAI에 전송할 수 있는 E2E 명령을 거부했다. 평가 요청의 payload 범위와 외부 목적지 승인이 필요하다. 거부된 실행은 재시도하지 않았다. 따라서 기존 14개 시나리오의 **실제 LLM 포함 실행은 미검증**이다.

대신 외부 모델·DB를 끄고 실제 공고 스냅샷과 합성 프로필로 로컬 서비스 경로를 실행했다. 기존 14개 시나리오는 프로필 2회 요청을 포함해 15회이고, 실제 공고 두 건을 선택한 비교 C02를 별도로 추가했다. 안전한 차단·정보 부족 보류, 단일 공고 후속 질의, 프로필 3→12년 요약을 관측했다. 일반 QA와 단일 판정 일부는 근거 또는 판정 이벤트를 내고 `SERVICE_DEGRADED`로 끝났다. 추천은 `NO_MATCH`, 복합 질의는 후보 부재, 비교 C01은 한 건만, C02는 `INSUFFICIENT_PROFILE`로 종료했다. 16개 전체를 성공으로 집계하지 않는다. Graph 연결·가산 실측은 검색 평가에 한정된다.

로컬 16개 요청의 종료 상태는 answered 3, degraded 6, held 5, refused 2였다. 기동 비용을 포함한 평균은 399.8 ms, P95는 2,474 ms였다. retrieval 이벤트 6건, 논리 LLM 요청 7건을 기록했으며 외부 모델 호출과 운영 지연 측정에는 해당하지 않는다. 단계별 Agent 시간은 각 케이스의 `runs`에 있다.

하위 컴포넌트를 별도로 호출했을 때 실제 두 공고의 마감 정보가 각각 해당 공고 ID를 인용했고, 추천 후보 생성 서비스는 후보 355개 중 반환 상위 5개를 모두 `NEEDS_CHECK`로 보존했다. 두 결과는 하위 QA와 후보 생성의 정상 동작을 확인한 것이다. 대화형 비교가 같은 두 ID를 고르고 답하는지와, 후보가 대화형 추천까지 전달되는지는 미충족이다. 세부 결과는 `tmp/stage5_component_probe.json`에 있다.

## Supabase·Dense 후속 절차

4단계 읽기 전용 집계는 Supabase 40,386행 중 현재 청크와 ID·해시가 모두 같은 21,976건, 현재 청크 중 증분 후보 최대 12,335개였다. 15,804건과의 차이는 미확정이다. 이번 단계에서 운영 DB 쓰기 및 재임베딩을 하지 않았다.

1. `blanden77/jiwongak-embeddinggemma-2-ft-nat`의 배포 revision과 endpoint 경로를 복원한다. 기존 768차원, 문서·질의 prefix, 토크나이저, 최대 길이, pooling, 정규화, 거리 함수를 원본 빌드와 확인한다.
2. 동일 원문 표본의 저장 벡터와 질의 벡터를 비교하고 corpus 기준 스냅샷을 확정한다. 최신 ID·해시 목록을 다시 계산하고 동일 ID/변경, 다른 ID/동일 원문, 신규, 오래된 항목을 나눈다.
3. 쓰기 승인 이후 격리 인덱스에서 신규·변경 청크만 생성한다. 오래된 벡터는 유효한 스냅샷의 소속 여부를 확인하고 제외 또는 삭제 후보를 구분한다. 모델 호환이 불확실하면 기존 벡터와 섞지 않는다.
4. Dense와 BM25+Dense+Graph를 동일 qrels로 검증하고 실제 14개 시나리오, 고정 47건, 전체 회귀를 실행한다. 기준 충족 후 색인 단위로 전환한다.
5. 기존 벡터 인덱스와 런타임 구성을 보존하고 장애 시 이전 버전 또는 BM25+Graph로 복귀한다. 운영 corpus와 무관하다고 확인되기 전에는 오래된 벡터를 삭제하지 않는다.

## 재현과 품질 검사

- `4ce2da6` 통합 worktree에서 전체 pytest는 **2,806 passed / 135 skipped / 0 failed**, 경고 808건, subtest 651건 통과였다. 실행 명령은 프로젝트 가상환경의 `python -m pytest -q`이며 별도 운영 `.env`를 복사하지 않았다. 로그는 `tmp/stage5_pytest.log`다. 과거 `d5a5a94` 전체와 `0c97ad8` 집중 결과를 합산하지 않았다.
- 고정 47건 결과는 `tmp/stage5_fixed47.json`이며 검색 결과는 `tmp/stage5_search.json`, Mock 결과는 `tmp/stage5_mock_e2e.json`, 로컬 공고 데이터 서비스 확인은 `tmp/stage5_local_service_utf8.json`이다.
- 최종 정리에서 통합 변경의 import 정렬 지적 4건을 수정했다. 변경된 줄의 Ruff 지적은 0건이다. 파일 단위 검사에서는 기존 main의 I001 1건과 B008 9건이 남아 있다. Python 변경 파일 15개의 `py_compile`과 `git diff --check`가 통과했다. 변경 줄에서 자격 증명 형식 패턴은 발견되지 않았다.
- 별도 N01 실행은 기존 두 KeyError를 재현했다. 추가 `StopIteration`은 격리 worktree에 ignored 운영 queue 원본을 복사하지 않아 해당 공고를 읽지 못한 결과다. 그 검사는 전체 pytest 집계에서 분리했다.

### 최종 정리 시 skip 차이

기존 로컬 전체 회귀는 2,894 passed / 40 skipped / 기존 실패 2건이었다. 최신 main 격리 환경의 135 skip을 테스트 ID와 사유로 수집하고, 해당 ID가 로컬에서 수집되는 105건을 따로 실행했다. 재실행 결과는 65 passed / 40 skipped였다.

이전 별도 검사에서 사용한 N01 프로브를 pytest 수집 경로 밖으로 보존한 뒤 전체 회귀를 다시 실행했다. 최종 결과는 2,806 passed / 135 skipped / 실패 0건, 경고 808건, subtest 651건 통과였다. 기존 미추적 N01 KeyError 자체가 수정된 것은 아니다.

이후 `407cf66`에서는 신규 백업·데모 테스트와 통합 회귀 214건이 통과했다. 최종 커밋의 기반인 `3cb0496`에서는 변경된 가드·QA·검수 테스트와 통합 회귀 225건이 통과했다. 후속 main 두 커밋의 검사는 변경 범위 회귀이며 전체 pytest 집계와 별개다.

| 범위 | 유지된 skip | 새 skip | 근거 |
|---|---:|---:|---|
| 로컬 데이터·산출물 부재 | 35 | 68 | 로컬 재실행에서 65개가 통과했다. v4의 원자 조건, 공고 논리, 이전 평가 청크가 없는 3개 모듈은 격리본에서 수집 단계에 모듈 단위로 skip됐다. |
| 실행 환경 및 최신 main | 4 | 27 | 기본 Windows pytest 환경의 bash 탐지 조건이다. 새 27건은 main의 배포 복구 스크립트 테스트다. |
| 기존 평가 지문 불일치 | 1 | 0 | 과거 P4 평가 입력 지문이 현재 실행과 일치하지 않는다. |
| 환경변수·외부 서비스 | 0 | 0 | 집계된 skip 추가분의 직접 원인에 해당하지 않는다. 실환경 LLM/Dense 검증 차단은 별도 항목이다. |
| 합계 | 40 | 95 | 격리본 skip 135건. |

로컬에서만 수집된 145개 ID 중 141개는 위 v4 모듈 3개의 매개변수 사례였다. 나머지 4개는 N01 3건과 source-review 1건으로 원래 로컬의 미추적 테스트다. 반대로 main 저장소 장애, LLM failover, readiness, 배포·파이프라인 관련 테스트 147개 ID가 격리본에서 추가됐다. 따라서 전체 수집 수는 2,936개에서 2,938개가 됐다. 모듈 수집 skip 3건은 수집 ID 수에는 포함되지 않고 종료 요약의 skip에는 포함된다.

이 범위 차이로 과거 자격 평가 산출물을 이용한 검증은 격리본에서 줄었다. 이번 변경에 직접 해당하는 Agent 계약·오케스트레이션·BM25·GraphBoost·검색 의존성·장애 주입·LLM failover 테스트에는 skip이 없었다. 고정 Gold 47건, Mock E2E와 읽기 전용 두 검색 기준선은 import 정리 뒤 별도로 재현했다. 제한 자료 및 ignored 운영 파일을 검증이나 커밋의 필수 입력으로 추가하지 않았다.

### 실행 명령

검증 시 `APP_TELEMETRY_ENABLED=0`을 사용한다. 고정 47건은 저장소에 추적된 운영 검수 파일의 격리 복사본을 사용한다. 출력 경로는 아래처럼 명시한다.

```sh
python -m pytest -q -rs
python -m pytest -q tests/test_eval_e2e.py
python -c "from pathlib import Path; from tools import run_service_reviewed_queue_eval as e; e.OUT=Path('tmp/fixed47.json'); e.OUT.parent.mkdir(exist_ok=True); e.main()"
```

검색 평가에서 정리층 스냅샷 `20261129`와 `data/eval/retrieval/v1/qrels.jsonl`을 사용한다. Neo4j 검증 계정은 읽기 권한만 제공하고 아래 평가를 실행한다. 결과의 `rrf` 이름은 이 구성에서 BM25+Graph를 의미한다.

```python
from agent.rag.graph_boost import load
from api.dependencies import get_graph_repo
from tools.graphrag.engine import Engine
from tools.retrieval_eval import Retrievers, evaluate

retrievers = Retrievers(Engine(use_cleaned=True), None)
retrievers.hybrid.k = 30
evaluate(retrievers, ["bm25"])
boost = load(4, 30, repo=get_graph_repo(), source="neo4j")
assert boost is not None, "Neo4j GraphBoost unavailable"
retrievers.hybrid.graph_boost = boost
evaluate(retrievers, ["rrf"])
```
