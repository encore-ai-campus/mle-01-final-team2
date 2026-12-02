# 보안 점검 보고서 v0.1 (서버·통신 경로)

- 점검일: 2026-12-02 / 브랜치: `fix/security-audit`
- 대상: FastAPI API(`api/`), 에이전트(`agent/` 중 가드·text2cypher·관측), Next.js 웹(`web/`, 특히 `web/app/api/**` 중계와 `web/lib/upstream.ts`), Supabase 마이그레이션(`supabase/`), 배포(`deploy/aws/`, `api/Dockerfile`, `.github/workflows/`)
- 실제 Supabase·AWS·Vercel 설정은 바꾸지 않았다. 새 마이그레이션은 리드가 적용한다.
- 정책을 새로 정한 곳은 "사용자 결정(2026-12-02, 팀 검토 전)"으로 적었다.

## 1. 범위와 방법

| 영역 | 본 것 |
|---|---|
| 인증·인가 | JWT 검증(`api/dependencies/auth.py`: 알고리즘 허용 목록, 발급자·대상·만료, JWKS), 개발용 가짜 로그인 조건, 관리자 라우트마다 `require_admin`이 붙었는지, 새 사용자 라우트(`alerts.py`·`me.py`)의 사용자 ID 거르기(IDOR) |
| 웹 중계 | 헤더 전달, `[id]` 경로 조각으로 다른 API 경로에 닿는지(경로 탈출), 쿠키·토큰 처리, CSRF, 클라이언트 번들의 비밀값(`NEXT_PUBLIC_*`), 보안 헤더 |
| API | CORS, 오류 응답 누출, 입력 크기·길이 제한, 요청 수 제한, `/metrics` 토큰, PostgREST 필터 조립, 사용자 입력으로 만드는 파일 경로, Cypher 조립, 지시 주입 가드, 모델 출력의 HTML 렌더링 |
| 로그 | 토큰·이메일·질문 원문이 로그·외부 관측(Langfuse)에 남는지 |
| 배포 | Caddy(TLS·헤더·중계 범위), compose(열린 포트·권한), Dockerfile(비루트), GitHub Actions(권한·`pull_request_target`·`run:`에 들어가는 값) |
| Supabase | 보안 점검기(advisor)가 알린 SECURITY DEFINER 함수 실행 권한, RLS 정책이 그 함수를 쓰는지 |
| 의존성 | `npm audit --omit=dev`(web). 메이저 버전은 올리지 않고 보고만 |

방법: 코드 읽기(grep으로 위험 패턴: `dangerouslySetInnerHTML`, f-string 쿼리, `decodeURIComponent`, `NEXT_PUBLIC`, `eq.` 필터 조립 등), 고친 곳마다 단위 시험(`tests/test_security_hardening.py`), SQL은 로컬 Postgres(`bash supabase/tests/run_local.sh`), Caddyfile은 `caddy validate`, 웹은 `tsc --noEmit`·`npm run build`.

## 2. 통신 구조와 구간별 인증

```
[브라우저]
   │  ① HTTPS. Supabase 액세스 토큰(JWT)을 Authorization: Bearer로 붙인다(토큰은 supabase-js가 localStorage에 둔다).
   │     쿠키 인증 없음 → CSRF 대상 아님. 브라우저는 Python API 주소를 모른다.
   │  ①' 로그인 자체는 브라우저 → Supabase Auth(publishable 키, /api/auth/config에서 받음)
   ▼
[Vercel: Next.js Route Handler  web/app/api/**]
   │  ② HTTPS(API_BASE_URL). Authorization 헤더만 그대로 넘긴다(쿠키·다른 헤더는 버림).
   │     경로 ID는 pathId()로 모양 검사(이번 수정). 로컬 개발에서만 x-dev-role.
   ▼
[AWS EC2: Caddy(TLS 종단, 443) → api:8000 FastAPI]
   │  Caddy: HSTS·nosniff·CSP·본문 1MB 상한, /metrics* 밖에서 404
   │  FastAPI: JWT 검증(ES256 JWKS / 예전 HS256 비밀), 관리자 = 서버 허용 목록(ADMIN_EMAILS·ADMIN_USER_IDS)
   ├─③ Supabase PostgREST(HTTPS): 서비스 키(SUPABASE_SECRET_KEY, RLS 건너뜀) → 라우터가 user_id로 직접 거른다
   ├─④ Supabase Auth JWKS(HTTPS): apikey 헤더(publishable)로 서명 키 조회, 10분 캐시
   ├─⑤ Neo4j Aura(neo4j+s, TLS): 계정·비밀번호, READ_ACCESS 세션
   ├─⑥ OpenAI API / RunPod vLLM(HTTPS): API 키(Bearer)
   └─⑦ Langfuse(HTTPS, 선택): 공개·비밀 키. 기본은 메타데이터만(질문 원문 안 보냄)
[GitHub Actions] → AWS: OIDC로 배포 역할을 잠깐 맡음(장기 키 없음) → ECR push → SSM Run Command
```

## 3. 발견 사항

심각도: High(바로 악용 가능·영향 큼) / Medium / Low / Info(문제 아님 또는 참고). 위치의 줄 번호는 점검 시작 시점(`1221fd8`) 기준.

| ID | 심각도 | 위치 | 설명 | 조치 | 검증 |
|---|---|---|---|---|---|
| W-1 | Medium | `web/app/api/notices/[id]/route.ts:7` 외 6곳(`notices/[id]/related`, `notices/[id]/reports`, `eligibility/[id]`, `me/saved-notices/[id]`, `admin/reviews/[id]`, `admin/reports/[id]`) | `encodeURIComponent(decodeURIComponent(id))`는 `.`·`..`를 그대로 둔다. `/api/notices/%2E%2E`가 API의 `/api/`로, `eligibility/..`가 `POST /api/`로 정규화돼 중계 경로 밖 API를 부를 수 있다. 잘못된 `%` 인코딩은 `URIError`로 500 | 수정함: `web/lib/upstream.ts` `pathId()`(디코딩 실패·공고 ID 모양 밖이면 400 `INVALID_ID`, 첫 글자 점 금지). 7개 중계 모두 적용 | `tsc`·`build` 통과, 정규식이 API(`alerts.NOTICE_ID`)와 같은지 시험(`WebProxyIdTest`), 실제 공고 ID 5,259건 모두 통과 확인 |
| A-1 | Medium | `api/main.py:41-44` | 요청 본문 상한이 없다. FastAPI는 로그인 의존성보다 먼저 본문을 읽으므로 로그인 없이 큰 본문으로 메모리를 채울 수 있다(Caddy에도 상한 없음) | 수정함: `api/core/security.py` `BodyLimitMiddleware`(Content-Length·chunked 모두, 413). `APP_MAX_BODY_BYTES` 기본 1MB. Caddy `request_body max_size 1MB`. 사용자 결정(2026-12-02, 팀 검토 전) | `BodyLimitTest` 4개, `caddy validate` |
| A-2 | Medium | `api/routers/chat.py:33` | 챗봇은 지시 주입 반복만 막는다. 가입하면 누구나 로그인되므로 한 계정이 `/api/chat`을 계속 불러 OpenAI 비용을 쓸 수 있다 | 수정함: `RequestLimiter`(사용자별 1분 10번·하루 200번, 429 `RATE_LIMITED`). `APP_CHAT_LIMIT_PER_MIN`·`APP_CHAT_LIMIT_PER_DAY`, 0이면 끔. 사용자 결정(2026-12-02, 팀 검토 전) | `ChatLimiterTest` 3개 |
| S-1 | Medium | `supabase/migrations/20261129000000_system_tables.sql:23,35`, 실제 DB의 `public.rls_auto_enable()` | SECURITY DEFINER 함수를 anon·authenticated가 RPC(`/rest/v1/rpc/…`)로 실행할 수 있다(advisor 경고) | 수정함(적용은 리드): `supabase/migrations/20261203000000_security_hardening.sql`. 세 함수의 EXECUTE를 PUBLIC·anon·authenticated에서 거두고 service_role만 남김. 이름으로 찾아 인자 모양과 관계없이, 없는 함수(`rls_auto_enable`)는 건너뜀. RLS 정책은 `is_admin()`을 쓰지 않음을 확인(관리자 확인은 API 허용 목록). 사용자 결정(2026-12-02, 팀 검토 전) | `run_local.sh` 통과: 세 함수 모두 anon·authenticated 실행 불가·service_role 가능, 권한 회수 뒤에도 가입 트리거 동작, `is_admin()`은 서비스 키로 확인 |
| A-3 | Medium | `api/dependencies/auth.py:79`, `api/core/config.py:84` | 관리자 허용 목록을 이메일로도 본다. Supabase에서 이메일 확인(Confirm email)이 꺼져 있으면, 관리자 주소로 아직 가입하지 않은 경우 남이 그 주소로 가입해 관리자가 될 수 있다 | 권고: 운영은 `ADMIN_USER_IDS`(uuid)로 두고 `ADMIN_EMAILS`는 비우거나, 대시보드에서 Confirm email을 켠다(사람 확인 필요) | 코드 변경 없음 |
| A-4 | Low | `api/routers/health.py:25` | 로그인 없는 `/health/llm`이 부를 때마다 OpenAI·vLLM `/v1/models`를 부른다(밖에서 계속 부르면 요청을 퍼뜨림) | 수정함: 결과를 30초 기억 | `HealthLlmCacheTest` |
| A-5 | Low | `api/main.py:41` | 배포에서도 `/docs`·`/redoc`·`/openapi.json`이 열려 전체 엔드포인트·스키마가 보인다 | 수정함: `APP_ENV=local`에서만 연다 | `DocsTest` |
| D-1 | Low | `deploy/aws/Caddyfile:5,9-13` | `/metrics`만 정확히 막아 `/metrics/`는 API로 간다(API가 토큰으로 다시 막음). API 응답에 CSP·frame·referrer 헤더 없음 | 수정함: `respond /metrics* 404`, `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` | `caddy validate`(caddy 2.8.4) |
| W-2 | Low | `web/next.config.ts:4` | 웹에 보안 헤더가 없다(클릭재킹 방지·nosniff·referrer) | 수정함: CSP(`frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'; frame-src 'self' https://*.grafana.net`, 운영 모니터링 화면의 Grafana 틀 허용), `X-Frame-Options`, `nosniff`, `Referrer-Policy`, HSTS, `Permissions-Policy`, `X-Powered-By` 끔. script-src는 권고(R-6). 사용자 결정(2026-12-02, 팀 검토 전) | `npm run build` 통과 |
| W-3 | Low | `web/components/ChatResult.tsx:194,224,332,354`, `NoticeDetail.tsx:323,331`, `app/page.tsx:396`, `app/notices/page.tsx:252`, `app/eligibility/page.tsx:301`, `app/admin/reviews/[id]/page.tsx:277` | 수집 데이터·답변에서 온 `detail_url`·`apply_url`·`law_url`을 그대로 `href`에 넣는다. React 19가 `javascript:`를 막지만 다른 스킴은 지나간다 | 수정함: `safeUrl()`(http·https만, 아니면 링크 없음) | `tsc`·`build` |
| W-4 | Low | `web/lib/upstream.ts:51` | `DEV_ADMIN=1`이 배포 환경변수에 잘못 들어가면 `x-dev-role: admin`을 붙인다(API가 `APP_ENV=local`에서만 보므로 지금은 무해) | 수정함: `NODE_ENV=production`이면 붙이지 않음 | `build` |
| L-1 | Low | `api/routers/chat.py:43`, `api/routers/eligibility.py:35`, `agent/observability.py:163` | `LANGFUSE_CAPTURE_CONTENT=1`이면 질문 원문이 외부 관측 서비스로 간다(기본은 꺼짐) | 수정함: 배포 점검(`deploy_check`)에서 prod면 ERROR | `DeployCheckTest` |
| A-6 | Low | `api/routers/reviews.py:103-104` | 관리자 목록의 `q`·`source`·`status`에 길이 제한 없음 | 수정함: 100·20·20자 | `ReviewQueryLengthTest` |
| G-1 | Low | `.github/workflows/images.yml:23-29` | PR 코드를 빌드하는 작업이 워크플로 전체 `packages: write`를 받고, checkout이 토큰을 `.git`에 남긴다(같은 저장소 PR만 해당, 포크 PR은 읽기 전용 토큰) | 수정함: `persist-credentials: false`. 권고: push 작업을 따로 떼어 그 작업에만 `packages: write`(R-8) | 문법만 확인 |
| P-1 | Low | `web/package.json` (next 15.5.29) | `npm audit --omit=dev`: postcss ≤8.5.22(next가 끌어옴, high·moderate 4건, 빌드 시점 CSS 처리), sharp ≤0.35.5-rc.1(libvips·libheif, high, 이미지 최적화 미사용). next 수정판은 16.x(메이저) | 권고: 메이저 올림 없이 보고만. `npm audit fix`(sharp)는 별도 PR로 시험 | 보고만 |
| A-7 | Info | `api/services/evaluations.py:22` | `evaluation_id`는 사용자에 묶이지 않은 결정적 해시(같은 조건이면 같은 ID). ID를 아는 다른 로그인 사용자가 그 조건의 검증표를 볼 수 있다. 조건 값은 범주형이고 식별 정보 컬럼이 없음 | 수용(설계 X-5 유지). 민감도가 오르면 사용자 ID를 해시에 넣는다 | — |
| A-8 | Info | `api/core/ratelimit.py` | 요청 수 제한은 프로세스 메모리라 재시작·여러 워커에서 따로 센다 | 수용(지금 단일 컨테이너·단일 워커) | — |
| A-9 | Info | `api/dependencies/auth.py` | 확인함: 허용 알고리즘(ES256·RS256·EdDSA, HS256은 비밀이 있을 때만), `alg=none` 거부, 발급자·대상·만료·sub 필수, 토큰의 role 주장은 무시, 개발용 가짜 사용자는 `APP_ENV=local`+`APP_DEV_AUTH`에서 토큰이 없을 때만. 거절 로그에 이메일 없음 | 문제 없음(기존 `tests/test_auth.py`) | — |
| A-10 | Info | `api/routers/admin.py`, `reviews.py`, `reports.py` | 확인함: 관리자 라우트 전부 `require_admin`(admin 2·reviews 5·reports 2) | 문제 없음 | — |
| A-11 | Info | `api/routers/alerts.py`, `api/repositories/*` | 확인함: 서비스 키 경로에서 모든 읽기·쓰기를 토큰의 uuid로 거름, 조건 ID는 자기 것인지 확인. PostgREST 필터 값은 uuid·공고 ID 정규식을 통과한 값만 `eq.`로 넣음(`or=`·`in.()` 조립 없음) | 문제 없음 | — |
| A-12 | Info | `api/repositories/graph.py`, `agent/rag/text2cypher.py` | 확인함: 고정 Cypher는 매개변수(`$u` 등)만, f-string은 상수 `MAX_HOPS`만. 모델이 만든 쿼리는 검사기(쓰기·프로시저·주석·다중문 금지, 길이·홉·LIMIT 상한) + READ_ACCESS 세션 + 서버 시간 제한 | 문제 없음 | 기존 `tests/test_text2cypher.py` |
| A-13 | Info | 사용자 입력 파일 경로 | 확인함: `run_id`는 정규식, `notice_ids`는 비교에만 씀, 저장소 경로는 고정. 경로 탈출 없음 | 문제 없음 | — |
| A-14 | Info | 오류 응답 | 확인함: 디버그 꺼짐(스택 없음), Supabase 오류는 상태·코드만, 챗봇 스트림 예외는 고정 문구. 웹 중계는 API의 JSON을 그대로 넘김(비밀값 없음) | 문제 없음 | — |
| W-5 | Info | `web/lib/auth.ts:25` | 토큰을 localStorage에 둔다(implicit flow). 쿠키를 안 쓰므로 CSRF는 해당 없지만 XSS가 나면 토큰을 읽힌다. `dangerouslySetInnerHTML`·마크다운 렌더러 없음, 모델 답변은 텍스트로만 그림 | 권고: PKCE 흐름으로 바꾸고 CSP script-src를 좁힌다(R-6) | grep 확인 |
| W-6 | Info | `web/` 전체 | `NEXT_PUBLIC_*` 사용 없음. Supabase 주소·publishable 키는 API가 내보내며 비밀·서비스 키는 거름(`me.py _public_key`) | 문제 없음 | — |
| D-2 | Info | `deploy/aws/docker-compose.yml`, `api/Dockerfile` | 확인함: 80·443만 밖으로, privileged 없음, API는 uid 10001 비루트, 파이프라인은 1000, data는 읽기 전용(reviews만 쓰기) | 문제 없음 | — |
| M-1 | Info | `origin/feat/admin-monitoring`(병합 전): `api/routers/monitoring.py`, `api/services/monitoring.py`, `web/app/api/admin/monitoring/route.ts`, `web/app/admin/monitoring/page.tsx` | 가볍게 확인함: 요약 API는 `require_admin`, 경로 매개변수 없음, Grafana 링크·iframe 주소는 서버 환경변수에서 http(s)만(`_safe_url`). 웹 CSP에 `frame-src 'self' https://*.grafana.net`을 넣어 iframe이 막히지 않게 함 | 문제 없음. 병합 뒤 다시 보기 | — |
| G-2 | Info | `.github/workflows/*.yml` | 확인함: `pull_request_target` 없음, 기본 권한 `contents: read`, 배포는 OIDC+environment(production). `run:`에 들어가는 값은 `github.sha`와 관리자만 바꾸는 `vars.*`뿐(PR 제목·브랜치 이름 같은 신뢰할 수 없는 값 없음) | 문제 없음 | — |

## 4. 고친 것(파일)

- API: `api/core/security.py`(새 파일, 본문 상한), `api/main.py`(본문 상한 설치, 배포에서 문서 끔), `api/core/ratelimit.py`(`RequestLimiter`), `api/core/config.py`(`APP_CHAT_LIMIT_PER_MIN`·`APP_CHAT_LIMIT_PER_DAY`·`APP_MAX_BODY_BYTES`), `api/routers/chat.py`(챗봇 요청 수 제한), `api/routers/health.py`(`/health/llm` 30초 캐시), `api/routers/reviews.py`(검색어 길이), `api/core/deploy_check.py`(Langfuse 원문 전송 경고)
- 웹: `web/lib/upstream.ts`(`pathId`·`badId`, DEV_ADMIN 배포 차단), `web/app/api/**/[id]/route.ts` 7개, `web/next.config.ts`(보안 헤더), `web/lib/labels.ts`(`safeUrl`)와 외부 링크 6개 파일
- 배포: `deploy/aws/Caddyfile`(본문 1MB, `/metrics*`, CSP·frame·referrer), `.github/workflows/images.yml`(`persist-credentials: false`), `.github/workflows/tools-tests.yml`(새 시험 등록)
- Supabase: `supabase/migrations/20261203000000_security_hardening.sql`(새 파일), `supabase/tests/10_rls_checks.sql`(함수 실행 권한·가입 트리거 점검, `is_admin()` 확인을 서비스 키로), `supabase/tests/00_supabase_stub.sql`(실제 DB에만 있는 `rls_auto_enable` 흉내)
- 시험: `tests/test_security_hardening.py`(12개)

새 환경변수(모두 기본값이 있어 넣지 않아도 된다): `APP_CHAT_LIMIT_PER_MIN`(10), `APP_CHAT_LIMIT_PER_DAY`(200), `APP_MAX_BODY_BYTES`(1048576).

## 5. 남은 일(사람이 해야 함)

| ID | 할 일 | 누가 |
|---|---|---|
| R-1 | `supabase/migrations/20261203000000_security_hardening.sql`을 실제 프로젝트에 적용하고 advisor를 다시 돌려 세 경고가 사라졌는지 확인 | 리드 |
| R-2 | Supabase Auth: Leaked password protection 켜기, Confirm email 켜기(A-3), 운영 관리자는 `ADMIN_USER_IDS`(uuid)로. **상태(2026-12-02, 사용자 결정·팀 검토 전)**: 운영 관리자는 `ADMIN_USER_IDS`로 지정 완료(가입자 1명, 이메일 미확인 0명). Leaked password protection은 Free 플랜에서 켤 수 없어 보류(advisor WARN 남음) — 로그인이 Google뿐이라 비밀번호를 쓰지 않으므로 위험은 낮다. 이메일 가입을 열거나 Pro로 올리면 그때 켠다 | Supabase 대시보드 |
| R-3 | `vector` 확장을 `public`에서 `extensions` 스키마로 옮기기(advisor 경고). `notice_chunks` 표를 만들기 전에 하는 편이 쉽다(`alter extension vector set schema extensions;` 뒤 검색 경로 확인) | DB 담당 |
| R-4 | 앞으로 만드는 public 함수가 기본으로 anon·authenticated에 열리지 않게 `alter default privileges in schema public revoke execute on functions from public, anon, authenticated;` 검토(RPC로 열 함수는 그때 grant) | DB 담당 |
| R-5 | 비밀값 회전 점검: 서비스 키·OpenAI 키·Neo4j 비밀번호·METRICS_TOKEN이 서버 `.env`와 GitHub Secrets에만 있는지, 공유 채팅·문서에 남지 않았는지. AWS 배포 역할 신뢰 정책이 `repo:<조직>/<저장소>:environment:production`으로 좁혀져 있는지, production 환경에 승인자 지정 | 리드(IAM·Secrets) |
| R-6 | 웹 CSP를 script-src(nonce)·connect-src(Supabase·자기 주소)까지 좁히고 Supabase 로그인을 PKCE 흐름으로 바꾸기(W-5) | 웹 담당 |
| R-7 | 의존성: next 16 이전 계획(postcss), `npm audit fix`로 sharp 올림 시험(P-1). 파이썬은 `pip-audit -r requirements.lock.txt`를 CI에 넣을지 검토(이번에는 돌리지 않음) | 웹·API 담당 |
| R-8 | `images.yml`을 빌드(PR, `contents: read`)와 올리기(수동, `packages: write`) 작업으로 나누기(G-1) | CI 담당 |
| R-9 | Vercel 프로젝트 환경변수에 `DEV_ADMIN`이 없는지, `API_BASE_URL`이 https인지 확인 | 웹 담당 |
| R-10 | 챗봇 요청 수 한도(1분 10·하루 200)와 본문 상한(1MB)을 팀이 확인 | 팀 |

## 6. 실행한 검증

- `python -m unittest discover -s tests`: 전체 통과(새 시험 12개 포함)
- `ruff check <tools-tests.yml 목록> --select F,E9`, `ruff check . --select E9`: 통과
- `bash supabase/tests/run_local.sh`: 마이그레이션 3개 두 번씩 실행 + RLS·권한 점검 `ALL RLS CHECKS PASSED`
- `npx tsc --noEmit`, `npm run build`(web): 통과
- `caddy validate`(caddy:2.8.4-alpine): `Valid configuration`
- `npm audit --omit=dev`(web): 3건(위 P-1), 고치지 않음
