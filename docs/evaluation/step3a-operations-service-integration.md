# 평가 체계 통합 3-A 운영 서비스 기반 검증 현황 (2026-12-14)

## 실행 경계

- 작업 브랜치 `feature/evaluation-integration-v2-20261214`.
- 사용자가 알려준 운영 사이트 정상 상태는 운영 전제 정보로 취급했다. 이 체크아웃에서는 `.env`의 `API_DOMAIN`이 비어 있어 사이트의 `/health/graph`, `/health/index`를 직접 호출하지 않았다. 따라서 운영 웹사이트 실행 여부를 이번 작업에서 재확인했다고 주장하지 않는다.
- 운영 DB 설정 변경, DB 조회, 쓰기, 인덱스 생성/재임베딩, Golden Set/기준선 수정은 하지 않았다. 외부 LLM/임베딩 API 호출도 하지 않았다.

## 운영 배포와 로컬 평가 환경 차이

| 항목 | 운영 배포 설정 | 로컬 평가 세션 | 판정 |
|---|---|---|---|
| Neo4j | `deploy/aws/docker-compose.yml`의 API가 배포 `.env`를 읽으며 `get_graph_repo()`와 같은 `Neo4jGraphRepository`를 사용 | `.env`에서 URI/계정/DB가 설정됐고 URI scheme과 DNS 해석은 정상. TCP 소켓 연결은 샌드박스에서 `PermissionError`; 드라이버 ping도 라우팅 정보를 가져오지 못해 실패 | 이전 실패는 DB 설정 변경 필요가 아니라 로컬 실행 환경의 외부 TCP 제한과 운영 서버 네트워크 경계 차이로 확인. 운영 연결이 정상이라는 사용자 정보를 이 결과가 반박하지 않음 |
| 데이터 및 Dense 검색 | 컨테이너는 읽기 전용 `/app/data`와 `/app/data/index`를 마운트. 임베딩 서버는 내부 서비스로 선택 실행할 수 있고, 서비스 부재 시 BM25 fallback | `data/index`가 없고 `RAG_INDEX_DIR`, `VECTOR_STORE`, `EMBED_BASE_URL`, `EMBED_MODEL`이 로컬 `.env`에 없음 | 운영 Dense 인덱스/임베딩 경로는 로컬 평가 환경에서 실행할 수 없음. 로컬에서 인덱스 생성이나 재임베딩을 시도하지 않음 |
| LLM | 운영 역할은 `config/models.yaml`의 vLLM/OpenAI 호환 fallback과 rule template | 자격 증명 일부는 로컬에 있으나 이번 작업은 외부 LLM 호출을 하지 않음 | 운영 설정의 모델 역할과 현재 평가 프로세스가 실제로 사용한 모델을 구분. 모델 latency/token/cost/정확도 비교는 미측정 |
| Langfuse | 운영 설정은 변경하지 않음 | 평가 명령은 `LANGFUSE_ENABLED=0`으로 실행 | trace 전송 없음 |

## 구현한 수집 연결

- `agent/agents/notice_qa.py`가 실제 검색 호출 시간을 `elapsed_ms`로 SSE `retrieval` 이벤트에 기록한다. 검색 예외도 `mode=error`, elapsed, 예외 종류와 빈 hit 목록으로 이벤트를 남긴다.
- 기존 QA retrieval 이벤트의 반환 순서를 최종 rank로 보존하고, chunk ID, notice ID, BM25/Dense 원시 순위, Dense score, fused score와 근거 텍스트 일부를 adapter가 수집한다. `hybrid`는 BM25+Dense RRF를 뜻하며 Vector 단독 모드로 재분류하지 않는다.
- Graph Query 이벤트는 `mode=graph`와 정렬된 notice ID를 별도 보존한다. eligibility graph path 이벤트는 노드·관계·도달 여부를 보존한다. Graph Query 결과를 QA chunk 순위와 섞지 않으며, 복수 검색 이벤트가 있을 때는 단일 `search_result_ids` 목록을 임의 생성하지 않고 이벤트별 순위를 보존한다.
- `tools/service_metric_adapter.py`는 QA Citation과 eligibility `unparsed_text[].chunk_id` Citation을 각각 `qa_citation_ids`와 `eligibility_citation_ids`에 두고, 기존 `actual_citation_ids`에는 중복 제거한 결합을 둔다. 조건별 reason/evidence/path, QA citation 이벤트, requirement/definition/path/banner/agent/done 이벤트, 최종 token 텍스트를 같은 Run/Case 레코드에 연결한다.
- QA SSE retrieval 이벤트가 하나뿐이면 해당 chunk ID와 rank를 Metric Contract v2 `search_result_ids`에 자동 설정한다. 검색 실패는 `retrieval_status=FAILED`로 남지만, 판정 실행 자체가 완료됐다면 `execution_status=COMPLETED`로 구분한다.

## 기능 검증 범위

| 기능 | 상태 | 근거 |
|---|---|---|
| 검색 ID/rank/mode/duration 자동 수집 | 합성 이벤트로 검증 | 실제 SSE 이벤트 형식의 합성 trace에서 Hybrid mode, top rank, BM25/Dense 순위, duration을 adapter와 contract schema로 확인. 실운영 검색 실행은 하지 않음 |
| QA vs eligibility Citation | 합성 이벤트와 서비스 응답으로 검증 | QA citation event와 서비스 unparsed excerpt를 별도 필드로 확인 |
| Multi-Agent 상태 전달 | 기존 실제 Orchestrator 회귀와 합성 trace로 부분 검증 | Orchestrator는 route/agent/done 이벤트, 단계, 실행 목록, 실패 사유를 전달. live LLM/provider 호출은 하지 않음 |
| GraphRAG path/evidence | 합성 이벤트로 포맷 연결만 검증 | 실제 경로는 운영 DB에 접근 가능한 서비스에서 확인해야 함. 로컬 Neo4j TCP 접근 불가 |
| Multi-hop 추론 | 미검증 | DB의 시작/중간/종료 노드, 관계별 원문 근거를 조회하지 않음 |
| 최종 답변과 판정의 의미 일치 | 미검증 | 답변·판정·근거를 동일 사례로 기록할 수 있게 했지만, 승인 reference 또는 live E2E 없이 의미 일치를 판정하지 않음 |
| 운영 API 연결 | 미검증 | 현재 체크아웃에 운영 API 도메인이 없음. 사용자 제공 운영 정상 정보와 코드 구성은 별도로 기록 |

## 테스트 실행

이하 전체 테스트 결과는 현재 최종 변경을 반영해 `LANGFUSE_ENABLED=0`으로 실행했다.

```powershell
$env:LANGFUSE_ENABLED='0'
.venv\Scripts\python.exe -m pytest tests/test_e2e_metric_contract.py tests/test_integrated_eval_metrics.py tests/test_v4_notice_integration.py tests/test_pipeline_daily_e2e.py tests/test_condition_logic_evaluation_adapter.py tests/test_condition_checks.py tests/test_service_metric_adapter.py -q
.venv\Scripts\python.exe -m pytest tests/test_service_metric_adapter.py tests/test_notice_qa_final_grade.py tests/test_orchestration.py tests/test_agent.py tools/test_silver_v2_and_synthetic.py -q
.venv\Scripts\python.exe -m pytest -q
```

- Metric Contract/기존 선택 회귀: `127 passed, 32 warnings, 24 subtests passed`.
- 수집/agent/줄바꿈 보강 테스트: `101 passed, 24 warnings, 5 subtests passed`.
- 전체 소스 테스트: `2,077 passed, 36 skipped, 660 warnings, 488 subtests passed` (224.68s).
- 이전 전체 실행에서 확인된 SFT 줄바꿈 실패는 기준 입력과 생성 출력의 줄바꿈 정규화 비교로 해결했다. 테스트 수집 충돌은 `pytest.ini`에서 보관 산출물 `outputs/`, `.venv/`, `tmp/`, `node_modules/`를 제외해 해결했다.
- 남은 warnings는 주로 FastAPI `on_event` deprecation이다.
- Golden/검수 대상 8개 파일은 SHA-256으로 작업 전후 대조했고 변동이 없다.

## 공식 평가 절차

Golden 검수가 완료되면 승인된 reference records digest와 데이터셋 manifest를 고정하고, 동일 데이터셋 ID/hash 및 해당 승인 자료를 참조하는 Metric Contract v2 payload를 준비한다. 서비스 실행 SSE 이벤트를 `trace_events`로 전달하고 독립 reference labels를 별도로 넣어 평가한다. 그 다음 `tools/evaluate_metric_contract.py`를 `--official-manifest`와 함께 실행한다. 가드 검증 없이 승인 문자열만 바꾼 payload는 공식 평가로 실행하지 않는다. 운영 DB에 직접 접근할 필요가 있으면 승인된 운영 서비스의 읽기 전용 진단 API 또는 허용된 실행 환경에서 재현하고, 운영 배포 설정은 바꾸지 않는다.
