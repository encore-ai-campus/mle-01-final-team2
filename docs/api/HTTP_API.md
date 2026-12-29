<!-- 자동으로 만든 파일이다. 고치지 말고 `python tools/export_contracts.py`를 돌린다 -->

# HTTP API 목록

경로 65개. 인자와 본문의 자세한 형식은 [openapi.json](openapi.json)에 있다. 채팅 응답은 [CHAT_EVENTS.md](CHAT_EVENTS.md)를 본다.

성공 응답 형식을 적은 것은 65개다. 모델 이름은 openapi.json의 `components.schemas`에 있고, JSON이 아니면 내용 종류를 적었다. 라우터에 `response_model`이 있는 경로만 서버가 나가는 값을 모델로 거르고, 나머지는 문서용이다. 실제 응답과 맞는지는 `tests/test_api_response_docs.py`가 본다.

## health

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /health` | 서버 생존 확인. 외부 저장소에는 접속하지 않고 설정이 있는지만 알린다(값은 내보내지 않는다). | - | HealthResponse |
| `GET /health/live` | 이벤트 루프가 도는지만 본다(자동 재시작의 기준). 스레드 풀을 쓰지 않아 외부 저장소가 느려도 영향을 받지 않는다. | - | LiveResponse |
| `GET /health/ready` | 판정 엔진·데이터로 실제 판정이 되는지 본다(배포·데이터 교체의 기준). 외부 저장소·모델은 보지 않는다(api/core/readiness.py). | - | ReadyResponse |
| `GET /health/llm` | 모델 provider 연결 확인(실제로 /v1/models를 부른다). 주소·키는 내보내지 않고 이름과 상태만 알린다. | - | LlmHealthResponse |
| `GET /health/graph` | Neo4j 연결 확인(RETURN 1). 주소는 내보내지 않는다. | - | GraphHealthResponse |
| `GET /health/index` | RAG 검색 색인 상태(벡터 색인 유무·청크 수·임베딩 모델). 실제 엔진이 없으면 dense=false. | - | IndexHealthResponse |

## eligibility

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `POST /api/eligibility` | Eligibility | EligibilityRequest | EligibilityResponse |
| `POST /api/eligibility/clarify` | E-04 되묻기 답을 프로필에 더해 그 공고를 다시 판정한다. 새 evaluation_id(부모·바뀐 필드 포함). 최대 2회. | ClarifyRequest | ClarifyResponse |
| `POST /api/eligibility/next-question` | E-01 결과에서 하나만 더 답하면 '기본 조건 확인 필요'가 가장 많이 줄어드는 질문. 본문은 E-01과 같다(question·top·full_list는 쓰지 않는다). 답을 실제로 넣어 다시 판정해 센다. 결과를 늦추지 않도록 화면이 E-01 뒤에 따로 부른다. 아무것도 저장하지 않는다. | EligibilityRequest | KeyQuestionResponse |
| `GET /api/eligibility/{notice_id}` | E-02 GET: evaluation_id의 조건으로 한 공고의 조건별 검증표. 만료면 410(그때는 POST로). | - | EligibilityChecksResponse |
| `POST /api/eligibility/{notice_id}` | E-02 한 공고의 조건별 검증표(명세 §3.6). 조건마다 내 값·값 출처(입력·도출·미입력)·결과·근거. 마감 여부와 관계없이 판정한다. | NoticeCheckRequest | EligibilityChecksResponse |
| `GET /api/eligibility/{notice_id}/path` | E-03 추론 과정(명세 §3.7): INPUT → CONCEPT → DEFINITION_LAW → EVALUATE → COMBINE. 같은 입력이면 같은 결과. 시각화용 노드·간선은 `GET /api/graph/path?notice_id=&region=`(Neo4j)가 준다(graph_url). | - | ReasoningPathResponse |

## chat

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `POST /api/chat` | Chat | ChatRequest | text/event-stream |

## graph

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/graph/path` | 공고 → 요건 → 조건 → 개념(사용자 지역 → 조건 지역 경로 강조) → 정의 → 조문 → 법령. | - | GraphPathResponse |
| `GET /api/concepts` | 입력 폼용 지역 목록. 그래프가 없거나 닿지 않으면 내장 지역 사전을 쓴다. | - | ConceptListResponse |

## auth

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/me` | Me | - | MeResponse |
| `GET /api/auth/config` | 웹 로그인 화면이 Supabase Auth를 부를 때 쓰는 공개 설정. 로그인 전에 부르므로 인증이 없다. | - | AuthConfigResponse |

## account

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `DELETE /api/me/account` | Delete Account | DeleteRequest | AccountDeletedResponse |

## consents

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/me/consents` | Get Consents | - | ConsentResponse |
| `PUT /api/me/consents` | Put Consents | ConsentIn | ConsentResponse |

## company

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/company-info` | Status | - | CompanyStatus |
| `POST /api/company-info/search` | 회사명으로 후보를 찾는다(최대 10곳). 없으면 items=[]. | CompanySearchIn | CompanySearchOut |

## notices

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/notices` | N-01 공고 목록·검색. 판정은 하지 않는다(판정은 E-01). 페이지는 page/size. q는 낱말 AND(띄어쓰기 무시)로 제목·기관·분야에서 찾는다. sort=relevance는 q가 있을 때 관련도 순. | - | NoticeListResponse |
| `GET /api/notices/peers` | 같은 업종·지역 기업이 볼 만한 모집 중 공고의 분야별 개수와 마감 임박 공고. 신청·선정 실적이 아니다. | - | PeerNoticesResponse |
| `GET /api/notices/{notice_id}` | N-02 공고 상세·원문 구역·첨부 상태. 없으면 404 NOT_FOUND. | - | NoticeDetail |
| `GET /api/notices/{notice_id}/related` | N-04 비슷한 공고: 같은 묶음(related_group_id, 차수·추가 모집 등)의 다른 공고. 모집 중·마감 가까운 순. 없으면 404. | - | NoticeRelatedResponse |
| `GET /api/notices/{notice_id}/spans` | N-03 판정에 쓴 원문 위치. evaluation_id의 조건 근거 문구가 원문 구역에 글자 그대로 있을 때만 위치를 준다. 구조화 필드 값(예: supt_regin=경기)처럼 원문에 없는 근거는 found=false로 돌려준다. | - | NoticeSpansResponse |

## applications

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/notices/{notice_id}/forms` | Notice Forms | - | NoticeFormsResponse |
| `POST /api/applications/draft` | Draft | DraftRequest | DraftResponse |
| `POST /api/applications/draft/polish` | Polish | PolishRequest | PolishResponse |
| `POST /api/applications/draft/example` | Example | ExampleRequest | ExampleResponse |
| `POST /api/applications/forms/parse` | Parse Form | - | ParseFormResponse |
| `POST /api/applications/draft/fill-preview` | 칸마다 원본 양식에 들어가는지(fillable)와 못 들어가는 이유(skipped). 값은 받지 않는다. | - | FillPreviewResponse |
| `POST /api/applications/draft/export` | Export Draft | - | application/octet-stream |

## meta

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/meta` | 명세 §2.1 meta와 §3.1 구간 코드표. 로그인 없이 연다. 구간 경계는 API-9 확정 전 임시 기본값. | - | MetaResponse |

## admin

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/admin/status` | M-01 운영 현황·수집 상태: 출처별 마지막 수집 시각·건수, 검수·재처리 대기열, 기간 상태. 없는 파일 항목은 null. | - | AdminStatusResponse |
| `POST /api/admin/reprocess` | M-03 실패 건 재처리. `{stage, run_id 또는 notice_ids}` → 202 `{job_id}`. 실패 건만 대상으로 잡는다. | ReprocessRequest | ReprocessJobResponse |
| `GET /api/admin/reprocess/{job_id}` | M-03 재처리 작업 상태(QUEUED → RUNNING → DONE·FAILED)와 결과 개수. | - | ReprocessJobResponse |
| `GET /api/admin/audit-logs` | M-06 감사 로그. 관리자만 본다. 최근 순. 사용자 ID·행동·대상 ID만 있고 이메일이나 내용은 없다. | - | AuditLogResponse |
| `GET /api/admin/monitoring` | 요청 수·오류율·라우트별 지연(p50·p95)·판정 수·데이터 신선도·LLM 차단기·Grafana 링크. 값은 프로세스 시작 뒤 누적. | - | MonitoringResponse |
| `GET /api/admin/reviews` | List Reviews | - | ReviewListResponse |
| `GET /api/admin/reviews/{notice_id}` | Get Review | - | ReviewDetailResponse |
| `PUT /api/admin/reviews/{notice_id}` | Save Review | ReviewIn | ReviewSavedResponse |
| `POST /api/admin/reviews/ingest` | Ingest Reviews | - | ReviewIngestResponse |
| `POST /api/admin/reviews/reload` | 반영 파일(service/reviewed_*.jsonl)을 판정 엔진이 다시 읽는다. ingest 없이 파일을 바꿨을 때 쓴다. | - | EngineReloadResponse |
| `GET /api/admin/changes` | List Changes | - | NoticeChangeListResponse |
| `GET /api/admin/changes/{notice_id}` | Compare Change | - | NoticeChangeDetail |

## reports

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `POST /api/notices/{notice_id}/reports` | Create Report | ReportIn | ReportCreatedResponse |
| `GET /api/admin/reports` | List Reports | - | ReportListResponse |
| `PATCH /api/admin/reports/{report_id}` | Update Report | StatusIn | ReportUpdatedResponse |

## alerts

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/me/saved-notices` | List Saved | - | SavedNoticeListResponse |
| `PUT /api/me/saved-notices/{notice_id}` | Save Notice | - | SavedToggleResponse |
| `PATCH /api/me/saved-notices/{notice_id}` | 관심 공고의 신청 단계·메모를 바꾼다. 보낸 항목만 바꾸고, 관심 공고에 없는 공고면 404. | SavedPatchIn | SavedPatchResponse |
| `DELETE /api/me/saved-notices/{notice_id}` | Unsave Notice | - | SavedToggleResponse |
| `GET /api/me/alerts` | Get Alerts | - | AlertSettingsResponse |
| `PUT /api/me/alerts` | Put Alerts | AlertSettingsIn | AlertSettingsResponse |
| `GET /api/me/alert-deliveries` | 내게 보낸 알림 메일에 든 공고·서류, 새것부터. 같은 메일에 든 것은 sent_at이 같다. 보낸 것(SENT)과 보내지 못한 것(FAILED)만 준다. SKIPPED(보내지 않고 끝낸 것)는 메일이 가지 않아 뺀다. | - | AlertDeliveryListResponse |
| `GET /api/me/condition` | 계정에 저장한 내 기업 조건. 없으면 form=null. | - | MyConditionResponse |
| `PUT /api/me/condition` | 내 기업 조건을 계정에 저장(있으면 덮어쓴다). 알림 설정의 '새 공고 지역' 조건으로도 고를 수 있다. | api__routers__alerts__ConditionIn | MyConditionResponse |
| `DELETE /api/me/condition` | 계정에 저장한 내 기업 조건을 지운다. 알림 설정이 이 조건을 가리키면 FK(on delete set null)로 지역 거르기만 풀린다. | - | MyConditionResponse |
| `POST /api/alerts/unsubscribe` | Unsubscribe | - | UnsubscribedResponse |

## chat-threads

| 경로 | 하는 일 | 본문 | 응답 |
|---|---|---|---|
| `GET /api/me/chat-threads` | List Threads | - | ChatThreadListResponse |
| `DELETE /api/me/chat-threads` | Delete All | - | ThreadsClearedResponse |
| `PUT /api/me/chat-threads/{thread_id}` | Save Thread | ThreadIn | ChatThread |
| `DELETE /api/me/chat-threads/{thread_id}` | Delete Thread | - | ThreadDeletedResponse |
