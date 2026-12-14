# 평가 체계 통합 3단계 현황 (2026-12-14)

## 실행 범위와 보호

- 브랜치: `feature/evaluation-integration-v2-20261214`.
- 미검수 Golden Set, 기준선 및 운영 데이터는 평가 입력으로 사용하지 않았다. 공식 성능 수치는 산출하지 않았다.
- 기존 `tools/evaluate_metric_contract.py`의 official mode 입력 검증은 그대로 유지했다. 승인된 데이터셋 ID/해시와 실제 reference records digest가 승인 산출물과 일치해야 하며, 공식 mode에는 v2 contract와 manifest가 필수다. `tests/test_e2e_metric_contract.py`가 상태 문자열만 바꾼 입력, digest 불일치 및 미검수 입력 차단을 합성 데이터로 검증한다.
- Golden/검수 파일 8개의 시작 전 SHA-256과 종료 후 값을 비교했으며 변경이 없었다.

## 구현 및 검증 현황

| 항목 | 상태 | 확인 결과 |
|---|---|---|
| 실제 서비스 → Metric Contract v2 | 부분 구현 | `tools/service_metric_adapter.py`가 `EngineEligibilityService.judge_notice()`의 실제 Pydantic 응답을 판정, 사유, 조건 상태, unparsed citation ID로 변환한다. 참조값은 별도 인자로만 입력하며 예측에서 복사하지 않는다. 실패/미라벨 사례도 계약에 남긴다. 합성 공고로 서비스 실행부터 v2 JSON Schema 검증까지 테스트했다. |
| 검색 순위 자동 수집 | 미구현 | `judge_notice()`는 단일 지정 공고를 판정한다. adapter는 호출자가 제공한 `retrieved_ids`를 순위로 보존하지만, API 검색 응답의 후보 순위나 실제 BM25/Dense chunk 순위를 자동 계측하지 않는다. 현재 검색 Hit@K는 별도 qrels 및 실제 retriever 출력을 연결해야 유효하다. |
| Citation 통합 | 부분 구현 | 서비스 `unparsed_text[].chunk_id`는 실제 Citation ID로 보존된다. 조건 evidence 문자열을 Citation으로 추정하지 않는다. QA agent의 citation 이벤트와 검색 chunk를 동일 Run/Case 레코드에 자동 결합하는 연결은 아직 없다. |
| Hybrid 검색 | 코드 경로 확인, 실제 데이터 실행 미검증 | `HybridRetriever`는 BM25와 Dense 결과를 RRF로 합치고 Dense/임베딩 오류 때 BM25로 fallback한다. 로컬 인덱스 및 임베딩 API 접근이 확인되지 않아 이번 세션에서 결과·순위·지연시간을 비교하지 않았다. |
| Neo4j 단독 검색과 GraphRAG 비교 | 미검증 | `api/repositories/graph.py`의 Neo4j 읽기는 지역 `WITHIN`/`MEMBER_OF` 경로, 공고-요건-조건-개념 및 정의/법령 evidence를 위한 구조 조회다. Neo4j 전용 일반 후보 검색 API는 확인되지 않았다. 설정은 있으나 read-only `ping()`이 실패해 실제 그래프 쿼리는 실행하지 못했다. 따라서 VectorDB/Neo4j/Hybrid 3자 검색 성능 비교를 수행했다고 보지 않는다. |
| Multi-hop 추론 | 부분 구현, 실제 경로 미검증 | 코드에는 최대 3-hop 지역 계층 경로와 `IS_A` 정의 연결이 있다. 이는 공고 조건 AND/OR 평가와 별개다. Neo4j 연결 실패로 시작/중간/종료 노드와 원문 근거를 확인하지 못했다. 사용자 프로필-조건 전반의 일반 추론이라고 확대 해석하지 않는다. |
| Multi-Agent 연계 | 코드/회귀 테스트 확인, 실서비스 실행 미검증 | Orchestrator는 eligibility, graph_query, notice_qa, definition을 최대 3단계로 실행하고 agent 시작/종료, 상태, 실패와 carry notice를 전달한다. 누락 runner는 fallback alias를 사용한다. 외부 LLM 자격 증명 부재로 실제 모델 호출 및 다중 agent E2E는 수행하지 않았다. 기존 orchestration/agent 테스트는 전체 회귀에 포함했다. |
| 자격 판정 및 예외 | 합성 E2E 부분 확인 | 기존 1-4C-3 evaluator 및 `EngineEligibilityService.judge_notice()` 연결을 확인했다. synthetic certification 사례에서 조건 상태와 최종 NEEDS_CHECK가 adapter에 독립 전달되며, 이 결과는 성능 점수로 해석하지 않았다. |
| 공식 평가 가드 | 기존 구현/테스트 확인 | 평가기 코드는 수정하지 않았다. 가드 테스트는 v2 입력, 승인 provenance, 데이터셋 ID/hash 및 정답 레코드 digest 결속을 테스트한다. 이번 단계에서는 Golden Set으로 공식 실행하지 않았다. |

## 모델 및 파이프라인

- 운영 설정 `config/models.yaml`: 판정은 규칙 evaluator가 담당한다. `answer`는 vLLM 우선, OpenAI 호환 fallback 후 rule template이며 `extract`/`route`도 vLLM 및 OpenAI provider 설정이 있다. API key 또는 endpoint가 없는 provider는 이번 실행에서 호출하지 않았다.
- 평가 설정 `config/models.eval.yaml`: `gpt-6-luna` 및 `text-embedding-3-small` 기본 설정이 있으나 평가용 자격 증명이 확인되지 않아 호출, 토큰, 지연시간, 비용을 측정하지 않았다. 모델 교체나 정확도 비교도 하지 않았다.
- `HybridRetriever.status()`가 dense index/model readiness를 제공한다. Dense 인덱스와 임베딩 호출을 이번에 사용할 수 없어 embedding 처리시간, cache hit, batch 비용 및 재처리 여부는 정량 측정하지 않았다.
- Neo4j 접속 오류 원인과 외부 endpoint 건강 상태는 추가 운영 확인이 필요하다. probe는 ping 및 read-only에 한정했다.

## 테스트 결과

- 신규 어댑터 테스트: `2 passed`.
- 기존 선택 회귀(평가 contract, 통합 metric, v4 공고, daily E2E, condition adapter/checks 포함): `126 passed`, `32 warnings`, `24 subtests passed` (Langfuse 비활성화).
- 전체 소스 테스트: `2,075 passed, 36 skipped, 1 failed, 660 warnings, 488 subtests passed`. 단일 실패는 `tools/test_silver_v2_and_synthetic.py::WriteSftTests::test_default_file_unchanged_and_extra_appended`: CRLF 입력 bytes와 생성된 LF 출력 bytes를 비교해 실패했다. 이 작업과 관계 없는 기존 테스트/줄바꿈 불일치이며 테스트, SFT 입력 및 코드를 수정하지 않았다.
- 전체 기본 수집은 `outputs/gold_review_merge_20261209/test_merge_review_results.py`와 `tools/gold_review/test_merge_review_results.py`의 동일 모듈명 충돌로 중단된다. `outputs/`, `.venv/`, `tmp/`를 제외해 저장소 소스 테스트를 실행했다.
- 경고는 주로 FastAPI `on_event` deprecation 경고다. 이번 작업 범위에서 변경하지 않았다.

## 재현 명령

```powershell
$env:LANGFUSE_ENABLED='0'
.venv\Scripts\python.exe -m pytest tests/test_service_metric_adapter.py -q
.venv\Scripts\python.exe -m pytest tests/test_e2e_metric_contract.py tests/test_integrated_eval_metrics.py tests/test_v4_notice_integration.py tests/test_pipeline_daily_e2e.py tests/test_condition_logic_evaluation_adapter.py tests/test_condition_checks.py tests/test_service_metric_adapter.py -q
.venv\Scripts\python.exe -m pytest --ignore=outputs --ignore=.venv --ignore=tmp -q
```

Golden 검수가 완료되면 승인된 데이터셋 manifest와 승인 reference digest를 생성/확인한 뒤, v2 payload를 `--official-manifest`와 함께 `tools/evaluate_metric_contract.py`에 전달한다. 현재 검수 중 파일이나 승인 문자열만 바꾼 payload는 공식 입력으로 사용하지 않는다.

## 다음 작업

1. Neo4j read-only 연결을 복구하고, 익명화된 고정 질의로 실제 graph path 및 원문 근거를 캡처한다.
2. 동일 질의·동일 스냅샷에 대해 vector-only, graph-only가 가능한지 API 의미를 먼저 확정하고 hybrid 검색과 함께 순위/지연/fallback을 기록한다. Graph-only 후보 검색 API가 추가로 필요하면 구현 전에 설계한다.
3. Orchestrator event stream, 실제 QA citations와 eligibility 결과를 Run/Case ID로 결합하는 수집 어댑터를 추가한다.
4. 기존 오프라인 agent/graph fixture를 확장해 각 agent 실패, 관계 누락, Citation 누락을 실제 E2E에 연결한다.
5. 전체 테스트의 SFT CRLF 비교와 pytest 모듈명 충돌은 별도 정리 작업으로 처리한다.
