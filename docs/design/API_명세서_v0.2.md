# 백엔드 API 명세서

- 팀: 2팀 근거it · 서비스: 지원각
- 문서 버전: v0.2 (2026-12-23)
- 앞 버전: v0.1 (2026-11-25, 구현 전 초안). 구성과 번호는 유지하고 내용을 지금 서버에 맞춤
- 기준: 저장소 main `3414b2a`의 서버 코드, `docs/api/openapi.json`, `docs/api/CHAT_EVENTS.md`

## 1. 개요

| 항목 | 값 |
|---|---|
| 서버 | FastAPI(Python), AWS CPU 서버(Docker). 모델 서버(vLLM)는 RunPod |
| 기본 주소 | `https://api.jiwongak.site`, 경로는 `/api`로 시작한다. 상태 확인만 `/health`다 |
| 인증 | Supabase Auth가 발급한 JWT를 `Authorization: Bearer <token>`으로 보낸다. 서버가 JWT를 검증하고 역할(`user` / `admin`)을 서버 쪽 허용 목록으로 확인한다 |
| 형식 | JSON(UTF-8). 챗봇만 SSE(`text/event-stream`)이고, 신청서 내려받기(D-07)는 HWPX 파일이다 |
| 시각 | ISO 8601. 날짜만 있는 값은 `YYYY-MM-DD` |
| 판정 | 조건은 `SATISFIED` / `UNSATISFIED` / `UNKNOWN`, 공고는 `ELIGIBLE` / `NOT_ELIGIBLE` / `NEEDS_CHECK`. **판정은 규칙 평가기(코드)가 하고 모델은 판정을 바꾸지 않는다** |
| 원칙 | 판정에 출처·수집 시각·원문 링크(MR-N2), 참고용 면책(MR-N1), 규칙·데이터·스키마 버전(NFR-N05)을 붙인다 |

### 1.1 엔드포인트 목록

지금 서버에 있는 API 55개다. 공개 9개, 로그인 필요 35개, 관리자 전용 11개다. v0.1에 있었지만 만들지 않은 API는 11.2에 있다.

| 번호 | 메서드 | 경로 | 하는 일 | 화면 | 권한 |
|---|---|---|---|---|---|
| A-01 | GET | `/api/me` | 로그인한 사용자의 ID, 역할, 이메일을 돌려준다 | SCR-00 | 로그인 |
| A-03 | DELETE | `/api/me/account` | 회원 탈퇴 | SCR-05 | 로그인 |
| A-04 | GET | `/api/auth/config` | 웹 로그인 화면이 Supabase Auth를 부를 때 쓰는 공개 설정 | SCR-00 | 공개 |
| N-01 | GET | `/api/notices` | 공고 목록·검색 | SCR-01 | 로그인 |
| N-02 | GET | `/api/notices/{notice_id}` | 공고 상세·원문 구역·첨부 상태 | SCR-02 | 로그인 |
| N-03 | GET | `/api/notices/{notice_id}/spans` | 판정에 쓴 원문 위치 | SCR-02 | 로그인 |
| N-04 | GET | `/api/notices/{notice_id}/forms` | 공고가 요구하는 서류와 초안을 쓸 수 있는 양식 목록을 돌려준다 | SCR-02, 03 | 로그인 |
| N-04b | GET | `/api/notices/{notice_id}/related` | 비슷한 공고: 같은 묶음(related_group_id, 차수·추가 모집 등)의 다른 공고 | SCR-02 | 로그인 |
| C-01 | GET | `/api/concepts` | 입력 폼용 지역 목록 | SCR-01 | 로그인 |
| G-01 | GET | `/api/graph/path` | 공고 → 요건 → 조건 → 개념(사용자 지역 → 조건 지역 경로 강조) → 정의 → 조문 → 법령 | SCR-02-2 | 로그인 |
| E-01 | POST | `/api/eligibility` | 기업 조건으로 공고를 판정해 순위대로 돌려준다 | SCR-01 | 로그인 |
| E-02 | GET | `/api/eligibility/{notice_id}` | evaluation_id의 조건으로 한 공고의 조건별 검증표 | SCR-02-1 | 로그인 |
| E-02 | POST | `/api/eligibility/{notice_id}` | 한 공고의 조건별 검증표 | SCR-02-1 | 로그인 |
| E-03 | GET | `/api/eligibility/{notice_id}/path` | 추론 과정: INPUT → CONCEPT → DEFINITION_LAW → EVALUATE → COMBINE | SCR-02-2 | 로그인 |
| E-04 | POST | `/api/eligibility/clarify` | 되묻기 답을 프로필에 더해 그 공고를 다시 판정한다 | SCR-02-1 | 로그인 |
| P-01 | GET | `/api/me/condition` | 계정에 저장한 내 기업 조건 | SCR-01, 05 | 로그인 |
| P-01 | PUT | `/api/me/condition` | 내 기업 조건을 계정에 저장(있으면 덮어쓴다) | SCR-01, 05 | 로그인 |
| P-01 | DELETE | `/api/me/condition` | 계정에 저장한 내 기업 조건을 지운다 | SCR-01, 05 | 로그인 |
| H-01 | POST | `/api/chat` | 질문에 답한다 | SCR-04 | 로그인 |
| H-02 | GET | `/api/me/chat-threads` | 계정에 저장한 상담 이력 목록을 돌려준다 | SCR-04, 05 | 로그인 |
| H-02 | PUT | `/api/me/chat-threads/{thread_id}` | 상담 이력 하나를 저장한다 | SCR-04, 05 | 로그인 |
| H-02 | DELETE | `/api/me/chat-threads/{thread_id}` | 내 상담 이력 하나를 지운다 | SCR-04, 05 | 로그인 |
| H-02 | DELETE | `/api/me/chat-threads` | 내 상담 이력을 모두 지운다 | SCR-04, 05 | 로그인 |
| D-03 | POST | `/api/applications/draft/polish` | 서술 칸 하나를 모델이 다듬는다 | SCR-03 | 로그인 |
| D-03b | POST | `/api/applications/draft/example` | 칸 하나에 공고에 맞춘 작성 예시를 쓴다 | SCR-03 | 로그인 |
| D-04 | POST | `/api/applications/forms/parse` | 사용자가 올린 양식 파일에서 항목을 뽑는다 | SCR-03 | 로그인 |
| D-05 | POST | `/api/applications/draft` | 양식 하나의 초안을 만든다 | SCR-03 | 로그인 |
| D-06 | POST | `/api/applications/draft/fill-preview` | 칸마다 원본 양식에 들어가는지(fillable)와 못 들어가는 이유(skipped) | SCR-03 | 로그인 |
| D-07 | POST | `/api/applications/draft/export` | 화면에서 확인한 값을 공고 원문 양식에 채워 HWPX 파일로 내려준다 | SCR-03 | 로그인 |
| AL-01 | GET | `/api/me/saved-notices` | 관심 공고 목록을 돌려준다 | SCR-01 | 로그인 |
| AL-01 | PUT | `/api/me/saved-notices/{notice_id}` | 공고를 관심 공고에 넣는다 | SCR-01 | 로그인 |
| AL-01 | PATCH | `/api/me/saved-notices/{notice_id}` | 관심 공고의 신청 단계·메모를 바꾼다 | SCR-01 | 로그인 |
| AL-01 | DELETE | `/api/me/saved-notices/{notice_id}` | 공고를 관심 공고에서 뺀다 | SCR-01 | 로그인 |
| AL-01 | GET | `/api/me/alerts` | 메일 알림 설정을 돌려준다 | SCR-01 | 로그인 |
| AL-01 | PUT | `/api/me/alerts` | 메일 알림 설정을 저장한다 | SCR-01 | 로그인 |
| AL-02 | POST | `/api/alerts/unsubscribe` | 메일의 수신 거부 링크를 처리한다 | - | 공개 |
| R-01 | POST | `/api/notices/{notice_id}/reports` | 공고의 조건 해석, 원문, 판정 오류를 제보한다 | EX-03 | 로그인 |
| R-01 | GET | `/api/admin/reports` | 받은 제보 목록 | EX-03 | 관리자 |
| R-01 | PATCH | `/api/admin/reports/{report_id}` | 제보의 처리 상태와 메모를 바꾼다 | EX-03 | 관리자 |
| M-01 | GET | `/api/admin/status` | 운영 현황·수집 상태: 출처별 마지막 수집 시각·건수, 검수·재처리 대기열, 기간 상태 | SCR-06 | 관리자 |
| M-03 | POST | `/api/admin/reprocess` | 실패 건 재처리 | SCR-06 | 관리자 |
| M-03 | GET | `/api/admin/reprocess/{job_id}` | 재처리 작업 상태(QUEUED → RUNNING → DONE·FAILED)와 결과 개수 | SCR-06 | 관리자 |
| M-04 | GET | `/api/admin/reviews` | 요건 검수 큐 목록 | SCR-06-2 | 관리자 |
| M-04 | GET | `/api/admin/reviews/{notice_id}` | 검수할 공고 하나의 원문, 조건 후보, 저장한 검수 내용을 돌려준다 | SCR-06-2 | 관리자 |
| M-04 | PUT | `/api/admin/reviews/{notice_id}` | 검수 내용을 저장한다 | SCR-06-2 | 관리자 |
| M-04 | POST | `/api/admin/reviews/ingest` | 검수 완료(VERIFIED)한 공고를 판정 입력으로 내보내고 판정 엔진에 반영한다 | SCR-06-2 | 관리자 |
| M-04 | POST | `/api/admin/reviews/reload` | 반영 파일(service/reviewed_*.jsonl)을 판정 엔진이 다시 읽는다 | SCR-06-2 | 관리자 |
| O-03 | GET | `/api/admin/monitoring` | 요청 수·오류율·라우트별 지연(p50·p95)·판정 수·데이터 신선도·LLM 차단기·Grafana 링크 | SCR-06 | 관리자 |
| S-01 | GET | `/api/meta` | 수집 시각, 버전, 면책 문구, 구간 코드표를 준다 | 모든 화면 | 공개 |
| S-02 | GET | `/health` | 서버 생존 확인 | - | 공개 |
| S-02 | GET | `/health/live` | 이벤트 루프가 도는지만 본다(자동 재시작의 기준) | - | 공개 |
| S-02 | GET | `/health/ready` | 판정 엔진·데이터로 실제 판정이 되는지 본다(배포·데이터 교체의 기준) | - | 공개 |
| S-02 | GET | `/health/graph` | Neo4j 연결 확인(RETURN 1) | - | 공개 |
| S-02 | GET | `/health/index` | RAG 검색 색인 상태(벡터 색인 유무·청크 수·임베딩 모델) | - | 공개 |
| S-02 | GET | `/health/llm` | 모델 provider 연결 확인(실제로 /v1/models를 부른다) | - | 공개 |

**v0.1과 다른 점**

- 입찰공고(`type=BID`)는 판정하지 않는다. 지원사업 공고만 다룬다.
- 응답을 `data`·`outcome`으로 감싸는 공통 틀은 쓰지 않는다. 필요한 값은 응답마다 직접 들어 있고, 공통 정보는 `meta`에 있다(2.1).
- 내 조건은 여러 개가 아니라 계정마다 하나를 저장한다(P-01).
- 신청 문서는 서버에 저장하지 않는다. 초안을 응답으로만 돌려준다(8장).
- 목록 페이지는 `cursor`가 아니라 `page`·`size` 또는 `offset`·`limit`를 쓴다(2.5).

## 2. 공통 규칙

### 2.1 공통 정보 `meta`

공고·판정 응답에는 `meta`가 붙는다. 기준 정보 API(S-01)는 같은 필드를 응답 바로 아래에 준다.

```json
{
  "data_as_of": {"BIZINFO": "2026-12-23T14:45:03+09:00", "KSTARTUP": "2026-12-23T00:00:00+09:00"},
  "stale": false,
  "versions": {"rule": "0.1", "data": "20261223_1445", "schema": "support-notice-v1", "model": "qwen35-v3-r16"},
  "disclaimer": "이 결과는 참고용입니다. 신청 가능 여부와 선정은 공고 원문과 주관 기관의 판단에 따릅니다."
}
```

| 필드 | 형식 | 뜻 |
|---|---|---|
| `data_as_of` | 객체 | 출처별 마지막 수집 시각(ISO, KST) |
| `disclaimer` | 문자열 | 참고용이라는 면책 문구 |
| `stale` | 참·거짓 | 수집 지연 한도(APP_STALE_HOURS)를 넘었는지 |
| `versions` | 객체 | 규칙·데이터·스키마·모델 버전 |

### 2.2 오류

```json
{"detail": {"error": {"code": "NOT_FOUND", "message": "공고를 찾을 수 없습니다."}}}
```

화면은 `code`로 갈래를 정하고 `message`를 그대로 보여 준다. 형식 검증에 걸린 422는 FastAPI 기본 모양(`{"detail": [{"loc": …, "msg": …}]}`)으로 온다.

| 상태 | 코드 | 언제 |
|---|---|---|
| 400 | `CONFIRM_REQUIRED` | 탈퇴 확인 문구가 다르다 |
| 400 | `INVALID_UNSUBSCRIBE_LINK` | 수신 거부 링크가 올바르지 않다 |
| 401 | `UNAUTHENTICATED` | 토큰이 없거나 올바르지 않다 |
| 401 | `TOKEN_EXPIRED` | 토큰이 만료됐다 |
| 403 | `ROLE_DENIED` | 관리자가 아니다 |
| 404 | `NOT_FOUND` | 공고, 제보, 검수 공고, 재처리 작업이 없다 |
| 404 | `FORM_NOT_FOUND`, `FORM_FILE_MISSING`, `FIELD_NOT_FOUND` | 양식, 양식 원본 파일, 양식 칸이 없다 |
| 404 | `NOT_SAVED` | 관심 공고에 없는 공고다 |
| 409 | `CLARIFY_LIMIT` | 되묻기 2회를 다 썼다 |
| 409 | `CONFLICT` | 같은 재처리가 이미 돌고 있다 |
| 409 | `NOT_DRAFTABLE` | 신청서나 사업계획서 양식이 아니다 |
| 409 | `SAVED_LIMIT` | 관심 공고 수가 한도에 닿았다 |
| 410 | `EVALUATION_EXPIRED` | 판정 기록이 만료됐다. 다시 판정한다 |
| 413 | `TOO_LARGE`, `THREAD_TOO_LARGE` | 양식 파일이나 상담 이력이 너무 크다 |
| 422 | `INVALID_…` | 공고 ID, 조건, 지역 같은 입력 값이 올바르지 않다 |
| 422 | `PII_BLOCKED`, `INJECTION_BLOCKED` | 입력에 개인 식별 정보나 모델에 대한 지시문이 있다 |
| 422 | `REVIEW_CHECK_FAILED` | 검수 완료 검사를 통과하지 못해 작업 중으로 저장했다 |
| 429 | `RATE_LIMITED` | 요청 한도를 넘었다 |
| 500 | `INTERNAL_ERROR` | 서버 오류. 자세한 내용은 응답에 넣지 않는다 |
| 502 | `ACCOUNT_DELETE_FAILED` | 탈퇴 처리 중 오류가 났다 |
| 503 | `AUTH_UNAVAILABLE`, `STORAGE_UNAVAILABLE`, `REPORTS_UNAVAILABLE` | 로그인 서버나 저장소에 닿지 않는다 |
| 503 | `ENGINE_UNAVAILABLE`, `QUEUE_NOT_BUILT`, `METRICS_UNAVAILABLE` | 판정 엔진, 검수 큐, 지표가 준비되지 않았다 |
| 503 | `…_NOT_CONFIGURED`, `ALERTS_NOT_AVAILABLE` | 필요한 서버 설정이 없거나, 이 로그인으로는 서버 저장을 쓸 수 없다 |

**요청 한도.** 아래는 코드의 기본값이고 운영 환경 변수로 바꿀 수 있는 것도 있다.

| 대상 | 한도 |
|---|---|
| 챗봇(H-01) | 사용자마다 1분 10번, 하루 200번 |
| 모델에 대한 지시문 입력 | 10분에 3번 걸리면 잠시 막는다 |
| 오류 제보(R-01) | 10분에 5번 |
| 요청 본문 | 1MB. 양식 파일을 올리는 API는 파일 4MB까지 받는다 |

### 2.3 사유 코드 (FR-N13)

판정 결과의 `reasons`와 챗봇 `done.reason_code`에 쓴다.

| 코드 | 화면 | 뜻 | 챗봇 `outcome` |
|---|---|---|---|
| `NO_MATCH` | EX-01 | 조건에 맞는 공고가 없다 | `held` |
| `NO_TOPIC_MATCH` | EX-01 | 조건에 맞는 후보는 있으나 질문 주제에 맞는 공고가 없다. `NO_MATCH`와 함께 온다 | `held` |
| `INSUFFICIENT_PROFILE` | EX-02 | 판정에 필요한 값이 부족하다 | `held` |
| `REQ_UNPARSED` | EX-03 | 요건을 조건으로 해석하지 못했다 | `held` |
| `CHAIN_BROKEN` | EX-03 | 정의와 법령의 연결이 끊겼다 | `held` |
| `PII_BLOCKED`, `INJECTION_BLOCKED`, `OUT_OF_SCOPE`, `LEGAL_ADVICE` | EX-04 | 입력을 처리하지 않았다 | `refused` |
| `ROLE_DENIED` | EX-05 | 권한이 없다 | `refused` |
| `STALE_DATA`, `OUTPUT_BLOCKED` | EX-06 | 수집이 늦었다, 답을 안전 문구로 바꿨다 | `answered` |
| `SERVICE_DEGRADED` | EX-06 | 장애로 일부만 답했다 | `degraded` |

안내 문구는 서버의 고정 문구이며 모델이 쓰지 않는다. 차단 규칙과 임계값은 응답에 넣지 않는다.

**판정 배지와 상태 배지를 섞지 않는다.** 입력 차단이나 권한 없음은 공고의 신청 자격을 평가한 결과가 아니므로 "신청 불가" 배지를 쓰지 않는다.

### 2.4 ID 규칙

| 대상 | 형식 | 예 |
|---|---|---|
| 공고 | `{출처}:{원천 ID}`. 출처는 `BIZINFO`, `KSTARTUP`, `SMES24`. 경로에 넣을 때 URL 인코딩한다 | `BIZINFO:PBLN_000000000128083` |
| 지역 | `REGION:{법정동코드}`. 목록은 C-01에서 받는다 | `REGION:4111100000` |
| 판정 | `ev_` + 24자 | 5.0 참고 |
| 원문 구역 | `{공고 ID}#{구역}:{순번}` | `KSTARTUP:179814#apply_method:0` |

### 2.5 페이지

공고 목록(N-01)은 `page`(1부터)와 `size`(최대 100)를 쓴다. 관리자 목록(M-04, R-01)은 `offset`과 `limit`(최대 200)를 쓴다. 응답의 `total`은 필터를 적용한 전체 수다.

### 2.6 개인정보

- 사용자의 사업자등록번호·주민등록번호·연락처는 받지 않는다(MR-N3). 질문과 자유 입력은 서버가 다시 검사한다.
- 질문 본문과 조건 값, 회사 정보는 로그에 남기지 않는다.
- 공고의 공공기관 담당자 연락처는 공개 정보로 보고 그대로 보여 준다. 사용자 입력의 연락처와 구분한다.

## 3. 자원 모델

### 3.1 ApplicantProfile (지원사업 조건, SCR-01)

판정 입력이다. 보내지 않은 값은 "모름"이며 "제한 없음"으로 보지 않는다. 그 값을 쓰는 조건은 `UNKNOWN`이 된다. 빈 목록 `[]`은 "해당 없음"이다.

```json
{"region": "REGION:4111100000", "business_age_years": 2, "founder_age": 35, "employees": 12, "sme_status": "certified", "certifications": ["이노비즈"]}
```

| 필드 | 형식 | 뜻 |
|---|---|---|
| `applicant_origin` | 코드: DOMESTIC, FOREIGN (null 가능) | 신청 주체의 국내·외 구분 |
| `applicant_type` | 문자열 또는 문자열 목록 (null 가능) | 신청 대상 유형. 여러 개면 하나라도 맞으면 충족(A-5) |
| `birth_date` | 날짜 (null 가능) | 대표자 생년월일. 넣으면 만 나이를 기준일로 계산(A-4) |
| `business_age_years` | 숫자 (null 가능) | 업력(년) (0 이상) |
| `business_start_date` | 날짜 (null 가능) | 사업 개시일. 넣으면 업력을 기준일로 정확히 계산(A-2) |
| `business_types` | 문자열 목록 (null 가능) | 사업 형태(협동조합·소셜벤처기업 등). 하나라도 맞으면 충족, 빈 목록은 '해당 없음'(G-2) (최대 20개) |
| `certifications` | 문자열 목록 (null 가능) | 보유 인증·확인(벤처기업·이노비즈·기업부설연구소, 사회적기업·마을기업·자활기업과 그 예비 등). 빈 목록은 '해당 없음'(G-2) (최대 20개) |
| `employees` | 정수 (null 가능) | 상시 근로자 수(G-2) (0 이상) |
| `fact_contract` | ProfileFactContract (null 가능) | 인증·면허 같은 추가 사실 |
| `founder_age` | 정수 (null 가능) | 대표자 만 나이 (0 이상, 120 이하) |
| `individual_career_years` | 숫자 (null 가능) | 개인 신청자의 확인된 관련 경력 연수. 기업 업력과 별도 입력 (0 이상) |
| `industry_sectors` | 문자열 목록 (null 가능) | 신청 기업의 명시된 산업 분야 (최대 20개) |
| `market_entry_intent` | 참·거짓 (null 가능) | 한국 내 창업 또는 한국 시장 진출 의향 |
| `pre_founder` | 참·거짓 (null 가능) | 사업자등록 전 예비창업자 |
| `region` | 문자열 (null 가능) | 사업장 소재지 개념 ID (예: REGION:1127000000) |
| `revenue_krw` | 숫자 (null 가능) | 최근 결산연도 매출액(원)(G-2) (0 이상) |
| `sme_cert_valid_until` | 날짜 (null 가능) | 중소기업확인서 유효기간 끝나는 날(선택). 기준일 전에 끝나면 확인서 없음(중소기업 예정)으로 본다 |
| `sme_facts` | 객체 (null 가능) | 중소기업 상세 입력(선택): 업종 코드·평균매출액·자산총액·독립성 등 |
| `sme_status` | 코드: certified, expected (null 가능) | certified=중소기업확인서 보유, expected=중소기업 예정(확인서 없음) (E-5) |
| `support_history` | SupportHistoryRecord 목록 (null 가능) | 신청·선정·수혜 지원 이력. 미입력은 이력 없음으로 간주하지 않음 (최대 500개) |
| `support_history_complete` | 참·거짓 (null 가능) | 전체 사업·수혜 대상·기간에 걸쳐 지원 이력을 완전하게 확인했는지 여부 |

**구간 코드.** 입력 화면의 선택지다. `GET /api/meta`의 `bands`로 내려준다. 판정 요청에는 구간 코드가 아니라 위 표의 값을 보낸다.

| 항목 | 코드와 범위 |
|---|---|
| 직원 수 | `EMP_0` 0명, `EMP_1_4` 1~4명, `EMP_5_9` 5~9명, `EMP_10_49` 10~49명, `EMP_50_99` 50~99명, `EMP_100_299` 100~299명, `EMP_300_PLUS` 300명 이상 |
| 매출 | `REV_LT_100M` 1억 원 미만, `REV_100M_1B` 1억~10억 원, `REV_1B_5B` 10억~50억 원, `REV_5B_10B` 50억~100억 원, `REV_10B_PLUS` 100억 원 이상 |
| 대표자 나이 | `AGE_LT_20` 20세 미만, `AGE_20_29` 20~29세, `AGE_30_39` 30~39세, `AGE_40_49` 40~49세, `AGE_50_PLUS` 50세 이상 |
| 업력 | `BAGE_LT_1` 1년 미만, `BAGE_1_2` 1년 이상 2년 미만, `BAGE_2_3` 2년 이상 3년 미만, `BAGE_3_5` 3년 이상 5년 미만, `BAGE_5_7` 5년 이상 7년 미만, `BAGE_7_10` 7년 이상 10년 미만, `BAGE_10_PLUS` 10년 이상 |

### 3.2 추가 사실과 지원 이력

`ApplicantProfile`의 `fact_contract`와 `support_history`에 넣는 값이다. 공고나 사업에 따라 뜻이 달라지는 값은 `notice_id`를 붙여 그 공고에만 쓴다.

**ProfileFactContract**

| 필드 | 형식 | 뜻 |
|---|---|---|
| `facts` | ProfileFact 목록 (null 가능) | 사실 목록 (최대 500개) |
| `schema_version` | 코드: profile-facts-v1, profile-facts-v2 | 형식 버전 (기본 "profile-facts-v1") |
| `track_selections` | ProfileTrackSelection 목록 | 공고별로 고른 신청 유형 (최대 100개) |

**ProfileFact**

| 필드 | 형식 | 뜻 |
|---|---|---|
| `as_of` | 날짜 (null 가능) | 이 사실의 기준일 |
| `code_system` | 문자열 (null 가능) | 값의 코드 체계 (최대 80자) |
| `fact_id` | 문자열 | 사실 ID (최대 100자) |
| `fact_valid_from` | 날짜 (null 가능) | 사실의 효력 시작일 |
| `fact_valid_until` | 날짜 (null 가능) | 사실의 효력 종료일 |
| `issuer` | 문자열 (null 가능) | 발급 기관 (최대 200자) |
| `notice_id` | 문자열 (null 가능) | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 160자) |
| `object_id` | 문자열 (null 가능) | 대상 ID (최대 120자) |
| `object_type` | 코드: ENTERPRISE, HEADQUARTERS, BRANCH, FACTORY, RESEARCH_ORG, PERSON, CONTRACT, OTHER (null 가능) | 대상 종류(기업, 본사, 공장 등) |
| `source` | 문자열 (null 가능) | 출처 (최대 300자) |
| `source_kind` | 코드: APPLICANT_DECLARATION, GOVERNMENT_VERIFICATION, DOCUMENT, OTHER | 사실을 확인한 방법 (기본 "APPLICANT_DECLARATION") |
| `state` | 코드: MISSING, NOT_APPLICABLE, PROVIDED, CONFLICT, INVALID, AS_OF_UNKNOWN | 값의 상태 |
| `track_id` | 문자열 (null 가능) | 신청 유형 ID (최대 120자) |
| `unit` | 코드: KRW, USD, MONTH, YEAR, DAY, M2, PERSON, PERCENT (null 가능) | 단위 |
| `valid_from` | 날짜 (null 가능) | 유효 시작일 |
| `valid_until` | 날짜 (null 가능) | 유효 종료일 |
| `value` | 문자열 또는 정수 또는 숫자 또는 참·거짓 또는 날짜 또는 문자열 목록 (null 가능) | 값 |

**ProfileTrackSelection**

| 필드 | 형식 | 뜻 |
|---|---|---|
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 160자) |
| `source` | 문자열 (null 가능) | 출처 (최대 300자) |
| `state` | 코드: MISSING, PROVIDED, CONFLICT, INVALID | 선택 상태 (기본 "PROVIDED") |
| `track_id` | 문자열 (null 가능) | 신청 유형 ID (최대 120자) |

**SupportHistoryRecord**

| 필드 | 형식 | 뜻 |
|---|---|---|
| `event_date` | 날짜 | 날짜 |
| `event_type` | 코드: APPLIED, AWARDED, RECEIVED, DECLINED, WITHDRAWN | 이력 종류 |
| `program_type` | 문자열 | 사업 종류 (최대 120자) |
| `recipient_scope` | 코드: ENTERPRISE, PERSON | 받은 단위 |

### 3.3 NoticeSummary (목록 카드)

| 필드 | 형식 | 뜻 |
|---|---|---|
| `category` | 문자열 (null 가능) | 지원 분야(원천 대분류) |
| `d_day` | 정수 (null 가능) | 마감까지 남은 날(기준일=판정 기준일). 0=오늘 마감, 음수=지남, 마감일 없으면 null |
| `deadline` | 문자열 (null 가능) | 마감일 YYYY-MM-DD. 없으면 상시·예산 소진 시 등 |
| `detail_url` | 문자열 (null 가능) | 원천 상세 페이지 |
| `fetched_at` | 문자열 (null 가능) | 수집 시각 |
| `is_open` | 참·거짓 | 모집 중 여부(기준일 기준) |
| `notice_id` | 문자열 | 공고 ID (예: BIZINFO:PBLN_000000000128083) |
| `organization` | 문자열 (null 가능) | 소관 기관 |
| `published_at` | 문자열 (null 가능) | 게시 시각(기업마당). K-Startup은 없어 null |
| `region_label` | 문자열 (null 가능) | 공고 지역 표시 이름: 전국 / 서울 / 대구·경북 …. 모르면 null |
| `region_scope` | 코드: NATIONWIDE, SIDO, UNKNOWN (null 가능) | NATIONWIDE=전국(전 시도 태그), SIDO=특정 시도, UNKNOWN=지역 정보 없음 |
| `region_sido_ids` | 문자열 목록 | 공고 시도 개념 ID(region_scope=SIDO일 때) |
| `related_group_id` | 문자열 (null 가능) | 비슷한 공고 묶음 ID(차수·추가 모집 등). GET /api/notices/{id}/related |
| `source_system` | 문자열 | 출처: BIZINFO / KSTARTUP / SMES24 |
| `support_amount_max` | 정수 (null 가능) | 지원 내용 글에서 어림한 최대 지원 금액(원). 못 읽으면 null. 정렬·표시용, 판정에 안 씀 |
| `target` | 문자열 (null 가능) | 지원 대상 원문(기업마당 지원 대상 분류 / K-Startup 신청 대상 목록) |
| `title` | 문자열 | 제목 |

### 3.4 NoticeDetail (원문 보기)

| 필드 | 형식 | 뜻 |
|---|---|---|
| `application_start` | 문자열 (null 가능) | 접수 시작일 |
| `apply_url` | 문자열 (null 가능) | 신청 주소 |
| `attachments` | 객체 (null 가능) | 첨부 상태: count, text_extracted, preview_only, note |
| `category` | 문자열 (null 가능) | 지원 분야(원천 대분류) |
| `contact_text` | 문자열 (null 가능) | 담당 기관·연락처(공개 정보, 가리지 않음) |
| `d_day` | 정수 (null 가능) | 마감까지 남은 날(기준일=판정 기준일). 0=오늘 마감, 음수=지남, 마감일 없으면 null |
| `deadline` | 문자열 (null 가능) | 마감일 YYYY-MM-DD. 없으면 상시·예산 소진 시 등 |
| `detail_url` | 문자열 (null 가능) | 원천 상세 페이지 |
| `fetched_at` | 문자열 (null 가능) | 수집 시각 |
| `is_open` | 참·거짓 | 모집 중 여부(기준일 기준) |
| `meta` | ResponseMeta (null 가능) | 명세 §2.1 공통 meta |
| `notice_id` | 문자열 | 공고 ID (예: BIZINFO:PBLN_000000000128083) |
| `organization` | 문자열 (null 가능) | 소관 기관 |
| `period_status` | 문자열 (null 가능) | OPEN_WITH_DEADLINE 등 |
| `published_at` | 문자열 (null 가능) | 게시 시각(기업마당). K-Startup은 없어 null |
| `region_label` | 문자열 (null 가능) | 공고 지역 표시 이름: 전국 / 서울 / 대구·경북 …. 모르면 null |
| `region_scope` | 코드: NATIONWIDE, SIDO, UNKNOWN (null 가능) | NATIONWIDE=전국(전 시도 태그), SIDO=특정 시도, UNKNOWN=지역 정보 없음 |
| `region_sido_ids` | 문자열 목록 | 공고 시도 개념 ID(region_scope=SIDO일 때) |
| `related_count` | 정수 | 같은 묶음의 다른 공고 수(마감 보관 포함) (기본 0) |
| `related_group_id` | 문자열 (null 가능) | 비슷한 공고 묶음 ID(차수·추가 모집 등). GET /api/notices/{id}/related |
| `requirements_status` | 문자열 | 본문 요건 정규화 상태: parsed / partial / unparsed |
| `sections` | NoticeSection 목록 | 원문 구역 |
| `source_system` | 문자열 | 출처: BIZINFO / KSTARTUP / SMES24 |
| `support_amount_max` | 정수 (null 가능) | 지원 내용 글에서 어림한 최대 지원 금액(원). 못 읽으면 null. 정렬·표시용, 판정에 안 씀 |
| `target` | 문자열 (null 가능) | 지원 대상 원문(기업마당 지원 대상 분류 / K-Startup 신청 대상 목록) |
| `title` | 문자열 | 제목 |

`sections`의 한 항목(`NoticeSection`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `chunk_id` | 문자열 | 원문 구역 ID |
| `origin` | 문자열 | API / ATTACHMENT |
| `section` | 문자열 | 구역 이름: eligibility_api, support_details, att_eligibility@f0-1612 … |
| `source_span` | 객체 또는 아무 값 목록 (null 가능) | 첨부 원문 안의 위치. API 구역은 없음 |
| `text` | 문자열 | 본문 글 |

### 3.5 NoticeVerdict (공고 1건 판정)

v0.1의 `EligibilityResult`다. `verdict`는 규칙 평가기의 결과이며 모델이 바꾸지 않는다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `application_start` | 문자열 (null 가능) | 신청 시작일 |
| `basic_met` | 참·거짓 | 확인 필요 중 기본 조건은 모두 충족하고 공고별 개별 조건만 남은 공고 (기본 false) |
| `checklist` | ChecklistItem 목록 | 원문에서 확인할 조건 안내 |
| `conditions` | ConditionResult 목록 | 조건별 결과 |
| `deadline` | 문자열 (null 가능) | 신청 마감일 |
| `detail_url` | 문자열 (null 가능) | 공고 원문 주소 |
| `fetched_at` | 문자열 (null 가능) | 수집한 시각 |
| `individual_conditions` | 문자열 목록 | 사용자가 직접 확인할 공고별 개별 조건 원문(판정 규칙이 없는 조건) |
| `maybe_other_region` | 문자열 (null 가능) | 전 시도 태그지만 이 시도(이름) 사업일 수 있어 뒤로 보낸 공고. 프로필 지역과 다를 때만. 판정은 그대로(2026-12-02 사용자 결정·팀 검토 전) |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `organization` | 문자열 (null 가능) | 담당 기관 |
| `other_region` | 참·거짓 | 프로필 지역과 다른 시도 공고(include_other_regions=true일 때만 결과에 남는다) (기본 false) |
| `provisional` | 참·거짓 | 검수 전 임시 표시인지 (기본 false) |
| `published_at` | 문자열 (null 가능) | 공고일 |
| `reasons` | 문자열 목록 | 판정 사유 코드 |
| `region_label` | 문자열 (null 가능) | 공고 지역 표시 이름(전국 / 서울 / 대구·경북 …). 모르면 null |
| `requirements` | 객체 목록 | 판정기가 계산한 요건별 연결 논리·상태·조건 ID. 설명용이며 재판정하지 않는다 |
| `score` | 숫자 (null 가능) | 정렬에 쓰는 점수 |
| `source` | 문자열 (null 가능) | 출처 |
| `structure_ok` | 참·거짓 | 구조화 조건은 맞고 본문 확인만 남았는지 (기본 false) |
| `structured` | 문자열 | 구조화 필드(지역·업력 등)만 본 판정 |
| `support_amount_max` | 정수 (null 가능) | 글에서 어림한 최대 지원 금액(원). 못 읽으면 null |
| `title` | 문자열 (null 가능) | 제목 |
| `unparsed_text` | UnparsedExcerpt 목록 | 자동으로 해석하지 못한 원문 구역 |
| `verdict` | 코드: ELIGIBLE, NOT_ELIGIBLE, NEEDS_CHECK | 판정. 신청 가능, 신청 불가, 확인 필요 중 하나다 |
| `verdict_before` | 코드: ELIGIBLE, NOT_ELIGIBLE, NEEDS_CHECK (null 가능) | 바뀌기 전 판정 |

`conditions`의 한 항목(`ConditionResult`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `attribute` | 문자열 | 조건 종류(지역, 업력 등) |
| `cond_id` | 문자열 | 조건 ID |
| `evidence` | 문자열 | 근거 원문 |
| `flags` | 문자열 목록 | 주의 표시 |
| `path` | 문자열 목록 (null 가능) | 거친 개념 경로 |
| `reason` | 문자열 | 사유 |
| `status` | 코드: SATISFIED, UNSATISFIED, UNKNOWN | 상태 |
| `strength` | 문자열 | 조건의 세기. hard는 필수, soft는 우대다 |

`checklist`의 한 항목(`ChecklistItem`)이다. 해석하지 못한 공고에서 사용자가 직접 볼 문장을 알려 주며 판정에는 쓰지 않는다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `also` | 문자열 목록 | 같은 문장이 함께 해당하는 다른 종류 |
| `kind` | 코드: age, region, business_age, industry, company_size, exclusion | 확인할 조건의 종류 |
| `label` | 문자열 | 화면 표시용 종류 이름(나이, 지역(소재지·거주지) …) |
| `parsed` | 객체 (null 가능) | 나이 범위를 읽었으면 {min, min_inclusive, max, max_inclusive} |
| `profile_field` | 문자열 (null 가능) | 견줘 볼 프로필 필드 이름(founder_age, region …). 제외 대상은 null |
| `section` | 문자열 | 원문 구역 |
| `source_chunk_id` | 문자열 | 문장이 나온 원문 구역(청크) ID. N-02 sections의 chunk_id와 같다 |
| `text` | 문자열 | 원문 문장(200자까지) |
| `user_value_hint` | 문자열 (null 가능) | 사용자가 입력한 값(또는 미입력 안내). 충족 여부가 아니다 |

`unparsed_text`의 한 항목(`UnparsedExcerpt`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `chunk_id` | 문자열 | 원문 구역 ID |
| `label` | 문자열 | 화면 표시용 구역 이름 |
| `section` | 문자열 | 구역 이름(eligibility_api, att_eligibility@…, att_exclusion@…) |
| `text` | 문자열 | 본문 글 |

### 3.6 ConditionCheck (조건별 검증표 한 행, SCR-02-1)

| 필드 | 형식 | 뜻 |
|---|---|---|
| `attribute` | 문자열 | 조건 종류(지역, 업력 등) |
| `cond_id` | 문자열 | 조건 ID |
| `evidence` | CheckEvidence | 근거 원문 |
| `flags` | 문자열 목록 | 주의 표시 |
| `my_value` | MyValue | 내 조건 값과 출처 |
| `path` | 문자열 목록 (null 가능) | 거친 개념 경로 |
| `reason` | 문자열 | 사유 |
| `required` | CheckRequired | 공고가 요구하는 값(공고 근거 글) |
| `result` | 코드: SATISFIED, UNSATISFIED, UNKNOWN | 결과 |
| `strength` | 문자열 (null 가능) | 조건의 세기. hard는 필수, soft는 우대다 |

`my_value`(`MyValue`)는 값의 출처를 함께 준다. `INPUT`은 입력, `DERIVED`는 개념으로 도출, `MISSING`은 미입력이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `field` | 문자열 (null 가능) | 프로필 필드 이름. 입력 폼에 없는 속성이면 null |
| `source` | 코드: INPUT, DERIVED, MISSING | 값의 출처. 입력, 도출, 미입력 중 하나다 |
| `value` | 아무 값 | 입력한 값. source=MISSING이면 null |

### 3.7 ReasoningPath (추론 과정, SCR-02-2)

`steps`에 다섯 단계가 차례로 들어 있다. 그림용 노드와 간선은 G-01이 준다.

| 단계 `step` | 담긴 값 |
|---|---|
| `INPUT` | `items`: 입력한 조건의 이름과 값 |
| `CONCEPT` | `paths`: 조건마다 거친 개념(`nodes`)과 단계 수(`hops`) |
| `DEFINITION_LAW` | `chain_status`: 정의와 법령 연결이 필요 없으면 `NOT_NEEDED`, 끊겼으면 `BROKEN`, 그 밖에는 `GRAPH` |
| `EVALUATE` | `conditions`: 조건별 결과와 사유 |
| `COMBINE` | `rule`, `verdict`, `reason_codes`: 조건을 합친 규칙과 공고 판정 |

## 4. 공고 API

### N-01 GET /api/notices

공고 목록·검색. 판정은 하지 않는다(판정은 E-01). 페이지는 page/size. q는 낱말 AND(띄어쓰기 무시)로 제목·기관·분야에서 찾는다. sort=relevance는 q가 있을 때 관련도 순.

- 권한: 로그인

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `q` | 문자열 (null 가능) | 아니요 | 검색어 (최대 100자) |
| `source` | 문자열 (null 가능) | 아니요 | 출처 (최대 20자) |
| `include_closed` | 참·거짓 | 아니요 | 마감한 공고도 볼지 (기본 false) |
| `page` | 정수 | 아니요 | 쪽 번호 (1 이상, 기본 1) |
| `size` | 정수 | 아니요 | 한 쪽의 건수 (1 이상, 100 이하, 기본 20) |
| `region` | 문자열 (null 가능) | 아니요 | 지역 개념 ID. 그 시도 공고와 전국·지역 모름 공고만 (최대 40자) |
| `deadline_within_days` | 정수 (null 가능) | 아니요 | 오늘부터 N일 안에 마감하는 공고만 (0 이상, 365 이하) |
| `sort` | 문자열 | 아니요 | deadline(기본, 마감 임박) / closing_last(마감 늦은 순) / recent·latest(최신 게시) / relevance(관련도) / amount(지원 금액 큰 순, 어림값) / organization(기관명) / title(공고명). 모르는 값은 deadline (최대 20자, 기본 "deadline") |
| `include_text` | 참·거짓 | 아니요 | 검색어를 신청 자격 요약에서도 찾는다 (기본 false) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `excluded_other_region` | 정수 | region을 줬을 때 다른 시도 공고라 뺀 수 (기본 0) |
| `items` | NoticeSummary 목록 | 목록 |
| `meta` | ResponseMeta (null 가능) | 명세 §2.1 공통 meta |
| `page` | 정수 | 쪽 번호 |
| `size` | 정수 | 한 쪽의 건수 |
| `total` | 정수 | 필터를 적용한 뒤 전체 공고 수 |

- `q`는 띄어쓰기로 나눈 낱말을 모두 포함한 공고를 찾는다. 띄어쓰기를 지운 글에서도 찾으므로 `청년창업`과 `청년 창업`은 같다.
- `region`을 주면 그 시도 공고와 전국 공고, 지역을 모르는 공고만 남긴다. 모르는 지역 ID면 422 `INVALID_REGION`이다.
- 판정은 하지 않는다. 판정은 E-01이 한다.

### N-02 GET /api/notices/{notice_id}

공고 상세·원문 구역·첨부 상태. 없으면 404 NOT_FOUND.

- 권한: 로그인

**응답** 200: `NoticeDetail`. 표는 3장에 있다

### N-03 GET /api/notices/{notice_id}/spans

판정에 쓴 원문 위치. evaluation_id의 조건 근거 문구가 원문 구역에 글자 그대로 있을 때만 위치를 준다. 구조화 필드 값(예: supt_regin=경기)처럼 원문에 없는 근거는 found=false로 돌려준다.

- 권한: 로그인

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `evaluation_id` | 문자열 | 예 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 (최대 80자) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `evaluation_id` | 문자열 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `spans` | EvidenceSpan 목록 | 근거 문구의 원문 위치 |

조건 값을 주소에 넣지 않으려고 `evaluation_id`를 넘긴다. `spans`의 한 항목(`EvidenceSpan`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `chunk_id` | 문자열 (null 가능) | N-02 sections의 chunk_id |
| `cond_id` | 문자열 | 조건 ID |
| `end` | 정수 (null 가능) | 원문 구역 안의 끝 위치 |
| `found` | 참·거짓 | 원문 구역에 글자 그대로 있는지 |
| `section` | 문자열 (null 가능) | 원문 구역 |
| `start` | 정수 (null 가능) | 구역 글 안의 시작 위치 |
| `text` | 문자열 | 조건 근거 문구 |

### N-04 GET /api/notices/{notice_id}/forms

공고가 요구하는 서류와 초안을 쓸 수 있는 양식 목록을 돌려준다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `action` | 코드: APPLICATION, BUSINESS_PLAN, FORM_CHECK_NEEDED | FORM_CHECK_NEEDED: 초안을 쓸 양식을 찾지 못했다. 원문 첨부를 확인한다 |
| `forms` | NoticeForm 목록 | 초안을 쓸 수 있는 신청서·사업계획서 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `required_documents` | 문자열 목록 | 공고가 요구하는 서류 |
| `sign_yourself` | 문자열 목록 | 직접 서명할 동의서·확인서 이름 |

`forms`의 한 항목(`NoticeForm`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `document_type` | 코드: APPLICATION, BUSINESS_PLAN | 문서 종류. 신청서 또는 사업계획서다 |
| `fields_detected` | 정수 | 찾은 칸 수 |
| `file_name` | 문자열 | 파일 이름 |
| `form_id` | 문자열 | 양식 ID |
| `format` | 문자열 (null 가능) | 파일 확장자(HWP, HWPX, PDF 등). 모르면 null |
| `name` | 문자열 | 이름 |
| `source` | 고정값: "AUTO" | 출처 |

### N-04b GET /api/notices/{notice_id}/related

비슷한 공고: 같은 묶음(related_group_id, 차수·추가 모집 등)의 다른 공고. 모집 중·마감 가까운 순. 없으면 404.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `items` | NoticeSummary 목록 | 목록 |
| `meta` | ResponseMeta (null 가능) | 명세 §2.1 공통 meta |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `related_group_id` | 문자열 (null 가능) | 비슷한 공고 묶음 ID |
| `total` | 정수 | 전체 건수 |

## 5. 판정 API

### 5.0 `evaluation_id` 규칙 (모든 탭이 같은 판정을 보게)

- 조건과 규칙·데이터·스키마 버전으로 만든 ID다. 조건과 버전이 같으면 ID도 같다. 공고 ID는 들어가지 않아 목록과 상세가 같은 ID를 쓴다.
- 되묻기(E-04)로 조건이 바뀌면 새 ID를 준다. 이전 ID는 `parent_evaluation_id`, 바뀐 항목은 `changed_fields`에 있다.
- 화면은 새 ID를 받으면 검증표(E-02), 추론 과정(E-03), 원문 위치(N-03)를 새 ID로 다시 부른다.
- 조건은 서버 메모리에 30분만 둔다. 지나면 410 `EVALUATION_EXPIRED`이고, E-01을 다시 부르거나 E-02를 `POST`로 부른다.

### E-01 POST /api/eligibility

기업 조건으로 공고를 판정해 순위대로 돌려준다. 판정은 규칙 평가기가 하며 모델을 쓰지 않는다. 응답의 evaluation_id로 근거와 추론 과정을 다시 볼 수 있다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `full_list` | 참·거짓 | 아니요 | 공고 찾기 화면용(2026-12-17): 조건 미충족 공고도 결과 맨 뒤에 넣는다(다른 시도 공고는 include_other_regions를 따른다). 결과는 목록용으로 줄인다(unparsed_text·requirements·조건 evidence/path/flags 비움, 조건 미충족 공고는 checklist 없음) (기본 false) |
| `include_closed` | 참·거짓 | 아니요 | 마감한 공고도 볼지 (기본 false) |
| `include_other_regions` | 참·거짓 | 아니요 | 지역 검색 필터(결정 C-6 ②)를 끄고 다른 시도 공고도 결과 맨 뒤에 넣는다. 기본은 프로필 지역과 다른 특정 시도 공고를 뺀다(판정은 그대로) (기본 false) |
| `individual_filter` | 코드: strict, loose (null 가능) | 아니요 | 개인(예비창업자) 신청자 거르기(2026-12-03 사용자 결정, 팀 검토 전). strict: 신청 대상·예비창업자 조건이 충족인 공고만, loose: 미충족인 공고만 뺀다(확인 필요 포함). 판정은 그대로, 결과를 top으로 자르기 전에 거른다 |
| `profile` | ApplicantProfile | 예 | 기업 조건 |
| `question` | 문자열 | 아니요 | 검색어(선택). 비우면 판정만 한다 (최대 500자) |
| `source` | 코드: BIZINFO, KSTARTUP, SMES24 (null 가능) | 아니요 | 이 출처의 공고만 판정. 비우면 전체다 |
| `top` | 정수 | 아니요 | 돌려줄 공고 수 (1 이상, 2000 이하, 기본 10) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `basic_met_count` | 정수 | counts.NEEDS_CHECK 중 '기본 조건 충족 · 개별 조건 확인' 공고 수 (기본 0) |
| `candidates` | 정수 | 판정 대상이 된 공고 수 |
| `counts` | 객체 | 판정별 공고 수 |
| `evaluated` | 정수 | 판정한 공고 수 |
| `evaluation_id` | 문자열 (null 가능) | 판정 ID(명세 §5.0). 공고ID 없이 프로필·데이터 버전으로 정해지는 결정적 ID |
| `excluded_other_region` | 정수 | 지역 검색 필터로 뺀 다른 시도 공고 수(region_filter.excluded_other_region과 같다) (기본 0) |
| `individual_filter` | 객체 (null 가능) | 개인 신청자 거르기를 썼을 때: mode(strict/loose), excluded(뺀 공고 수) |
| `input_layer` | 문자열 | 판정에 쓴 데이터 층(cleaned / parsed) |
| `meta` | ResponseMeta (null 가능) | 명세 §2.1 공통 meta(수집 시각·버전·면책 문구) |
| `missing_inputs` | 객체 목록 | '기본 조건 확인 필요' 공고에서 비어 있는 내 조건: {field, notices}(많은 순). field는 프로필 입력 이름(region_detail = 시·군·구) |
| `reason_codes` | 문자열 목록 | 후보 0건이면 NO_MATCH(EX-01). 질문 주제에 맞는 공고가 없어 비웠으면 NO_TOPIC_MATCH도 붙는다 |
| `region_filter` | 객체 (null 가능) | 지역 검색 필터(C-6 ②): applied, user_sido, user_sido_label, include_other_regions, other_region, other_region_counts, excluded_other_region |
| `relax_hints` | 객체 목록 | 후보 0건일 때 풀면 후보가 생기는 조건: {field, label, candidates}. 지역 검색 필터로 비었으면 field=include_other_regions |
| `results` | NoticeVerdict 목록 | 판정 결과. 순위대로다 |
| `searched` | 객체 (null 가능) | 찾아본 범위(명세 E-01): 판정한 공고 수·출처·마감 포함 여부 |

- 모델을 쓰지 않는다. 입력 검증, 모집 중 필터, 규칙 평가, 순위 정하기 순서다.
- 프로필에 `region`이 있으면 다른 시도 공고를 판정 뒤에 뺀다. `include_other_regions`를 `true`로 주면 빼지 않고 결과 뒤로 보낸다.
- 후보가 없으면 `NO_MATCH`와 함께, 어느 조건을 풀면 후보가 생기는지 `relax_hints`로 알린다.

요청 예시다.

```json
{"profile": {"region": "REGION:4111100000", "business_age_years": 2, "employees": 7}, "top": 20, "include_closed": false}
```

### E-02 GET /api/eligibility/{notice_id}

evaluation_id의 조건으로 한 공고의 조건별 검증표. 만료면 410(그때는 POST로).

- 권한: 로그인

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `evaluation_id` | 문자열 | 예 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 (최대 80자) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `by_result` | 객체 | 판정 결과별 조건 수. 0인 것은 키가 없다 |
| `by_source` | 객체 | 값 출처별 조건 수. 0인 것은 키가 없다 |
| `checks` | ConditionCheck 목록 | 조건별 검증표 |
| `evaluation_id` | 문자열 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 |
| `meta` | ResponseMeta | 기준 시각, 버전, 면책 문구 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `result` | NoticeVerdict | 결과 |

`POST /api/eligibility/{notice_id}`는 `evaluation_id` 대신 조건을 본문으로 받는다. 응답은 같다.

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `profile` | ApplicantProfile | 예 | 기업 조건 |

### E-03 GET /api/eligibility/{notice_id}/path

추론 과정: INPUT → CONCEPT → DEFINITION_LAW → EVALUATE → COMBINE. 같은 입력이면 같은 결과. 시각화용 노드·간선은 GET /api/graph/path?notice_id=&region=(Neo4j)가 준다(graph_url).

- 권한: 로그인

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `evaluation_id` | 문자열 | 예 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 (최대 80자) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `evaluation_id` | 문자열 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 |
| `meta` | ResponseMeta | 기준 시각, 버전, 면책 문구 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `steps` | PathInputStep 또는 PathConceptStep 또는 PathDefinitionStep 또는 PathEvaluateStep 또는 PathCombineStep 목록 | 추론 단계 |
| `verdict` | 코드: ELIGIBLE, NOT_ELIGIBLE, NEEDS_CHECK | 판정. 신청 가능, 신청 불가, 확인 필요 중 하나다 |

### E-04 POST /api/eligibility/clarify

되묻기 답을 프로필에 더해 그 공고를 다시 판정한다. 새 evaluation_id(부모·바뀐 필드 포함). 최대 2회.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `answers` | 객체 | 아니요 | ApplicantProfile 필드 이름 → 값. 이번 판정에만 쓰고 저장하지 않는다 |
| `evaluation_id` | 문자열 | 예 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 (최대 80자) |
| `notice_id` | 문자열 | 예 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 80자) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `after` | NoticeVerdict | 바뀐 뒤의 판정 |
| `ask_count` | 정수 | 되물은 횟수 |
| `before` | NoticeVerdict | 바뀌기 전의 판정 |
| `changed_fields` | 문자열 목록 | 답으로 바뀐 조건 이름 |
| `evaluation_id` | 문자열 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 |
| `meta` | ResponseMeta | 기준 시각, 버전, 면책 문구 |
| `next_questions` | NextQuestion 목록 | 더 물을 것(최대 3개). 두 번 물었으면 빈 목록 |
| `parent_evaluation_id` | 문자열 | 되묻기 전의 판정 번호 |
| `reason_codes` | 문자열 목록 | 두 번 물어도 모르는 값이 남으면 INSUFFICIENT_PROFILE |

되묻기는 최대 2회다. 넘으면 409 `CLARIFY_LIMIT`이다. 답은 이번 판정에만 쓰고 저장한 조건(P-01)을 바꾸지 않는다. `next_questions`의 한 항목(`NextQuestion`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `cond_id` | 문자열 | 조건 ID |
| `field` | 문자열 | 항목 이름 |
| `input` | 코드: CONCEPT_REGION, DATE, BOOLEAN, MULTI_SELECT, SELECT, NUMBER | 입력 칸의 종류 |
| `label` | 문자열 | 화면에 보일 이름 |

## 6. 챗봇 API

### H-01 POST /api/chat

질문에 답한다. 답은 SSE 이벤트로 차례로 온다. 판정과 근거 이벤트가 설명 글보다 먼저 나간다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `agent` | 코드: auto, eligibility, notice_qa, definition, graph_query | 아니요 | auto면 오케스트레이터가 고른다. 아니면 그 에이전트만 실행 (기본 "auto") |
| `ask_count` | 정수 | 아니요 | 이미 되물은 횟수(최대 2회) (0 이상, 2 이하, 기본 0) |
| `history` | HistoryTurn 목록 | 아니요 | 앞 대화(오래된 것부터). 최근 6개 메시지(3턴)만, 메시지당 500자까지 쓴다. 사용자 턴에도 입력 가드를 걸어 걸린 턴은 버린다. 계획·경로 결정, 지시어 해소('그 공고'), 공고 질의 재작성에만 쓴다 |
| `include_closed` | 참·거짓 | 아니요 | 마감한 공고도 볼지 (기본 false) |
| `last_notice_ids` | 문자열 목록 | 아니요 | 앞 답변이 가리킨 공고 id(인용·판정 순). '그 공고'·'거기' 같은 지시어를 이 공고로 푼다 |
| `notice_id` | 문자열 (null 가능) | 아니요 | 특정 공고를 지목하면 검색 없이 그 공고만 판정 (최대 80자) |
| `profile` | ApplicantProfile | 아니요 | 조건 폼 입력(범주형) |
| `question` | 문자열 | 예 | 질문. 개인정보(번호·연락처)는 넣지 않는다 (최대 1000자) |
| `top` | 정수 | 아니요 | 돌려줄 공고 수 (1 이상, 20 이하, 기본 5) |

요청 예시다.

```json
{"question": "수원 장안구 소기업인데 지금 신청할 수 있는 공고 있어?", "profile": {"region": "REGION:4111100000"},
 "agent": "auto", "history": [{"role": "user", "text": "수원 창업 지원사업 알려줘"}],
 "last_notice_ids": ["KSTARTUP:179814"]}
```

- `history`는 최근 6개 메시지, 메시지당 500자까지 쓴다. 입력 가드에 걸린 앞 메시지는 버린다.
- `last_notice_ids`는 "그 공고" 같은 말을 풀 때 쓴다.
- `agent`는 `auto`(오케스트레이터가 고름), `eligibility`, `notice_qa`, `definition`, `graph_query` 중 하나다.

**응답 이벤트**

한 이벤트는 `event: <종류>` 줄과 `data: {"type": "<종류>", …}` 줄이다. `route`가 먼저 오고, 에이전트마다 `agent`(시작), 근거 이벤트, `token`, `agent`(끝)가 온다. `done`은 마지막에 한 번 온다.

| 이벤트 | 보내는 곳 | 뜻 |
|---|---|---|
| `route` | 오케스트레이터 | 실행 계획. 도중에 바뀌면 `method=replan`으로 다시 나간다 |
| `agent` | 오케스트레이터 | 하위 에이전트의 시작과 끝 |
| `ask` | 자격 판정 | 조건이 하나도 없어 되묻는다(최대 2회) |
| `verdict` | 자격 판정 | 공고 하나의 판정. 판정 순위대로 나간다 |
| `requirement` | 자격 판정 | 공고의 조건 하나를 평가한 값 |
| `path` | 자격 판정 | 사용자 지역에서 조건 지역까지의 경로 |
| `definition` | 자격 판정·용어 정의 | 용어의 정의와 법령 조문 |
| `retrieval` | 공고 질의·그래프 질의 | 검색 결과. 답보다 먼저 나간다 |
| `grade` | 공고 질의 | 찾은 구역의 관련성 등급(모델 채점을 켠 모드만) |
| `expand` | 공고 질의 | 이웃 구역까지 넓힌 묶음(넓히기를 켠 모드만) |
| `graph_rows` | 그래프 질의 | 그래프에서 찾은 공고 목록. 화면이 링크와 마감일로 그린다 |
| `token` | 모든 에이전트 | 답 글 조각. 출력 가드를 통과한 문장만 나간다 |
| `citation` | 공고 질의 | 답이 인용한 구역 |
| `banner` | 모든 에이전트 | 안내 띠 |
| `usage` | 모든 에이전트 | 모델 토큰 수 |
| `done` | 오케스트레이터 | 끝. 늘 마지막에 한 번만 나간다 |
| `error` | API·웹 중계 | 답을 끝내지 못했다. `done`이 오지 않는다 |

이벤트마다 담긴 필드다. 별표(*)는 늘 있는 필드다.

| 이벤트 | 필드 |
|---|---|
| `route` | `plan`*: 에이전트 이름 순서. 범위 밖이면 빈 목록<br>`method`*: `rule`·`llm`·`default`·`forced`·`replan`·`scope`·`llm_scope`<br>`intent`*: 의도 이름<br>`reason`*: 그렇게 정한 까닭<br>`resolved_notice_ids`: "그 공고"를 푼 공고 id<br>`reference`: 후보가 여럿일 때 고른 방식<br>`missing`: 답에서 빠져 다시 찾는 항목 |
| `agent` | `name`*: 에이전트 이름<br>`status`*: `start`·`end`<br>`step`*: 몇 번째 단계(1부터)<br>`outcome`: 끝일 때 결과<br>`reason_code`: 끝일 때 사유 코드<br>`elapsed_ms`: 걸린 시간(ms)<br>`requested_agent`: 계획에 있던 에이전트<br>`runner`: 실제로 돈 에이전트<br>`fallback`: 다른 에이전트가 대신했나<br>`fallback_reason`: 대신한 까닭<br>`graph_query_executed`: 그래프 질의가 실제로 돌았나 |
| `ask` | `fields`*: 물어볼 항목 이름<br>`ask_count`*: 지금까지 되물은 횟수<br>`text`*: 사용자에게 보일 글 |
| `verdict` | `notice_id`*: 공고 id<br>`title`*: 공고 제목<br>`verdict`*: `ELIGIBLE`·`NEEDS_CHECK`·`NOT_ELIGIBLE`<br>`reasons`*: 판정 사유 코드<br>`unknown`*: 확인하지 못한 조건 id<br>`source`*: 수집한 포털<br>`detail_url`*: 원문 주소<br>`fetched_at`*: 수집 시각<br>`deadline`*: 마감일<br>`unparsed_text`*: 자동으로 해석하지 못한 요건 원문 구역<br>`maybe_other_region`*: 다른 지역 공고일 수 있음<br>`browse`*: 조건 없이 둘러보는 목록인가 |
| `requirement` | `notice_id`*: 공고 id<br>`cond_id`: 조건 id<br>`attribute`: 조건 종류<br>`status`: `SATISFIED`·`UNSATISFIED`·`UNKNOWN` 등<br>`strength`: `hard`·`soft`<br>`reason`: 사유<br>`evidence`: 원문 근거<br>`flags`: 주의 표시 |
| `path` | `notice_id`*: 공고 id<br>`cond_id`*: 조건 id<br>`source`*: `neo4j`·`evaluator`<br>`reached`*: 이어졌나<br>`nodes`*: 거친 개념<br>`rels`*: 거친 관계<br>`edge_evidence`*: 관계의 근거<br>`evidence_status`*: 근거 상태<br>`target`: 조건 지역 id<br>`target_name`: 조건 지역 이름 |
| `definition` | `notice_id`*: 공고 id(용어 질문이면 null)<br>`cond_id`*: 조건 id(용어 질문이면 null)<br>`term`*: 용어<br>`concept`*: 개념 id<br>`law`*: 법령 이름<br>`article_no`*: 조문 번호<br>`article_title`*: 조문 제목<br>`law_url`*: 법령 주소<br>`needs_review`*: 사람 확인이 필요한가<br>`broken`*: 법령 연결이 끊겼나<br>`agent`: 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다<br>`text`: 정의 원문(용어 질문일 때)<br>`review_status`: 검수 상태<br>`delegated_basis`: 위임된 하위 법령 |
| `retrieval` | `agent`*: 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다<br>`mode`*: `hybrid`·`bm25`·`graph`·`metadata`·`brief`·`intent`·`error`<br>`query`: 검색에 쓴 글<br>`rewritten`: 질의를 다시 썼나<br>`chunks`: 찾은 원문 구역<br>`scope`: 좁힌 공고 수<br>`elapsed_ms`: 걸린 시간(ms)<br>`error`: 실패한 예외 이름<br>`graph_applied`: 그래프 신호가 순위에 들어갔나<br>`graph_source`: 그래프 신호의 출처<br>`graph_error`: 그래프 신호 실패 이름<br>`timings_ms`: 검색 단계별 시간<br>`count`: 그래프 질의 결과 수<br>`notice_ids`: 그래프 질의가 찾은 공고 |
| `grade` | `agent`*: 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다<br>`method`*: 채점 방식<br>`labels`*: 구역별 등급 |
| `expand` | `agent`*: 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다<br>`groups`*: 묶음 |
| `graph_rows` | `agent`*: 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다<br>`total`*: 전체 결과 수<br>`relations`*: 질의가 거친 관계<br>`rows`*: 보여 줄 행 |
| `token` | `text`*: 글<br>`agent`: 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다<br>`source`: `template`이면 고정 문구 |
| `citation` | `agent`*: 보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다<br>`chunk_ids`*: 화면에 보일 구역 id<br>`actual_chunk_ids`*: 모델이 실제로 인용한 구역<br>`supplemental_chunk_ids`*: 인용이 없어 대신 붙인 구역 |
| `banner` | `code`*: 아래 배너 코드<br>`text`*: 사용자에게 보일 글<br>`notice_ids`: 해당 공고 |
| `usage` | `prompt_tokens`: 입력<br>`completion_tokens`: 출력 |
| `done` | `outcome`*: 아래 결과 값<br>`reason_code`*: 사유 코드. 없으면 null<br>`tools_used`*: 거친 단계<br>`provider`*: 답한 모델 제공자<br>`fallback_depth`*: 몇 번째 예비 모델인가(0이면 1순위)<br>`prompt_version`*: 프롬프트 버전<br>`agents`: 실행한 에이전트<br>`plan`: 마지막 계획<br>`route_method`: 계획을 정한 방법<br>`intent`: 의도 이름<br>`runs`: 단계별 결과<br>`failures`: 복구한 장애<br>`failure_log`: 장애 기록<br>`disclaimer`: 고지 문구<br>`timing`: 전체·첫 글자·단계별 시간<br>`llm_metrics`: 모델 호출 요약<br>`run_id`: 실행 id<br>`case_id`: 사례 id<br>`cited`: 하위: 인용 구역<br>`notice_ids`: 하위: 다음 단계로 넘길 공고<br>`context`: 하위: 모델에 넘긴 구역<br>`rail_flags`: 하위: 검색 레일이 뺀 문장 수<br>`term`: 하위: 찾은 용어 |
| `error` | `code`*: `SERVICE_DEGRADED`·`UPSTREAM_TIMEOUT`·`UPSTREAM_BROKEN`<br>`message`*: 사용자에게 보일 글 |

**결과 값(`outcome`)**

| 값 | 뜻 |
|---|---|
| `answered` | 답했다 |
| `degraded` | 장애로 일부만 답했다 |
| `held` | 근거나 조건이 부족해 유보했다 |
| `refused` | 안전 규칙이나 서비스 범위 때문에 답하지 않았다 |
| `failed` | 처리하지 못했다 |

**배너 코드**

| 코드 | 뜻 |
|---|---|
| `SERVICE_DEGRADED` | 모델이나 저장소 장애로 일부만 보인다 |
| `OUTPUT_BLOCKED` | 답 일부를 안전 문구로 바꿨다 |
| `OUTPUT_REGENERATED` | 설명 일부를 다시 만들었다 |
| `EVIDENCE_MISSING` | 출처나 근거 표시가 없다 |
| `EVIDENCE_WEAK` | 딱 맞는 원문이 없어 일부 관련된 구역으로 답한다 |
| `GRAPH_UNAVAILABLE` | 그래프 DB 대신 내장 사전을 썼다 |
| `STALE_DATA` | 수집이 늦었다 |

- 입력 가드에 걸리면 고정 문구 `token`과 `done`(`outcome=refused`)만 온다.
- 출력 가드에 걸린 문장은 보내지 않는다. 다시 만들거나 안전 문구로 바꾸고 `banner`로 알린다.
- 모델 장애 때는 판정과 고정 안내만 보낸다. 도중에 예외가 나면 `error`로 끝나고 `done`은 오지 않는다.

### H-02 상담 이력

계정마다 최근 10개를 둔다. 넘으면 오래된 것부터 지운다. 서버 저장을 쓸 수 없으면 503이고, 웹은 브라우저 저장으로 돌아간다.

#### GET /api/me/chat-threads

계정에 저장한 상담 이력 목록을 돌려준다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `items` | ChatThread 목록 | 최근 10개, 새것부터 |
| `total` | 정수 | 전체 건수 |

#### PUT /api/me/chat-threads/{thread_id}

상담 이력 하나를 저장한다. 있으면 덮어쓴다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `notice_title` | 문자열 (null 가능) | 아니요 | 공고 제목 (최대 300자) |
| `title` | 문자열 | 아니요 | 제목 (최대 200자) |
| `turns` | 객체 목록 | 예 | 대화 내용 (최대 8개) |

**응답** 200: `ChatThread`. 표는 이 절에 있다

#### DELETE /api/me/chat-threads/{thread_id}

내 상담 이력 하나를 지운다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `deleted` | 고정값: true | 지웠는지 |
| `id` | 문자열 | ID |

#### DELETE /api/me/chat-threads

내 상담 이력을 모두 지운다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `deleted` | 고정값: true | 지웠다는 표시 |

`items`의 한 항목(`ChatThread`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `id` | 문자열 | ID |
| `notice_title` | 문자열 (null 가능) | 공고 제목 |
| `title` | 문자열 | 제목 |
| `turns` | 객체 목록 | 웹이 보낸 대화 그대로. 서버가 모양을 정하지 않는다 |
| `updated_at` | 문자열 (null 가능) | 바꾼 시각 |

## 7. 내 조건·계정 API

### A-01 GET /api/me

로그인한 사용자의 ID, 역할, 이메일을 돌려준다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `dev` | 참·거짓 | 개발용 가짜 사용자인지 |
| `email` | 문자열 (null 가능) | 이메일 |
| `role` | 코드: user, admin | 역할 |
| `user_id` | 문자열 | 사용자 ID |

### A-03 DELETE /api/me/account

회원 탈퇴. 확인 문구가 맞아야 처리한다. 되돌릴 수 없다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `confirm` | 문자열 | 아니요 | 확인 문구 |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `deleted` | 고정값: true | 탈퇴 처리 완료 |
| `documents_deleted` | 정수 | 서류 보관함에서 지운 파일 수 |

확인 문구(`confirm`)는 `탈퇴`다. 다르면 400 `CONFIRM_REQUIRED`이고 아무것도 지우지 않는다. 처리한 뒤에는 되돌릴 수 없다.

### A-04 GET /api/auth/config

웹 로그인 화면이 Supabase Auth를 부를 때 쓰는 공개 설정. 로그인 전에 부르므로 인증이 없다.

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `enabled` | 참·거짓 | 로그인을 쓸 수 있는지 |
| `providers` | 문자열 목록 | 켜 둔 로그인 방법(email, google 등). enabled=false면 빈 목록 |
| `publishable_key` | 문자열 (null 가능) | 브라우저에 내보내도 되는 공개 키. enabled=false면 null |
| `url` | 문자열 (null 가능) | Supabase 주소. enabled=false면 null |

### P-01 내 기업 조건

계정마다 하나를 저장한다. 웹 조건 폼의 값만 받으며 모르는 칸이 있으면 422 `INVALID_CONDITION_FORM`이다.

#### GET /api/me/condition

계정에 저장한 내 기업 조건. 없으면 form=null.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `form` | 객체 (null 가능) | 웹 조건 폼 그대로(web/lib/profile.ts ProfileForm). 사용자가 채운 칸만 있다 |
| `id` | 문자열 (null 가능) | ID |
| `updated_at` | 문자열 (null 가능) | 바꾼 시각 |

#### PUT /api/me/condition

내 기업 조건을 계정에 저장(있으면 덮어쓴다). 알림 설정의 '새 공고 지역' 조건으로도 고를 수 있다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `form` | 객체 | 예 | 웹 조건 폼(ProfileForm). 모르는 칸은 받지 않는다 |

**응답** 200: 위와 같은 모양(`MyConditionResponse`)

#### DELETE /api/me/condition

계정에 저장한 내 기업 조건을 지운다. 알림 설정이 이 조건을 가리키면 FK(on delete set null)로 지역 거르기만 풀린다.

- 권한: 로그인

**응답** 200: 위와 같은 모양(`MyConditionResponse`)

### AL-01 관심 공고·알림

#### GET /api/me/saved-notices

관심 공고 목록을 돌려준다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `items` | SavedNotice 목록 | 저장한 순서 |
| `total` | 정수 | 전체 건수 |

#### PUT /api/me/saved-notices/{notice_id}

공고를 관심 공고에 넣는다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `saved` | 참·거짓 | 넣었으면 true, 뺐으면 false |

#### PATCH /api/me/saved-notices/{notice_id}

관심 공고의 신청 단계·메모를 바꾼다. 보낸 항목만 바꾸고, 관심 공고에 없는 공고면 404.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `memo` | 문자열 (null 가능) | 아니요 | 메모(300자까지, 빈 글자면 지운다) (최대 300자) |
| `stage` | 코드: saved, preparing, submitted, selected, rejected (null 가능) | 아니요 | 신청 단계 |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `memo` | 문자열 | 메모 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `stage` | 코드: saved, preparing, submitted, selected, rejected | 단계 |

#### DELETE /api/me/saved-notices/{notice_id}

공고를 관심 공고에서 뺀다.

- 권한: 로그인

**응답** 200: 위와 같은 모양(`SavedToggleResponse`)

#### GET /api/me/alerts

메일 알림 설정을 돌려준다.

- 권한: 로그인

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `condition_id` | 문자열 (null 가능) | 알림에 쓸 저장 조건 ID |
| `conditions` | SavedCondition 목록 | 고를 수 있는 내 저장 조건 |
| `consent_at` | 문자열 (null 가능) | 메일 수신 동의 시각. 꺼져 있으면 null |
| `deadline_days` | 정수 | 마감 며칠 전에 알릴지 |
| `email_enabled` | 참·거짓 | 메일 알림을 켰는지 |
| `new_notices` | 참·거짓 | 새 공고 알림을 받을지 |
| `updated_at` | 문자열 (null 가능) | 바꾼 시각 |

#### PUT /api/me/alerts

메일 알림 설정을 저장한다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `condition_id` | 문자열 (null 가능) | 아니요 | 새 공고 알림을 거를 저장 조건(user_conditions.id): 다른 시도·신청 불가 공고를 뺀다. 없으면 거르지 않는다 |
| `deadline_days` | 정수 | 아니요 | 관심 공고 마감 며칠 전부터 알릴지(1~30) (1 이상, 30 이하, 기본 3) |
| `email_enabled` | 참·거짓 | 아니요 | 메일 알림을 켰는지 (기본 false) |
| `new_notices` | 참·거짓 | 아니요 | 새 공고 알림을 받을지 (기본 false) |

**응답** 200: 위와 같은 모양(`AlertSettingsResponse`)

- 관심 공고는 500개까지다. 넘으면 409 `SAVED_LIMIT`이다.
- 신청 단계는 `saved`, `preparing`, `submitted`, `selected`, `rejected`다. 메모는 300자까지다.
- 모든 읽기와 쓰기는 로그인한 사용자 ID로 거른다. 이메일 주소는 알림 표에 두지 않는다.
- 저장 결과를 확인하지 못하면 503에 `write_uncertain: true`가 붙는다. 다시 보내기 전에 저장됐는지 확인한다.

관심 공고 한 건(`SavedNotice`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `deadline` | 문자열 (null 가능) | 신청 마감일 |
| `known` | 참·거짓 | 공고 데이터에 있는 공고인지 |
| `memo` | 문자열 | 없으면 빈 글자 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `organization` | 문자열 (null 가능) | 담당 기관 |
| `saved_at` | 문자열 (null 가능) | 저장한 시각 |
| `source` | 문자열 (null 가능) | 출처 |
| `stage` | 코드: saved, preparing, submitted, selected, rejected | 단계 |
| `title` | 문자열 (null 가능) | 공고 데이터에 없으면 null(deadline·source·organization도 같다) |

### AL-02 POST /api/alerts/unsubscribe

메일의 수신 거부 링크를 처리한다. 링크에 든 서명 값(t)으로 확인하므로 로그인이 필요 없다.

- 권한: 공개

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `t` | 문자열 | 예 | 메일 링크에 든 서명 값 (최대 120자) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `unsubscribed` | 고정값: true | 수신 거부 완료 |

### R-01 오류 제보

#### POST /api/notices/{notice_id}/reports

공고의 조건 해석, 원문, 판정 오류를 제보한다. 201로 답한다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `evaluation_id` | 문자열 (null 가능) | 아니요 | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 (최대 80자) |
| `kind` | 코드: REQ_PARSE, SOURCE_MISSING, VERDICT_WRONG, OTHER | 예 | 종류 |
| `message` | 문자열 | 아니요 | 내용 (최대 500자) |
| `reason_codes` | 문자열 목록 | 아니요 | 사유 코드 (최대 10개) |

**응답** 201

| 필드 | 형식 | 뜻 |
|---|---|---|
| `created_at` | 문자열 | 만든 시각 |
| `note` | 문자열 | 안내 문구 |
| `report_id` | 문자열 | 제보 번호 |

#### GET /api/admin/reports

받은 제보 목록. 최신순이다.

- 권한: 관리자

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `notice_id` | 문자열 (null 가능) | 아니요 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 80자) |
| `kind` | 문자열 (null 가능) | 아니요 | 종류 (최대 20자) |
| `status` | 문자열 (null 가능) | 아니요 | 상태 (최대 20자) |
| `offset` | 정수 | 아니요 | 건너뛸 건수 (0 이상, 기본 0) |
| `limit` | 정수 | 아니요 | 돌려줄 건수 (1 이상, 200 이하, 기본 50) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `counts` | 객체 | 종류별 수. 공고 필터만 적용한다 |
| `items` | ErrorReportItem 목록 | 최근 순 |
| `kinds` | 객체 | 종류 코드 → 화면 이름 |
| `partial` | 참·거짓 | true면 Supabase를 못 읽어 서버 파일의 제보만 있다 |
| `status_counts` | 객체 | 상태별 수. 공고 필터만 적용한다 |
| `statuses` | 객체 | 상태 코드 → 화면 이름 |
| `total` | 정수 | 필터를 적용한 수 |

#### PATCH /api/admin/reports/{report_id}

제보의 처리 상태와 메모를 바꾼다. 이력이 남는다.

- 권한: 관리자

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `note` | 문자열 | 아니요 | 처리 메모(왜 반영·제외했는지) (최대 300자) |
| `status` | 코드: NEW, IN_REVIEW, RESOLVED, DISMISSED | 예 | 상태 |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `report` | ErrorReport | 바꾼 제보 |

제보 한 건(`ErrorReportItem`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `admin_note` | 문자열 (null 가능) | 관리자 메모 |
| `created_at` | 문자열 | 만든 시각 |
| `evaluation_id` | 문자열 (null 가능) | 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다 |
| `handled_at` | 문자열 (null 가능) | 처리한 시각 |
| `handled_by` | 문자열 (null 가능) | 처리한 관리자 |
| `history` | ReportHistory 목록 (null 가능) | 최근 20번 |
| `kind` | 코드: REQ_PARSE, SOURCE_MISSING, VERDICT_WRONG, OTHER | 종류 |
| `message` | 문자열 | 내용 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `notice_title` | 문자열 (null 가능) | 공고 데이터에 없으면 null |
| `reason_codes` | 문자열 목록 | 사유 코드 |
| `report_id` | 문자열 | 제보 번호 |
| `status` | 코드: NEW, IN_REVIEW, RESOLVED, DISMISSED | 상태 |
| `user_id` | 문자열 (null 가능) | 탈퇴했거나 개발용 사용자면 null일 수 있다 |

## 8. 신청 문서 API

### 8.1 순서

v0.1의 "작업 문서 만들기 → 생성" 대신, 저장하지 않고 한 번에 초안을 돌려주는 방식으로 만들었다.

1. N-04로 공고의 양식을 고르거나, D-04로 가진 양식을 올린다
2. D-05로 초안을 만든다. 규칙이 칸을 채우고, 모델이 교정하고, 코드가 검증한다
3. 필요한 칸만 D-03으로 다듬거나 작성 예시를 받는다
4. D-06으로 원본 양식에 들어가는 칸을 확인하고, D-07로 HWPX 파일을 받는다

칸의 상태는 `AUTO`(입력에서 옮김), `EXAMPLE`(AI가 쓴 작성 예시), `BLANK`(근거가 없어 비움), `MANUAL`(직접 입력할 칸)이다. 시스템이 대신 제출하지 않는다.

### 8.2 API

### D-05 POST /api/applications/draft

양식 하나의 초안을 만든다. 규칙으로 칸을 채우고 모델이 교정한 뒤 코드가 검증한다. 서버에 저장하지 않는다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `company_facts` | 객체 | 아니요 | 항목 이름(또는 주제) → 사용자가 쓴 회사·사업 설명. 예: {'주요 제품': '...', '사업 아이템': '...'}. 서술 항목은 이 내용만 근거로 쓴다 |
| `examples` | 참·거짓 | 아니요 | 조건·회사 정보로 못 채운 빈칸에 공고에 맞춘 작성 예시(EXAMPLE)를 넣는다 (기본 true) |
| `extra_fields` | UploadedField 목록 | 아니요 | fill-preview가 양식에서 더 찾은 칸(항목 목록이 놓친 칸, 2026-12-16) (최대 60개) |
| `form` | UploadedForm (null 가능) | 아니요 | 올린 양식(forms/parse 결과). 주면 form_id 대신 이것을 쓴다 |
| `form_id` | 문자열 | 아니요 | 공고 첨부 양식 ID(N-04). form을 주면 비워도 된다 (최대 200자) |
| `notice_id` | 문자열 | 예 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 80자) |
| `profile` | ApplicantProfile | 아니요 | 기업 조건 |
| `review` | 참·거짓 | 아니요 | 검토 모델로 규칙 결과를 고친다. 양식 화면을 처음 띄울 때는 끈다(속도) (기본 true) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `checks` | DraftCheck 목록 | 점검 결과 |
| `counts` | DraftCounts | 상태별 칸 수 |
| `document_type` | 코드: APPLICATION, BUSINESS_PLAN | 문서 종류. 신청서 또는 사업계획서다 |
| `example` | DraftExample | 작성 예시 결과 |
| `fields` | DraftField 목록 | 양식 순서 |
| `form_id` | 문자열 | 양식 ID |
| `form_name` | 문자열 | 양식 이름 |
| `notice` | 문자열 | 안내 문구 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `review` | DraftReview | 검토 모델 결과. 모델이 없거나 실패해도 규칙으로 채운 초안은 준다 |
| `status` | 고정값: "DRAFT" | 상태 |

초안의 한 칸(`DraftField`)이다.

| 필드 | 형식 | 뜻 |
|---|---|---|
| `can_example` | 참·거짓 (null 가능) | AI 예시를 쓸 수 있는 칸인지. draft 응답에만 있다 |
| `columns` | 문자열 목록 (null 가능) | 표 칸의 열 이름 |
| `display` | 문자열 (null 가능) | 화면 이름(모델이 칸을 정리한 양식에만 있다) |
| `example_numbers` | 정수 (null 가능) | 예시에서 ○○로 바꾼 숫자 수. 있을 때만 |
| `field_id` | 문자열 | 양식 칸 ID |
| `group` | 문자열 (null 가능) | 묶음 제목 |
| `hint` | 문자열 (null 가능) | 양식에 적힌 작성 안내 |
| `history` | FieldHistory 목록 (null 가능) | 검토 모델이 고쳤을 때만 있다 |
| `kind` | 문자열 (null 가능) | short, choice, narrative, table |
| `label` | 문자열 | 화면에 보일 이름 |
| `needs_confirm` | 참·거짓 (null 가능) | 검토 모델이 보기를 골랐으면 true |
| `note` | 문자열 (null 가능) | AUTO에는 없다 |
| `options` | 문자열 목록 (null 가능) | 보기 칸의 보기 |
| `required` | 참·거짓 | 필수 칸 (기본 false) |
| `rows` | 문자열 목록 (null 가능) | 표 칸의 행 이름 |
| `section` | 문자열 (null 가능) | 양식 안의 구역 제목 |
| `sources` | FieldSource 목록 | 근거 |
| `status` | 코드: AUTO, EXAMPLE, BLANK, MANUAL | AUTO: 입력에서 옮김, EXAMPLE: AI가 쓴 작성 예시, BLANK: 근거가 없어 비움, MANUAL: 직접 입력할 칸 |
| `text` | 문자열 | 본문 글 |
| `unit` | 문자열 (null 가능) | 단위 |

### D-03 POST /api/applications/draft/polish

서술 칸 하나를 모델이 다듬는다. 사용자가 버튼을 누를 때만 부른다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `company_facts` | 객체 | 아니요 | 항목 이름(또는 주제) → 사용자가 쓴 회사·사업 설명. 예: {'주요 제품': '...', '사업 아이템': '...'}. 서술 항목은 이 내용만 근거로 쓴다 |
| `current_text` | 문자열 | 아니요 | 지금 칸에 있는 문장(사용자가 고친 것 포함) (최대 2000자) |
| `examples` | 참·거짓 | 아니요 | 조건·회사 정보로 못 채운 빈칸에 공고에 맞춘 작성 예시(EXAMPLE)를 넣는다 (기본 true) |
| `extra_fields` | UploadedField 목록 | 아니요 | fill-preview가 양식에서 더 찾은 칸(항목 목록이 놓친 칸, 2026-12-16) (최대 60개) |
| `field_id` | 문자열 | 예 | 양식 칸 ID (최대 20자) |
| `form` | UploadedForm (null 가능) | 아니요 | 올린 양식(forms/parse 결과). 주면 form_id 대신 이것을 쓴다 |
| `form_id` | 문자열 | 아니요 | 공고 첨부 양식 ID(N-04). form을 주면 비워도 된다 (최대 200자) |
| `instruction` | 문자열 | 아니요 | 문체 요청(예: '개조식으로', '더 짧게') (최대 200자) |
| `notice_id` | 문자열 | 예 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 80자) |
| `profile` | ApplicantProfile | 아니요 | 기업 조건 |
| `review` | 참·거짓 | 아니요 | 검토 모델로 규칙 결과를 고친다. 양식 화면을 처음 띄울 때는 끈다(속도) (기본 true) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `can_example` | 참·거짓 (null 가능) | AI 예시를 쓸 수 있는 칸인지. draft 응답에만 있다 |
| `checks` | DraftCheck 목록 (null 가능) | polish=OK일 때만 있다 |
| `columns` | 문자열 목록 (null 가능) | 표 칸의 열 이름 |
| `display` | 문자열 (null 가능) | 화면 이름(모델이 칸을 정리한 양식에만 있다) |
| `example_numbers` | 정수 (null 가능) | 예시에서 ○○로 바꾼 숫자 수. 있을 때만 |
| `field_id` | 문자열 | 양식 칸 ID |
| `group` | 문자열 (null 가능) | 묶음 제목 |
| `hint` | 문자열 (null 가능) | 양식에 적힌 작성 안내 |
| `history` | FieldHistory 목록 (null 가능) | 검토 모델이 고쳤을 때만 있다 |
| `kind` | 문자열 (null 가능) | short, choice, narrative, table |
| `label` | 문자열 | 화면에 보일 이름 |
| `needs_confirm` | 참·거짓 (null 가능) | 검토 모델이 보기를 골랐으면 true |
| `note` | 문자열 (null 가능) | AUTO에는 없다 |
| `options` | 문자열 목록 (null 가능) | 보기 칸의 보기 |
| `polish` | 코드: OK, NOT_ALLOWED, NO_INPUT, UNAVAILABLE, EMPTY | 다듬기 결과 |
| `removed_numbers` | 문자열 목록 (null 가능) | 입력에 없어 [입력 필요]로 바꾼 숫자. 있을 때만 |
| `required` | 참·거짓 | 필수 칸 (기본 false) |
| `rows` | 문자열 목록 (null 가능) | 표 칸의 행 이름 |
| `section` | 문자열 (null 가능) | 양식 안의 구역 제목 |
| `sources` | FieldSource 목록 | 근거 |
| `status` | 코드: AUTO, EXAMPLE, BLANK, MANUAL | AUTO: 입력에서 옮김, EXAMPLE: AI가 쓴 작성 예시, BLANK: 근거가 없어 비움, MANUAL: 직접 입력할 칸 |
| `text` | 문자열 | 본문 글 |
| `unit` | 문자열 (null 가능) | 단위 |

### D-03b POST /api/applications/draft/example

칸 하나에 공고에 맞춘 작성 예시를 쓴다. 사용자가 그 칸의 버튼을 누를 때만 부른다.

- 권한: 로그인

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `company_facts` | 객체 | 아니요 | 항목 이름(또는 주제) → 사용자가 쓴 회사·사업 설명. 예: {'주요 제품': '...', '사업 아이템': '...'}. 서술 항목은 이 내용만 근거로 쓴다 |
| `examples` | 참·거짓 | 아니요 | 조건·회사 정보로 못 채운 빈칸에 공고에 맞춘 작성 예시(EXAMPLE)를 넣는다 (기본 true) |
| `extra_fields` | UploadedField 목록 | 아니요 | fill-preview가 양식에서 더 찾은 칸(항목 목록이 놓친 칸, 2026-12-16) (최대 60개) |
| `field_id` | 문자열 | 예 | 양식 칸 ID (최대 20자) |
| `form` | UploadedForm (null 가능) | 아니요 | 올린 양식(forms/parse 결과). 주면 form_id 대신 이것을 쓴다 |
| `form_id` | 문자열 | 아니요 | 공고 첨부 양식 ID(N-04). form을 주면 비워도 된다 (최대 200자) |
| `notice_id` | 문자열 | 예 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 80자) |
| `profile` | ApplicantProfile | 아니요 | 기업 조건 |
| `review` | 참·거짓 | 아니요 | 검토 모델로 규칙 결과를 고친다. 양식 화면을 처음 띄울 때는 끈다(속도) (기본 true) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `can_example` | 참·거짓 (null 가능) | AI 예시를 쓸 수 있는 칸인지. draft 응답에만 있다 |
| `checks` | DraftCheck 목록 (null 가능) | example=OK일 때만 있다 |
| `columns` | 문자열 목록 (null 가능) | 표 칸의 열 이름 |
| `display` | 문자열 (null 가능) | 화면 이름(모델이 칸을 정리한 양식에만 있다) |
| `example` | 코드: OK, NOT_ALLOWED, EMPTY, UNAVAILABLE | 작성 예시 결과 |
| `example_numbers` | 정수 (null 가능) | 예시에서 ○○로 바꾼 숫자 수. 있을 때만 |
| `field_id` | 문자열 | 양식 칸 ID |
| `group` | 문자열 (null 가능) | 묶음 제목 |
| `hint` | 문자열 (null 가능) | 양식에 적힌 작성 안내 |
| `history` | FieldHistory 목록 (null 가능) | 검토 모델이 고쳤을 때만 있다 |
| `kind` | 문자열 (null 가능) | short, choice, narrative, table |
| `label` | 문자열 | 화면에 보일 이름 |
| `needs_confirm` | 참·거짓 (null 가능) | 검토 모델이 보기를 골랐으면 true |
| `note` | 문자열 (null 가능) | AUTO에는 없다 |
| `options` | 문자열 목록 (null 가능) | 보기 칸의 보기 |
| `required` | 참·거짓 | 필수 칸 (기본 false) |
| `rows` | 문자열 목록 (null 가능) | 표 칸의 행 이름 |
| `section` | 문자열 (null 가능) | 양식 안의 구역 제목 |
| `sources` | FieldSource 목록 | 근거 |
| `status` | 코드: AUTO, EXAMPLE, BLANK, MANUAL | AUTO: 입력에서 옮김, EXAMPLE: AI가 쓴 작성 예시, BLANK: 근거가 없어 비움, MANUAL: 직접 입력할 칸 |
| `text` | 문자열 | 본문 글 |
| `unit` | 문자열 (null 가능) | 단위 |

### D-04 POST /api/applications/forms/parse

사용자가 올린 양식 파일에서 항목을 뽑는다. 본문은 파일 바이트 그대로 보내고, 파일 이름은 x-file-name 헤더(URL 인코딩)에 넣는다. 4MB까지이며 파일을 저장하지 않는다.

- 권한: 로그인

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `notice_id` | 문자열 | 예 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 80자) |

**요청**

본문은 양식 파일 바이트다. 파일 이름은 x-file-name 헤더에 넣는다. 4MB까지다.

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `forms` | ParsedForm 목록 | 신청서·사업계획서만. 초안 요청의 form으로 그대로 보낸다 |
| `message` | 문자열 (null 가능) | PARSED가 아닐 때만 있다 |
| `required_documents` | 문자열 목록 | 공고가 요구하는 서류 |
| `status` | 코드: PARSED, NO_FIELDS, FAILED | FAILED: 글자를 읽지 못함. 이때도 HTTP 200이다 |

### D-06 POST /api/applications/draft/fill-preview

칸마다 원본 양식에 들어가는지(fillable)와 못 들어가는 이유(skipped). 값은 받지 않는다.

- 권한: 로그인

**요청**

본문은 양식 정보 JSON(x-json-length 헤더에 바이트 수)과, 올린 양식이면 그 파일 바이트를 이어 붙인 것이다. 파일 이름은 x-file-name 헤더에 넣는다. 4MB까지다.

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `extra_fields` | ExtraField 목록 | 항목 목록이 놓쳐 양식에서 더 찾은 칸 |
| `fillable` | 문자열 목록 | 원본 양식에 들어가는 칸 id |
| `groups` | 객체 | 묶음 제목 칸 id → 나눠 쓰는 칸 id |
| `rebuilt` | 참·거짓 | PDF·DOCX라 표로 다시 만든 HWPX인지 |
| `skipped` | SkippedField 목록 | 들어가지 않는 칸과 까닭 |
| `tables` | 객체 | 채울 수 있는 표 칸 id → 모양 |
| `tickable` | 문자열 목록 | 보기에 표시할 수 있는 칸 id |

### D-07 POST /api/applications/draft/export

화면에서 확인한 값을 공고 원문 양식에 채워 HWPX 파일로 내려준다. 채우지 못한 칸은 x-fill-report 헤더로 알린다.

- 권한: 로그인

**요청**

본문은 양식 정보와 확인한 값의 JSON(x-json-length 헤더에 바이트 수)과, 올린 양식이면 그 파일 바이트를 이어 붙인 것이다. 파일 이름은 x-file-name 헤더에 넣는다. 4MB까지다.

**응답** 200: HWPX 파일 바이트. 채우지 못한 칸은 `x-fill-report` 헤더로 알린다

## 9. 운영자 API (관리자만)

일반 사용자가 부르면 403 `ROLE_DENIED`다.

### M-01 GET /api/admin/status

운영 현황·수집 상태: 출처별 마지막 수집 시각·건수, 검수·재처리 대기열, 기간 상태. 없는 파일 항목은 null.

- 권한: 관리자

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `checked_at` | 문자열 | 확인한 시각 |
| `notes` | 문자열 목록 | 알림 글 |
| `notices` | 정수 | 서비스 중인 공고 수 |
| `observability` | Observability | 관측 도구 상태 |
| `period_status` | PeriodStatus (null 가능) | 정리층 원본이 없으면 null |
| `queues` | QueueStatus | 검수·재처리 대기열 |
| `sources` | SourceStatus 목록 | 출처별 수집 상태 |

### M-03 POST /api/admin/reprocess

실패 건 재처리. {stage, run_id 또는 notice_ids} → 202 {job_id}. 실패 건만 대상으로 잡는다.

- 권한: 관리자

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `notice_ids` | 문자열 목록 (null 가능) | 아니요 | 공고 ID 목록 (최대 500개) |
| `run_id` | 문자열 (null 가능) | 아니요 | 수집 실행 번호 (최대 100자) |
| `stage` | 코드: FETCH, EXTRACT, NORMALIZE | 예 | 단계 |

**응답** 202

| 필드 | 형식 | 뜻 |
|---|---|---|
| `created_at` | 문자열 | 만든 시각 |
| `error` | 문자열 (null 가능) | FAILED일 때만 있다 |
| `job_id` | 문자열 | 재처리 작업 번호 |
| `notice_ids` | 문자열 목록 | 공고 ID 목록 |
| `result` | 객체 (null 가능) | DONE일 때만 있다. 결과별 파일 수: FIXED, STILL_FAILED, SOURCE_MISSING |
| `run_id` | 문자열 (null 가능) | 수집 실행 번호 |
| `stage` | 코드: FETCH, EXTRACT, NORMALIZE | 단계 |
| `status` | 코드: QUEUED, RUNNING, DONE, FAILED, CANCELLED | 상태 |
| `target_count` | 정수 | 대상 건수 |
| `targets_preview` | ReprocessTarget 목록 | 대상 앞 20개 |
| `updated_at` | 문자열 | 바꾼 시각 |

지금은 `EXTRACT` 단계만 된다. API는 작업을 대기열에 넣고, 수집 PC의 도구가 처리한다. `FETCH`와 `NORMALIZE`는 501 `NOT_IMPLEMENTED`다. 진행 상태는 `GET /api/admin/reprocess/{job_id}`가 같은 모양으로 돌려준다.

### M-04 요건 정규화 검수

#### GET /api/admin/reviews

요건 검수 큐 목록. 상태, 출처, 자동 분류로 거르고 정렬한다.

- 권한: 관리자

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `status` | 문자열 (null 가능) | 아니요 | UNREVIEWED·NEEDS_REVIEW·VERIFIED (최대 20자) |
| `source` | 문자열 (null 가능) | 아니요 | 출처 (최대 20자) |
| `open_only` | 참·거짓 | 아니요 | 모집 중인 공고만 볼지 (기본 false) |
| `q` | 문자열 (null 가능) | 아니요 | 검색어 (최대 100자) |
| `offset` | 정수 | 아니요 | 건너뛸 건수 (0 이상, 기본 0) |
| `limit` | 정수 | 아니요 | 돌려줄 건수 (1 이상, 200 이하, 기본 30) |
| `tier` | 문자열 (null 가능) | 아니요 | 자동 분류 단계(RED·YELLOW·GREEN). human=RED·YELLOW (최대 10자) |
| `sort` | 코드: priority, rank | 아니요 | priority: 모집 중·마감 임박 → 조회수 → 최근 수집 순(기본). rank: 큐를 만들 때 정한 순위(priority_rank) (기본 "priority") |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `auto_tiers` | 객체 | 검수 전 공고의 자동 분류별 수. 분류가 없으면 키가 'None'이다 |
| `counts` | 객체 | 검수 상태별 수(전체) |
| `items` | ReviewSummary 목록 | 목록 |
| `sort` | 코드: priority, rank | 정렬 기준 |
| `stale` | 정수 | 검수 뒤 원문이 바뀐 공고 수 |
| `total` | 정수 | 필터를 적용한 수 |

#### GET /api/admin/reviews/{notice_id}

검수할 공고 하나의 원문, 조건 후보, 저장한 검수 내용을 돌려준다.

- 권한: 관리자

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `fields` | ReviewField 목록 | 고를 수 있는 조건 속성 |
| `operators` | 객체 | 속성 종류(kind) → 쓸 수 있는 연산자 |
| `review` | ReviewRow | 검수 내용 |

#### PUT /api/admin/reviews/{notice_id}

검수 내용을 저장한다. 검수 완료 검사를 통과하지 못하면 작업 중으로 저장하고 422로 알린다.

- 권한: 관리자

**요청**

| 필드 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `action` | 코드: save, verify, reopen | 예 | 저장 방식 |
| `conditions` | ConditionIn 목록 | 아니요 | 사람이 옮긴 조건 |
| `logic` | 코드: AND, OR | 아니요 | 자격(ELIGIBILITY) 조건 사이 논리. 제외 조건은 따로 AND (기본 "AND") |
| `none_in_text` | 참·거짓 | 아니요 | 원문에 판정할 자격 조건이 없음(CONFIRMED_NONE_IN_PROVIDED_TEXT) (기본 false) |
| `review_comment` | 문자열 | 아니요 | 검수 메모 |
| `whole_notice_conditions_complete` | 참·거짓 | 아니요 | 공고 전체의 조건을 다 옮겼는지 (기본 false) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `errors` | 문자열 목록 | 늘 빈 목록. 문제가 있으면 422로 답한다 |
| `review` | ReviewRow | 검수 내용 |

#### POST /api/admin/reviews/ingest

검수 완료(VERIFIED)한 공고를 판정 입력으로 내보내고 판정 엔진에 반영한다.

- 권한: 관리자

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `reload` | 참·거짓 | 아니요 | 반영 뒤 판정 엔진이 검수 결과를 다시 읽는다(API 재시작 불필요) (기본 true) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `applied` | 정수 | 판정에 반영한 공고 수 |
| `ingested_at` | 문자열 | 반영한 시각 |
| `note` | 문자열 | 안내 문구 |
| `queue_rows` | 정수 | 검수 큐의 공고 수 |
| `rejected` | RejectedReview 목록 | 거절한 공고와 이유 |
| `reloaded` | EngineReloadResponse (null 가능) | reload=false이거나 엔진이 없으면 null |
| `unreviewed_logic_omitted` | 문자열 목록 | 검수하지 않은 논리 묶음을 뺀 공고 ID |
| `verified` | 정수 | 검수 완료한 공고 수 |
| `whole_notice_complete` | 정수 | 공고 전체를 검수한 수 |
| `with_logic` | 정수 | 조건 묶음(그리고·또는)이 있는 공고 수 |

#### POST /api/admin/reviews/reload

반영 파일(service/reviewed_*.jsonl)을 판정 엔진이 다시 읽는다. ingest 없이 파일을 바꿨을 때 쓴다.

- 권한: 관리자

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `after` | 정수 | 다시 읽은 뒤 반영된 공고 수 |
| `before` | 정수 | 다시 읽기 전 검수 요건이 붙은 공고 수 |
| `reviewed` | 정수 | 공고 전체를 확인한 공고 수 |

저장 방식(`action`)은 `save`(작업 중), `verify`(검수 완료), `reopen`(다시 작업)이다. 검수 완료(`VERIFIED`)한 공고만 판정에 반영한다.

## 10. 개념·메타 API

### C-01 GET /api/concepts

입력 폼용 지역 목록. 그래프가 없거나 닿지 않으면 내장 지역 사전을 쓴다.

- 권한: 로그인

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `scheme` | 문자열 | 아니요 | 개념 종류. 지금은 region만 있다 (기본 "region") |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `items` | RegionConcept 목록 | 목록 |
| `scheme` | 고정값: "region" | 개념 종류. 지금은 region만 있다 |
| `source` | 코드: neo4j, local | local이면 그래프에 닿지 않아 내장 지역 사전을 썼다 |

### G-01 GET /api/graph/path

공고 → 요건 → 조건 → 개념(사용자 지역 → 조건 지역 경로 강조) → 정의 → 조문 → 법령.

- 권한: 로그인

**쿼리**

| 이름 | 형식 | 필수 | 뜻 |
|---|---|---|---|
| `notice_id` | 문자열 | 예 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) (최대 80자) |
| `region` | 문자열 (null 가능) | 아니요 | 지역 (최대 40자) |

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `edges` | GraphEdge 목록 | 그래프 관계 |
| `nodes` | GraphNode 목록 | 그래프 노드 |
| `notice_id` | 문자열 | 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |

### S-01 GET /api/meta

수집 시각, 버전, 면책 문구, 구간 코드표를 준다. 로그인 없이 연다.

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `bands` | 객체 | 입력 구간 코드표: EMP(직원 수), REV(매출), AGE(대표자 나이), BAGE(업력) |
| `bands_status` | 문자열 | 구간 기준의 확정 상태 |
| `data_as_of` | 객체 | 출처별 마지막 수집 시각(ISO, KST) |
| `disclaimer` | 문자열 | 참고용이라는 면책 문구 |
| `sources` | SourceTerms 목록 | 출처별 이용 조건 안내 |
| `stale` | 참·거짓 | 수집 지연 한도(APP_STALE_HOURS)를 넘었는지 |
| `versions` | 객체 | 규칙·데이터·스키마·모델 버전 |

### S-02 상태 확인

#### GET /health

서버 생존 확인. 외부 저장소에는 접속하지 않고 설정이 있는지만 알린다(값은 내보내지 않는다).

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `configured` | ConfiguredStores | 설정이 있는지만 본다. 실제 연결은 확인하지 않는다 |
| `environment` | 문자열 | APP_ENV 값(local, prod 등) |
| `status` | 고정값: "ok" | 상태 |

#### GET /health/live

이벤트 루프가 도는지만 본다(자동 재시작의 기준). 스레드 풀을 쓰지 않아 외부 저장소가 느려도 영향을 받지 않는다.

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `status` | 고정값: "ok" | 상태 |

#### GET /health/ready

판정 엔진·데이터로 실제 판정이 되는지 본다(배포·데이터 교체의 기준). 외부 저장소·모델은 보지 않는다.

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `reason` | 문자열 (null 가능) | 준비되지 않은 까닭 코드(LOADING, ENGINE_LOAD_FAILED, NO_NOTICES 등). 준비됐으면 null |
| `status` | 코드: ready, not_ready | ready면 HTTP 200, not_ready면 503 |

#### GET /health/graph

Neo4j 연결 확인(RETURN 1). 주소는 내보내지 않는다.

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `configured` | 참·거짓 | 설정이 있는지 |
| `reachable` | 참·거짓 | 연결되는지 |

#### GET /health/index

RAG 검색 색인 상태(벡터 색인 유무·청크 수·임베딩 모델). 실제 엔진이 없으면 dense=false.

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `chunks` | 정수 | 색인에 든 원문 구역 수 |
| `dense` | 참·거짓 | 벡터 검색을 쓸 수 있는지 |
| `dim` | 정수 (null 가능) | 벡터 차원. 벡터 색인이 없으면 null |
| `graph_boost` | GraphBoostStatus (null 가능) | 그래프 신호. 꺼져 있으면 null |
| `indexed` | 정수 | 벡터가 있는 청크 수 |
| `last_error` | 문자열 (null 가능) | 마지막 벡터 검색 오류. 없으면 null |
| `model` | 문자열 (null 가능) | 임베딩 모델. 벡터 색인이 없으면 null |
| `rrf` | RrfWeights (null 가능) | BM25·벡터 순위를 섞는 값 |
| `source` | 문자열 (null 가능) | 벡터 출처: supabase / file. 벡터 색인이 없으면 null |

#### GET /health/llm

모델 provider 연결 확인(실제로 /v1/models를 부른다). 주소·키는 내보내지 않고 이름과 상태만 알린다.

- 권한: 공개

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `breakers` | 객체 | provider 이름 → 차단기 상태. open이면 지금 부르지 않는다 |
| `providers` | 객체 | provider 이름 → 연결됨. 30초 동안 기억한 값 |
| `roles` | 객체 | 역할 → 시도할 provider 이름(순서대로) |

### 10.1 관측·평가

| 볼 것 | 어디서 |
|---|---|
| 토큰 사용량 | 챗봇 `usage` 이벤트, Langfuse |
| 응답 시간 | 챗봇 `done.timing`, Langfuse |
| 요청 수·오류율·지연 | O-03, Prometheus `/metrics`와 Grafana. `/metrics`는 토큰이 있어야 읽는다 |
| 답변 품질과 판정 정확도 | API 밖의 평가 스크립트 |

### O-03 GET /api/admin/monitoring

요청 수·오류율·라우트별 지연(p50·p95)·판정 수·데이터 신선도·LLM 차단기·Grafana 링크. 값은 프로세스 시작 뒤 누적.

- 권한: 관리자

**응답** 200

| 필드 | 형식 | 뜻 |
|---|---|---|
| `chat` | ChatStats | 상담 집계 |
| `data` | DataFreshness | 데이터 갱신 상태 |
| `generated_at` | 숫자 | 유닉스 초 |
| `grafana` | GrafanaLinks | Grafana 주소 |
| `llm` | LlmSummary | 모델 상태 |
| `process` | ProcessInfo | 서버 프로세스 정보 |
| `requests` | RequestTotals | 요청 집계 |
| `routes` | RouteStats 목록 | 요청이 많은 순 |
| `verdicts` | 객체 | 판정별 건수 |

값은 서버가 켜진 뒤의 누적이다. 다시 켜면 0부터 센다. 긴 기간의 추세는 Grafana에서 본다.

## 11. 구현 범위

### 11.1 v0.1에서 모양이 바뀐 API

| 번호 | v0.1 | 지금 |
|---|---|---|
| P-01 | `/api/profiles`에 조건 여러 개 | `/api/me/condition`에 조건 하나 |
| H-02 | `/api/conversations` | `/api/me/chat-threads` |
| D-03 | 항목 다시 쓰기 `…/regenerate` | 다듬기 `…/draft/polish`, 작성 예시 `…/draft/example` |
| D-04 | 작업 문서에 양식 올리기 | `/api/applications/forms/parse`. 파일을 저장하지 않는다 |
| D-05 | 작업 문서의 초안 생성 `…/generate` | `/api/applications/draft` |
| M-04 | `/api/admin/review`, 승인 `…/approve` | `/api/admin/reviews`, 저장할 때 `action=verify`로 검수 완료 |

### 11.2 v0.1에 있었지만 만들지 않은 API

| 번호 | 기능 |
|---|---|
| A-02 | 동의 조회·등록·철회(`/api/consents`) |
| E-05 | 값을 바꿔 보는 가정 판정(`/api/eligibility/what-if`) |
| D-01, D-02 | 작업 문서 저장·목록·수정·삭제(`/api/applications`) |
| M-02 | 화면에서 공고 업데이트 실행(`/api/admin/updates`) |
| M-05 | 입수 시점 검증 보고와 승인(`/api/admin/ingest`) |
| M-06 | 감사 로그 조회, 관리자 허용 목록 편집 |
| O-01, O-02 | 비용 집계(`/api/admin/metrics`), 평가 결과 조회(`/api/admin/evals`) |
| N-01, E-01의 `type=BID` | 입찰공고 목록과 판정 |

## 12. 결정 항목의 지금 상태

v0.1에서 팀 결정이 필요하다고 적은 항목이다. 코드에 들어간 상태를 적었으며, 팀이 확정했다는 뜻은 아니다.

| 번호 | 항목 | 지금 코드 |
|---|---|---|
| API-1 | 버전 경로 | `/api` |
| API-2 | 판정 결과 보관 | 같은 조건이면 같은 ID, 서버 메모리에 30분 |
| API-3 | SSE 출력 단위 | 출력 가드를 통과한 문장 단위 |
| API-4 | 판정과 경로의 저장소 분담 | 판정은 서버의 규칙 평가기, 그림용 경로는 Neo4j |
| API-5, API-11 | 면허·물품분류 코드표 | 입찰공고를 다루지 않아 쓰지 않는다 |
| API-6 | 업력 입력 | 사업 개시일과 연수를 모두 받는다 |
| API-7 | 공고의 기관 연락처 | 가리지 않는다 |
| API-8 | 운영자 공고 수동 업로드 | 없음 |
| API-9 | 구간 코드 경계 | v0.1 제안값을 임시로 쓴다 |
| API-10 | RAGAS 판정 모델 | API 범위 밖이다. 평가 문서에서 다룬다 |

## 13. 변경 이력

| 일자 | 버전 | 내용 |
|---|---|---|
| 2026-11-25 | v0.1 | 화면설계서 v3.5를 기준으로 구현 전 초안 작성 |
| 2026-11-25 | v0.1.1 | 입력 형식, 신청 문서 순서, `evaluation_id` 규칙, 선택 동의, 상태 배지 분리 반영 |
| 2026-11-25 | v0.1.2 | 공고별 답변을 공통 조건에서 분리 |
| 2026-12-01 | v0.1.x | 공고 검색, 비슷한 공고, 지역 검색 필터 구현 반영 |
| 2026-12-02 | v0.1.x | 관리자 모니터링(O-03) 추가 |
| 2026-12-23 | v0.2 | 지금 서버에 맞춰 전체 갱신. 경로·필드·오류 형식을 코드 기준으로 고치고, 새 API 번호(N-04b 유지, A-03, A-04, AL-02, G-01, S-02, D-03b, D-06, D-07)를 넣고, 만들지 않은 API를 11.2로 옮김 |

## 부록. 그 밖의 구조

앞 장의 표에서 형식 칸에 영문 이름으로 나오지만 따로 표를 두지 않은 구조다.

| 구조 | 필드 |
|---|---|
| `AppliedFix` | `action` (문자열): 한 일<br>`field_id` (문자열): 양식 칸 ID<br>`reason` (문자열): 사유 |
| `ChatStats` | `by_outcome` (객체): 결과별 상담 수<br>`by_reason` (객체): 사유별 상담 수<br>`notice_qa` (NoticeQaStats): 공고 질의 집계<br>`total` (정수): 상담 수 |
| `CheckEvidence` | `text` (문자열): 본문 글 |
| `CheckRequired` | `label` (문자열): 화면에 보일 이름 |
| `ConceptPath` | `attribute` (문자열): 조건 종류(지역, 업력 등)<br>`cond_id` (문자열): 조건 ID<br>`hops` (정수): 거친 단계 수<br>`nodes` (문자열 목록): 거친 개념 목록 |
| `ConfiguredStores` | `llm` (참·거짓): 모델 설정이 있는지<br>`neo4j` (참·거짓): 그래프 DB 설정이 있는지<br>`supabase` (참·거짓): Supabase 설정이 있는지 |
| `DataFreshness` | `loaded` (참·거짓): 판정 엔진이 올라왔는지<br>`notices` (객체 (null 가능)): 상태별 공고 수. 엔진이 없으면 null<br>`snapshot` (문자열 (null 가능)): 정리층 스냅샷 날짜(YYYYMMDD)<br>`sources` (SourceAge 목록): 출처별 데이터 나이<br>`stale` (참·거짓): 갱신이 늦었는지<br>`stale_hours` (숫자 (null 가능)): 수집 지연 한도. 꺼져 있으면 null |
| `DraftCheck` | `code` (코드: REQUIRED_BLANK, CONFIRM_CHOICE, UNSUPPORTED_NUMBER, ASSERTIVE): 점검 종류<br>`field_id` (문자열): 양식 칸 ID<br>`message` (문자열): 점검 안내 글 |
| `DraftCounts` | `AUTO` (정수): 규칙으로 채운 칸 수<br>`BLANK` (정수): 빈칸 수<br>`EXAMPLE` (정수): 작성 예시를 넣은 칸 수<br>`MANUAL` (정수): 사용자가 직접 쓸 칸 수 |
| `DraftExample` | `filled` (정수): 예시를 넣은 칸 수<br>`status` (코드: NOT_RUN, NONE, OK, UNAVAILABLE): 작성 예시 단계의 결과 |
| `DraftReview` | `applied` (AppliedFix 목록): 적용한 것<br>`rejected` (RejectedFix 목록): 거절한 것<br>`status` (코드: NOT_RUN, OK, UNAVAILABLE): 모델 교정 단계의 결과 |
| `ErrorReport` | `admin_note` (문자열 (null 가능)): 관리자 메모<br>`created_at` (문자열): 만든 시각<br>`evaluation_id` (문자열 (null 가능)): 판정 번호. 같은 조건의 판정 결과를 다시 볼 때 쓴다<br>`handled_at` (문자열 (null 가능)): 처리한 시각<br>`handled_by` (문자열 (null 가능)): 처리한 관리자<br>`history` (ReportHistory 목록 (null 가능)): 최근 20번<br>`kind` (코드: REQ_PARSE, SOURCE_MISSING, VERDICT_WRONG, OTHER): 종류<br>`message` (문자열): 내용<br>`notice_id` (문자열): 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345)<br>`reason_codes` (문자열 목록): 사유 코드<br>`report_id` (문자열): 제보 번호<br>`status` (코드: NEW, IN_REVIEW, RESOLVED, DISMISSED): 상태<br>`user_id` (문자열 (null 가능)): 탈퇴했거나 개발용 사용자면 null일 수 있다 |
| `EvaluatedCondition` | `attribute` (문자열): 조건 종류(지역, 업력 등)<br>`cond_id` (문자열): 조건 ID<br>`reason` (문자열): 사유<br>`result` (코드: SATISFIED, UNSATISFIED, UNKNOWN): 결과<br>`strength` (문자열 (null 가능)): 조건의 세기. hard는 필수, soft는 우대다 |
| `ExtraField` | `after` (문자열 (null 가능)): 바로 앞 칸 id. 맨 앞이면 null<br>`can_example` (참·거짓): 작성 예시를 만들 수 있는지<br>`extra` (고정값: true): 사용자가 더한 칸이라는 표시<br>`id` (문자열): ID<br>`kind` (고정값: "short"): 종류<br>`label` (문자열): 화면에 보일 이름 |
| `FieldHistory` | `action` (문자열): 한 일<br>`before` (문자열): 고치기 전 글<br>`by` (고정값: "review"): 고친 단계<br>`reason` (문자열): 사유 |
| `FieldSource` | `basis` (문자열 (null 가능)): review: 고른 까닭<br>`field` (문자열 (null 가능)): profile: 프로필 필드 이름<br>`key` (문자열 (null 가능)): company_facts: 사용자가 준 항목 이름<br>`type` (코드: profile, company_facts, review, polish, example): 값이 나온 곳<br>`via` (문자열 (null 가능)): company_facts: 검토 모델이 옮겼으면 review |
| `GrafanaLinks` | `dashboard_url` (문자열 (null 가능)): 대시보드 주소<br>`embed_url` (문자열 (null 가능)): 화면에 넣는 주소 |
| `GraphBoostStatus` | `index` (문자열): 색인 출처: neo4j / file<br>`weight` (정수 또는 숫자): 그래프 신호의 가중치 |
| `GraphEdge` | `article_ref` (아무 값): 법령 조문<br>`basis` (아무 값): 근거 종류<br>`evidence` (아무 값): 근거 원문<br>`from` (문자열): 시작 노드 id<br>`highlight` (참·거짓 (null 가능)): 사용자 지역 → 조건 지역 경로면 true<br>`source` (아무 값): 출처<br>`source_field` (아무 값): 근거가 나온 원본 필드<br>`to` (문자열): 끝 노드 id<br>`type` (문자열): HAS_REQUIREMENT, HAS_CONDITION, ABOUT, WITHIN, MEMBER_OF, IS_A, DEFINED_BY, CITES_LAW, PART_OF |
| `GraphNode` | `article_no` (문자열 (null 가능)): LawArticle·LawAppendix<br>`article_title` (문자열 (null 가능)): LawArticle·LawAppendix<br>`attribute` (문자열 (null 가능)): Condition<br>`broken` (참·거짓 (null 가능)): 사용자 지역에서 닿지 않는 조건 지역이면 true. 아니면 필드가 없다<br>`detail_url` (문자열 (null 가능)): Notice<br>`fetched_at` (문자열 (null 가능)): Notice<br>`id` (문자열): ID<br>`kind` (문자열): Notice, Requirement, Condition, Concept, Definition, LawArticle, LawAppendix, ExternalLaw<br>`label` (문자열): 화면에 보일 이름<br>`logic` (문자열 (null 가능)): Requirement: AND / OR<br>`logic_basis` (문자열 (null 가능)): Requirement<br>`needs_review` (참·거짓 (null 가능)): Definition<br>`operator` (문자열 (null 가능)): Condition<br>`reviewed` (참·거짓 (null 가능)): Condition<br>`scheme` (문자열 (null 가능)): Concept: region 등. 정의가 붙은 상위 개념에는 없다<br>`source_url` (문자열 (null 가능)): ExternalLaw<br>`user` (참·거짓 (null 가능)): 사용자 지역이면 true. 아니면 필드가 없다<br>`value` (아무 값): Condition: 조건 값(숫자·글자·목록·객체) |
| `HistoryTurn` | `role` (코드: user, assistant): 말한 쪽. 사용자 또는 도우미다<br>`text` (문자열): 메시지 본문. 500자를 넘으면 자른다 |
| `LangfuseStatus` | `capture_content` (참·거짓 (null 가능)): 본문을 기록하는지<br>`daily_cap` (정수 (null 가능)): 하루 한도<br>`day_units` (정수 (null 가능)): 오늘 쓴 양<br>`dropped` (정수 (null 가능)): 상한에 걸려 보내지 않은 수<br>`enabled` (참·거짓): 켰는지<br>`errors` (정수 (null 가능)): 기록 실패 수<br>`host` (문자열 (null 가능)): 꺼져 있으면 null<br>`month_units` (정수 (null 가능)): 이번 달 쓴 양<br>`monthly_cap` (정수 (null 가능)): 한 달 한도<br>`sample_rate` (정수 또는 숫자 (null 가능)): 기록하는 비율<br>`usage_checked_at` (문자열 (null 가능)): 사용량을 확인한 시각<br>`usage_error` (문자열 (null 가능)): 사용량 확인 오류 |
| `LastRun` | `changed` (정수 (null 가능)): 바뀐 공고 수<br>`failed` (정수 (null 가능)): 실패 수<br>`fetched` (정수 (null 가능)): 받은 공고 수<br>`new` (정수 (null 가능)): 수집 기록(ingest_runs)이 없으면 null(changed·failed도 같다)<br>`run_id` (문자열 (null 가능)): 수집 실행 번호<br>`status` (문자열 (null 가능)): 상태 |
| `LlmSummary` | `breakers` (객체): 모델별 차단기 상태<br>`error` (문자열 (null 가능)): 요약에 실패했을 때만 있다(예외 종류)<br>`loaded` (참·거짓): 모델 연결을 읽었는지<br>`open_breakers` (문자열 목록 (null 가능)): loaded=true일 때만 있다<br>`providers` (문자열 목록): 모델 제공자<br>`roles` (객체): 역할별 모델 순서 |
| `NoticeQaStats` | `no_evidence` (정수): 근거를 찾지 못한 수<br>`no_evidence_rate` (숫자 (null 가능)): 근거를 찾지 못한 비율<br>`total` (정수): 공고 질의 수 |
| `Observability` | `gpu_running` (null): 아직 연결하지 않아 늘 null<br>`langfuse` (LangfuseStatus): Langfuse 상태<br>`langfuse_url` (문자열 (null 가능)): Langfuse 주소 |
| `ParsedField` | `columns` (문자열 목록 (null 가능)): 표 칸의 열 이름<br>`group` (문자열 (null 가능)): 묶음 제목<br>`hint` (문자열 (null 가능)): 양식에 적힌 작성 안내<br>`id` (문자열): ID<br>`kind` (문자열 (null 가능)): short, choice, narrative, table<br>`label` (문자열): 화면에 보일 이름<br>`options` (문자열 목록 (null 가능)): 보기 칸의 보기<br>`required` (참·거짓): 필수 칸 (기본 false)<br>`rows` (문자열 목록 (null 가능)): 표 칸의 행 이름<br>`section` (문자열 (null 가능)): 양식 안의 구역 제목<br>`unit` (문자열 (null 가능)): 단위 |
| `ParsedForm` | `document_type` (코드: APPLICATION, BUSINESS_PLAN): 문서 종류. 신청서 또는 사업계획서다<br>`fields` (ParsedField 목록): 칸 목록<br>`fields_detected` (정수): 찾은 칸 수<br>`file_name` (문자열): 파일 이름<br>`form_id` (문자열): UPLOAD:<파일 해시 12자>:p<서식 번호><br>`format` (문자열): 파일 형식<br>`name` (문자열): 이름<br>`notice_id` (문자열): 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345)<br>`required_docs` (문자열 목록): 공고가 요구하는 서류<br>`source` (고정값: "USER_UPLOAD"): 출처 |
| `PathCombineStep` | `reason_codes` (문자열 목록): 사유 코드<br>`requirements` (객체 목록): NoticeVerdict.requirements와 같다<br>`rule` (문자열): 판정을 합친 규칙<br>`step` (고정값: "COMBINE"): 단계 이름<br>`verdict` (코드: ELIGIBLE, NOT_ELIGIBLE, NEEDS_CHECK): 판정. 신청 가능, 신청 불가, 확인 필요 중 하나다 |
| `PathConceptStep` | `paths` (ConceptPath 목록): 개념 경로<br>`step` (고정값: "CONCEPT"): 단계 이름 |
| `PathDefinitionStep` | `broken` (문자열 목록): 정의 연결이 끊긴 조건 ID<br>`chain_status` (코드: BROKEN, GRAPH, NOT_NEEDED): 정의와 법령 연결 상태<br>`graph_url` (문자열): 시각화용 노드·간선을 주는 경로(GET /api/graph/path)<br>`step` (고정값: "DEFINITION_LAW"): 단계 이름 |
| `PathEvaluateStep` | `conditions` (EvaluatedCondition 목록): 조건별 결과<br>`step` (고정값: "EVALUATE"): 단계 이름 |
| `PathInput` | `field` (문자열): 항목 이름<br>`value` (아무 값): 값 |
| `PathInputStep` | `items` (PathInput 목록): 목록<br>`step` (고정값: "INPUT"): 단계 이름 |
| `PeriodStatus` | `closed` (정수): 마감한 공고 수<br>`open_no_date` (정수): 마감일이 없는 모집 중 공고 수<br>`open_with_deadline` (정수): 마감일이 있는 모집 중 공고 수<br>`other` (정수): 그 밖의 공고 수 |
| `ProcessInfo` | `started_at` (숫자): 유닉스 초<br>`uptime_seconds` (숫자): 서버가 켜진 뒤 지난 시간(초) |
| `QueueStatus` | `reprocess_by_status` (객체 (null 가능)): 상태별 재처리 건수<br>`reprocess_pending` (정수 (null 가능)): 재처리 대기 건수<br>`review_done` (정수 (null 가능)): 검수 완료 건수<br>`review_pending` (정수 (null 가능)): 검수 대기 건수<br>`review_total` (정수 (null 가능)): 검수 큐 전체 건수<br>`unparsed` (정수): 본문 요건을 검수하지 않은 공고 수 |
| `RegionConcept` | `full_name` (문자열 (null 가능)): source=local이면 null(level·parent도 같다)<br>`id` (문자열): 지역 개념 ID(예: REGION:1100000000)<br>`level` (아무 값): 그래프에 적힌 행정 단계<br>`name` (문자열 (null 가능)): 이름<br>`parent` (문자열 (null 가능)): 상위 지역 ID |
| `RejectedFix` | `action` (문자열): 한 일<br>`field_id` (문자열): 양식 칸 ID<br>`why` (문자열): 거절한 이유 |
| `RejectedReview` | `errors` (문자열 목록): 오류 목록<br>`notice_id` (문자열): 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345) |
| `ReportHistory` | `at` (문자열): 바꾼 시각<br>`by` (문자열): 처리한 관리자 ID<br>`from` (문자열): 바꾸기 전 상태<br>`to` (문자열): 바꾼 상태 |
| `ReprocessTarget` | `file` (문자열 (null 가능)): 실패 기록 파일<br>`notice_id` (문자열 (null 가능)): 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345)<br>`run` (문자열 (null 가능)): 실패한 수집 실행<br>`status` (문자열 (null 가능)): 상태 |
| `RequestTotals` | `error_rate` (숫자 (null 가능)): 5xx 비율(0~1)<br>`errors_4xx` (정수): 요청 오류(4xx) 수<br>`errors_5xx` (정수): 서버 오류(5xx) 수<br>`p50_ms` (숫자 (null 가능)): 응답 시간 중간값(ms)<br>`p95_ms` (숫자 (null 가능)): 응답 시간 95번째 백분위(ms)<br>`total` (정수): 요청 수 |
| `ReviewField` | `evaluated` (참·거짓): 판정 규칙이 있는지. 없으면 늘 확인 필요가 된다<br>`field` (문자열): 항목 이름<br>`kind` (코드: number, labels, text): 종류<br>`label` (문자열): 화면에 보일 이름<br>`unit` (문자열 (null 가능)): 단위 |
| `ReviewRow` | `adjudication_status` (문자열 (null 가능)): 검수 상태<br>`deadline` (문자열 (null 가능)): 신청 마감일<br>`detail_url` (문자열 (null 가능)): 공고 원문 주소<br>`gold_conditions` (객체 목록): 검수자가 정한 조건<br>`gold_logic_roots` (객체 목록): 조건 사이 AND·OR 묶음<br>`is_open` (참·거짓 (null 가능)): 모집 중인지<br>`notice_id` (문자열): 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345)<br>`prefill_candidates` (객체 목록 (null 가능)): 규칙·모델이 뽑은 조건 후보. 추출 방법에 따라 키가 다르다<br>`review_comment` (문자열 (null 가능)): 검수 메모<br>`review_status` (문자열 (null 가능)): UNREVIEWED, NEEDS_REVIEW, VERIFIED<br>`reviewed_at` (문자열 (null 가능)): 검수한 시각<br>`reviewer` (문자열 (null 가능)): 검수한 사람<br>`segments` (객체 목록 (null 가능)): 원문 구역<br>`source_field` (문자열 (null 가능)): 근거가 나온 원본 필드<br>`source_hash` (문자열 (null 가능)): 원문 확인 값(해시)<br>`source_system` (문자열 (null 가능)): 수집한 출처<br>`source_text` (문자열 (null 가능)): 조건 근거 위치의 기준이 되는 원문<br>`stale_source` (참·거짓 (null 가능)): 검수 뒤 원문이 바뀌었는지<br>`title` (문자열 (null 가능)): 제목<br>`whole_notice_conditions_complete` (참·거짓 (null 가능)): 공고 전체의 조건을 다 옮겼는지 |
| `ReviewSummary` | `adjudication_status` (문자열 (null 가능)): 검수 상태<br>`auto_tier` (문자열 (null 가능)): 자동 분류: RED, YELLOW, GREEN<br>`d_day` (정수 (null 가능)): 마감까지 남은 날<br>`deadline` (문자열 (null 가능)): 신청 마감일<br>`fetched_at` (문자열 (null 가능)): 수집한 시각<br>`is_open` (참·거짓): 모집 중인지<br>`n_conditions` (정수): 옮긴 조건 수<br>`n_prefill` (정수): 사전 채움 후보 수<br>`notice_id` (문자열): 공고 ID. 출처와 번호를 이은 값이다(예: BIZINFO:PBLN_000000000012345)<br>`priority_rank` (정수 (null 가능)): 검수 우선순위<br>`priority_reasons` (문자열 목록 (null 가능)): 우선순위의 이유<br>`review_status` (문자열 (null 가능)): UNREVIEWED, NEEDS_REVIEW, VERIFIED<br>`reviewed_at` (문자열 (null 가능)): 검수한 시각<br>`reviewer` (문자열 (null 가능)): 검수한 사람<br>`service_rank` (정수): sort=priority 순위(1부터)<br>`source_system` (문자열 (null 가능)): 수집한 출처<br>`stale_source` (참·거짓 (null 가능)): 검수 뒤 원문이 바뀌었는지<br>`title` (문자열 (null 가능)): 제목<br>`view_count` (정수 (null 가능)): 조회 수 |
| `RouteStats` | `avg_ms` (숫자 (null 가능)): 평균 응답 시간(ms)<br>`errors_4xx` (정수): 요청 오류(4xx) 수<br>`errors_5xx` (정수): 서버 오류(5xx) 수<br>`method` (문자열): HTTP 메서드<br>`p50_ms` (숫자 (null 가능)): 응답 시간 중간값(ms)<br>`p95_ms` (숫자 (null 가능)): 응답 시간 95번째 백분위(ms)<br>`requests` (정수): 요청 수<br>`route` (문자열): 경로 |
| `RrfWeights` | `k` (정수 또는 숫자): RRF 상수<br>`w_bm25` (정수 또는 숫자): 낱말 검색 가중치<br>`w_dense` (정수 또는 숫자): 의미 검색 가중치 |
| `SavedCondition` | `id` (문자열): ID<br>`kind` (문자열 (null 가능)): 종류<br>`name` (문자열 (null 가능)): 이름 |
| `SkippedField` | `field_id` (문자열): 양식 칸 ID<br>`label` (문자열): 화면에 보일 이름<br>`reason` (문자열): 채우지 못한 이유 |
| `SourceAge` | `age_hours` (숫자): 데이터 나이(시간)<br>`source` (문자열): 출처<br>`stale` (참·거짓): 갱신이 늦었는지 |
| `SourceStatus` | `in_service` (참·거짓): 서비스에 쓰는지<br>`last_run` (LastRun (null 가능)): 마지막 수집<br>`last_success_at` (문자열 (null 가능)): 마지막 성공 시각<br>`source` (코드: BIZINFO, KSTARTUP, SMES24, G2B): 출처<br>`stale` (참·거짓): 갱신이 늦었는지 |
| `SourceTerms` | `name` (문자열): 이름<br>`source` (문자열): 출처<br>`terms_url` (문자열): 이용 조건 주소 |
| `UploadedField` | `columns` (문자열 목록 (null 가능)): 열 이름 (최대 20개)<br>`group` (문자열 (null 가능)): 칸 묶음 (최대 120자)<br>`hint` (문자열 (null 가능)): 작성 안내 (최대 400자)<br>`id` (문자열): ID (최대 20자)<br>`kind` (코드: short, choice, narrative, table): 종류 (기본 "short")<br>`label` (문자열): 화면에 보일 이름 (최대 120자)<br>`options` (문자열 목록 (null 가능)): 고를 수 있는 값 (최대 20개)<br>`required` (참·거짓): 필수 칸인지 (기본 false)<br>`rows` (문자열 목록 (null 가능)): 행 이름 (최대 30개)<br>`section` (문자열 (null 가능)): 원문 구역 (최대 120자)<br>`unit` (문자열 (null 가능)): 단위 (최대 20자) |
| `UploadedForm` | `document_type` (코드: APPLICATION, BUSINESS_PLAN): 문서 종류. 신청서 또는 사업계획서다<br>`fields` (UploadedField 목록): 칸 목록 (최대 300개)<br>`form_id` (문자열): 양식 ID<br>`name` (문자열): 이름 (최대 200자) |
