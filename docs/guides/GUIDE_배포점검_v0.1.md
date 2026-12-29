# 배포 점검 안내 v0.1

작성 2026-11-28, AWS 순서 추가 2026-11-29. API는 AWS CPU 서버(Docker), 웹은 Vercel, LLM은 RunPod vLLM, 그래프는 Neo4j Aura, 로그인·사용자는 Supabase다(팀 결정).
이 문서는 배포 직전에 확인할 설정을 모은다. 실제 배포는 각 계정이 있어야 해서 아직 하지 않았다.

## 1. 자동 점검

```powershell
.venv\Scripts\python -m api.core.deploy_check --env prod --online
```

- 값은 출력하지 않고 있음·없음·모양만 본다. ERROR가 있으면 종료 코드가 1이다.
- API는 시작할 때 같은 점검을 돌려 로그(`jiwongak.deploy`)에 남긴다.
- `--online`은 Supabase 서명 키(JWKS)에 닿는지도 본다.

| 수준 | 점검 |
|---|---|
| ERROR(배포) | `SUPABASE_URL` 없음 또는 https 아님 |
| ERROR(배포) | `SUPABASE_KEY`가 publishable 키가 아님 |
| ERROR(항상) | `SUPABASE_KEY`에 비밀(서비스) 키를 넣음 |
| ERROR(배포) | `ADMIN_EMAILS`·`ADMIN_USER_IDS`가 비어 관리자가 없음 |
| WARN(배포) | `LLM_ALLOW_EXTERNAL_ANSWER` 켜짐(로컬 시험·평가용 스위치. 배포의 외부 모델 허용은 `config/models.yaml`의 `allow_external_roles`가 정하며 지금 `[answer]`, 2026-12-02 결정. 긴급 차단은 `LLM_DENY_EXTERNAL_ANSWER=1`) |
| WARN(배포) | `VLLM_DATA_POLICY=external` |
| WARN | `APP_DEV_AUTH` 켜짐 |
| WARN | `APP_CORS_ORIGINS`에 `*`·localhost |
| WARN | LLM·Neo4j 설정 없음 |
| WARN | 검수 큐 파일 없음 |

검수만 맡을 사람은 `REVIEWER_USER_IDS`에 사용자 ID를 넣는다(이메일은 받지 않는다). 요건 검수와 오류 제보만 열리고, 판정 반영·재처리·운영 현황·모니터링은 관리자만 된다. 비어 있으면 검수자가 없고 점검에 걸리지 않는다.

## 2. API (AWS, Docker)

| 변수 | 배포 값 | 이유 |
|---|---|---|
| `APP_ENV` | `prod` | local이 아니면 개발용 가짜 로그인이 꺼진다. 토큰 없는 요청은 401 |
| `APP_DEV_AUTH` | 비움 | 배포에서는 무시되지만 혼동을 막는다 |
| `SUPABASE_URL`, `SUPABASE_KEY` | 팀 프로젝트 주소, publishable 키 | 토큰 검증과 로그인 화면 공개 설정 |
| `SUPABASE_SECRET_KEY` | 서버에만 | 브라우저로 내보내지 않는다 |
| `ADMIN_EMAILS` | 관리자 이메일(쉼표) | 검수 화면 접근 |
| `APP_CORS_ORIGINS` | `["https://<웹 주소>"]` | 브라우저는 웹 서버만 부르므로 사실상 쓰이지 않지만 좁혀 둔다 |
| `VLLM_*`, `EMBED_*`, `NEO4J_*` | 각 서비스 값 | 설명 문장·벡터 검색·근거 경로 |

- 컨테이너는 `data/`를 읽기 전용으로, `data/reviews/`만 쓰기로 붙인다(`deploy/docker-compose.yml`과 같게).
- 검수 반영(ingest)은 API를 다시 띄우지 않아도 판정 엔진이 바로 다시 읽는다. 다만 API 프로세스가 여러 개면 요청을 받은 프로세스만 다시 읽는다. 워커는 1개로 두거나, 반영 뒤 `POST /api/admin/reviews/reload`를 프로세스마다 부른다.

## 3. 웹 (Vercel)

| 변수 | 배포 값 | 이유 |
|---|---|---|
| `API_BASE_URL` | `https://<API 주소>` | Next 서버가 API를 부른다. 브라우저로는 내보내지 않는다 |
| `DEV_ADMIN` | **넣지 않는다** | 로컬 개발용 관리자 흉내 헤더. API가 prod면 무시하지만 넣지 않는다 |

Supabase 주소·키는 웹에 넣지 않는다. 웹이 API(`/api/auth/config`)에서 받는다.

## 4. Supabase (대시보드, 계정 필요)

- Authentication → URL Configuration
  - Site URL: 배포 웹 주소
  - Redirect URLs: `https://<웹 주소>/login`, `http://localhost:3000/login`
- Google 로그인: 2026-11-30(월)에 Supabase를 사용자 계정으로 옮기며 켠다(`docs/reviews/REVIEW_팀검토_주말임시결정과_남은결정_v0.1.md` 3부). Google Cloud OAuth의 승인된 origin에 배포 웹 주소도 넣는다.

## 5. 배포 뒤 확인

1. `GET /health`, `/health/llm`, `/health/graph`, `/health/index`
2. 로그인하지 않고 `POST /api/eligibility` → 401
3. 웹 `/login`에서 로그인 → 머리글에 이메일 표시, 관리자면 "(관리자)"
4. `/admin/reviews` 목록이 열리는지

## 6. AWS 서버 배포 순서 (2026-11-30 예정)

준비물은 저장소에 있다: `deploy/aws/docker-compose.yml`(API + Caddy HTTPS), `deploy/aws/Caddyfile`, `deploy/aws/pack_data.sh`.
로컬에서 같은 이미지·같은 데이터 묶음으로 판정 결과가 전체 data/와 같음을 확인했다(2026-11-29, 서울·업력 2년 상위 50건 일치).

1. **EC2 만들기**(콘솔, 사용자가 직접)
   - Ubuntu 24.04, t3.small(2 vCPU, 2GB)로 시작한다. 로컬에서 API 컨테이너가 약 350MB를 쓴다(2026-11-29 측정). 이미지 빌드까지 서버에서 하면 t3.medium이 편하다. 디스크 20GB
   - 보안 그룹: 22(내 IP만), 80·443(모두). 8000은 열지 않는다(Caddy만 API에 닿는다)
   - 탄력적 IP를 붙인다(재시작해도 주소 유지, HTTPS 인증서 주소가 바뀌지 않게)
2. **서버 준비**
   ```bash
   sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
   sudo usermod -aG docker $USER   # 다시 로그인
   git clone https://github.com/encore-ai-campus/mle-01-final-team2.git ~/jiwongak
   ```
3. **데이터 올리기**(내 PC, 저장소 루트)
   ```bash
   bash deploy/aws/pack_data.sh                       # dist/jiwongak-data.tar.gz, 약 50MB(풀면 150MB)
   scp dist/jiwongak-data.tar.gz ubuntu@<IP>:~/jiwongak/
   ssh ubuntu@<IP> "cd ~/jiwongak && tar -xzf jiwongak-data.tar.gz"
   ```
   - 원문 첨부·추출 본문은 넣지 않는다(로컬 전용). 검수 큐(`data/reviews`)는 서버에서 쓰기 가능
4. **비밀 값**(서버의 `~/jiwongak/.env`, `.env.example`을 보고 채운다. git·채팅에 붙이지 않는다)
   - `SUPABASE_URL`·`SUPABASE_KEY`(publishable)·`SUPABASE_SECRET_KEY`, `ADMIN_EMAILS`
   - `NEO4J_*`(Aura), `VLLM_BASE_URL`·`VLLM_MODEL`·`VLLM_API_KEY`(RunPod), `EMBED_*`
   - `APP_CORS_ORIGINS=["https://<웹 주소>"]`, `API_DOMAIN=<도메인 또는 IP-대시.sslip.io>`
   - `LLM_ALLOW_EXTERNAL_ANSWER`·`APP_DEV_AUTH`는 넣지 않는다. 챗봇 설명을 외부(OpenAI)로 보내지 않아야 할 때만 `LLM_DENY_EXTERNAL_ANSWER=1`을 넣는다
5. **띄우기·점검**
   ```bash
   cd ~/jiwongak
   docker compose -f deploy/aws/docker-compose.yml up -d --build
   docker compose -f deploy/aws/docker-compose.yml exec api python -m api.core.deploy_check --online
   curl https://$API_DOMAIN/health
   ```
6. **웹(Vercel)**: `API_BASE_URL=https://<API_DOMAIN>`. Supabase Redirect URLs에 웹 주소를 넣는다(§4)
7. **업데이트**: `git pull && docker compose -f deploy/aws/docker-compose.yml up -d --build`. 데이터가 바뀌면 3번을 다시 한다

이미지 빌드는 PR마다 `images` 작업이 확인한다(올리지 않음). GHCR에 올리려면 Actions → images → Run workflow에서 push를 켠다. 그때 서버는 `API_IMAGE=ghcr.io/encore-ai-campus/mle-01-final-team2/api:latest`로 받아 빌드 없이 띄울 수 있다(`docker compose ... pull api && up -d --no-build`, 비공개 패키지면 서버에서 `docker login ghcr.io` 필요).

## 6-1. 자동 배포 (GitHub Actions → OIDC → SSM, 사용자 결정 2026-11-30, 팀 검토 전)

`.github/workflows/deploy-aws.yml`은 세 단계로 배포한다.
1. GitHub OIDC로 AWS 배포 역할을 몇 분만 맡는다
2. 이미지를 **ECR**(비공개, `jiwongak/api`)에 올린다(`:<커밋>`, `:latest`). 2026-11-30 GHCR에서 바꿨다: 조직 패키지가 비공개라 서버가 받지 못했고, 공개로 바꾸려면 조직 관리자 권한이 필요했다
3. SSM Run Command로 서버에서 `deploy/aws/deploy.sh`를 돌린다
   - 이 스크립트는 `git checkout <커밋>` → 이미지 pull → `up -d --no-build` → 컨테이너 안 `/health/ready`(판정 엔진·데이터, 옛 이미지는 `/health`) 확인 순서로 돈다
   - **실패하면 앞 이미지로, 그래도 안 되면 마지막으로 성공한 `.env`로 되돌린다**(§6-3)

저장소에 AWS 액세스 키나 SSH 키를 두지 않는다. 아래 1~5는 콘솔에서 사용자가 직접 한다. 역할 만들기는 권한을 바꾸는 일이라 Claude가 대신 하지 않는다.

1. **OIDC 공급자**(IAM → Identity providers → Add provider, 계정에 한 번만 만든다)
   - 종류: OpenID Connect
   - URL: `https://token.actions.githubusercontent.com`
   - Audience: `sts.amazonaws.com`
2. **배포 역할**(IAM → Roles → Create role → Custom trust policy)
   - 이름 예: `jiwongak-gha-deploy`
   - 신뢰 정책: `deploy/aws/iam/github-oidc-trust.json`. `<ACCOUNT_ID>`를 바꿔 넣는다
   - 인라인 권한 정책: `deploy/aws/iam/github-deploy-policy.json`(SSM 명령)과 `github-ecr-push-policy.json`(ECR 올리기). `<ACCOUNT_ID>`·`<REGION>`을 바꿔 넣는다
   - 저장소가 GitHub의 고정 식별자 형식(`repo:<조직>@<ID>/<저장소>@<ID>:…`)을 쓰면 신뢰 정책의 `sub`에 그 형식도 넣는다. `gh api repos/<조직>/<저장소>/actions/oidc/customization/sub`로 확인한다
   - 다른 정책은 붙이지 않는다
3. **서버 쪽**
   - EC2에 인스턴스 역할(관리형 정책 `AmazonSSMManagedInstanceCore`)을 붙인다
   - EC2에 태그 `Project=jiwongak`를 단다
   - Ubuntu 24.04 공식 AMI에는 SSM 에이전트가 들어 있다. Systems Manager → Fleet Manager에 서버가 보이면 된다
   - 그다음 보안 그룹의 22번(SSH)을 닫아도 배포·접속(Session Manager)이 된다
4. **서버에서 한 번**
   - §6의 2·3·4번(저장소 받기, 데이터 올리기, `.env`)을 먼저 한다
   - `sudo apt-get install -y amazon-ecr-credential-helper` 후 `~/.docker/config.json`에 `{"credHelpers": {"<ACCOUNT_ID>.dkr.ecr.<REGION>.amazonaws.com": "ecr-login"}}`. 서버 역할(`ecr-pull`)로 인증하므로 토큰을 넣지 않는다
5. **GitHub 저장소 Variables**(Settings → Secrets and variables → Actions → **Variables**. 비밀 값이 아니다)
   - `AWS_ROLE_ARN`, `AWS_REGION`(`ap-northeast-2`), `EC2_INSTANCE_ID`
   - 선택: `API_DOMAIN`(밖에서 `/health` 확인), `DEPLOY_USER`, `DEPLOY_DIR`, `AUTO_DEPLOY`
   - 배포 승인을 사람이 하게 하려면 Settings → Environments → `production`에 Required reviewers를 건다
6. **실행**
   - Actions → deploy-aws → Run workflow(main)
   - `AUTO_DEPLOY=true`로 두면 API 코드가 main에 합쳐질 때마다 배포한다. 처음에는 수동 실행만 쓰는 것을 권한다
   - **2026-12-01 `AUTO_DEPLOY=true`로 켰다**(사용자 결정, 팀 검토 전). `api/`·`agent/`·`config/`·`tools/`·`requirements*`·`deploy/aws/`가 main에 합쳐지면 자동 배포한다. 끄려면 변수를 지우거나 `false`로 둔다
7. **웹 자동 배포(Vercel, 2026-12-01)**: 조직에 Vercel GitHub 앱이 없어 `.github/workflows/web.yml`의 `deploy` 작업이 main의 `web/` 변경을 Vercel 운영으로 올린다
   - Variables `VERCEL_ORG_ID`·`VERCEL_PROJECT_ID`(값은 `web/.vercel/project.json`)는 넣어 두었다
   - Secret `VERCEL_TOKEN`은 사용자가 Vercel → Account Settings → Tokens에서 만들어 저장소 Settings → Secrets → Actions에 넣는다. 없으면 배포를 건너뛰고 빌드 검사만 한다
   - 수동으로 올릴 때: Actions → web → Run workflow(main)

**테라폼(2026-12-01)**: 아래 리소스는 `infra/terraform/`에서 import로 가져와 코드로 관리한다(IAM은 읽기만). 순서는 `infra/terraform/README.md`, PR에서 plan 확인은 `.github/workflows/terraform.yml`.

**만든 리소스(2026-11-30, 서울, 사용자 승인 뒤 Claude가 AWS 커넥터로 생성)**. 모두 태그 `Project=jiwongak`이다. 지울 때는 이 목록을 거꾸로 지운다.

| 리소스 | 이름·ID | 내용 |
|---|---|---|
| VPC | `jiwongak-vpc` (`vpc-09037617812052e59`) | `10.20.0.0/16`. 계정에 기본 VPC가 없어 새로 만들었다 |
| 서브넷·게이트웨이·라우팅 | `jiwongak-public-2a`, `jiwongak-igw`, `jiwongak-public-rt` | 공개 서브넷 1개(`10.20.1.0/24`, 2a) |
| 보안 그룹 | `jiwongak-api` (`sg-0bcbef607590ad2ac`) | 80·443만 연다. **22번은 열지 않았다**(Session Manager로 접속) |
| EC2 | `jiwongak-api` (`i-037833ed9f607411c`) | t3.small, Ubuntu 24.04, gp3 20GB 암호화, IMDSv2 필수, 스왑 2GB, Docker 29.1·Compose 2.40, `~/jiwongak`에 저장소  월 비용(서울 온디맨드, 2026-12-01 가격표): 인스턴스 $0.026×730시간≈$18.98, gp3 20GB≈$1.82, 공인 IPv4(탄력적 IP) $0.005×730≈$3.65 → 약 $24.5. 크레딧 standard라 추가 CPU 요금 없음 |
| 탄력적 IP | `52.78.78.0` | `API_DOMAIN=52-78-78-0.sslip.io`로 쓸 수 있다 |
| 서버 역할 | `jiwongak-ec2-ssm` | `AmazonSSMManagedInstanceCore` + 인라인 `ecr-pull`(이 저장소 받기만) |
| OIDC 공급자 | `token.actions.githubusercontent.com` | aud `sts.amazonaws.com` |
| 배포 역할 | `jiwongak-gha-deploy` | `deploy/aws/iam/`의 신뢰 정책, 인라인 `ssm-deploy`·`ecr-push` |
| ECR 저장소 | `jiwongak/api` | 비공개, 푸시 때 취약점 검사, AES256, 최근 이미지 10개만 남김. 서버 역할에 인라인 `ecr-pull` |
| 웹(Vercel) | 프로젝트 `jiwongak` → **https://jiwongak-three.vercel.app** | `jiwongak.vercel.app`은 다른 프로젝트가 이미 쓰는 이름이라 Vercel이 `-three`를 붙였다. CLI(`vercel deploy --prod`, `web/`)로 올린다. 조직에 Vercel GitHub 앱이 없어 저장소 자동 연결은 못 했다. 환경 변수 `API_BASE_URL=https://52-78-78-0.sslip.io` |

**도메인 `jiwongak.site`(2026-12-02, 사용자 결정·팀 검토 전)**. Vercel에서 사서 DNS도 Vercel이 관리한다(1년, 자동 갱신).

| 쓰임 | 주소 | 설정 |
|---|---|---|
| 웹 | **https://www.jiwongak.site** | Vercel 프로젝트 `jiwongak`에 연결. `jiwongak.site`는 www로 308 이동. 예전 `jiwongak-three.vercel.app`도 그대로 열린다 |
| API | **https://api.jiwongak.site** | DNS A 레코드 `api` → 탄력적 IP. 서버 `.env` `API_DOMAIN="api.jiwongak.site, 52-78-78-0.sslip.io"`(Caddy가 두 주소 모두 인증서를 받는다). Vercel `API_BASE_URL`과 GitHub 변수 `API_DOMAIN`은 새 주소 |
| 알림 메일 | `alerts@jiwongak.site` | SES 도메인 자격 증명(Easy DKIM CNAME 3개, MAIL FROM `mail.jiwongak.site` MX·SPF, `_dmarc` `p=none`). [GUIDE_SES_메일발송](GUIDE_SES_메일발송_v0.1.md) |
| 로그인 | Supabase Auth URL 설정 | Site URL `https://www.jiwongak.site`, Redirect URLs에 `https://www.jiwongak.site/**` 추가(예전 주소는 남겨 둔다) |

서버 `APP_CORS_ORIGINS`는 `["https://www.jiwongak.site","https://jiwongak.site","https://jiwongak-three.vercel.app"]`, `ALERT_SITE_URL=https://www.jiwongak.site`. 바꾸기 전 `.env`는 서버 `~/jiwongak/.env.bak-20261202-domain`에 있다.

첫 배포(2026-11-30): `/health`·`/health/graph` 정상, LLM 없이(규칙 문장) 운영, 로그인 없는 판정 401, 밖에서 `/metrics` 404, 서버 `APP_CORS_ORIGINS`는 위 웹 주소와 `http://localhost:3000`.

예상 비용은 월 약 25달러다(서버 $0.026/h, 공인 IP, 디스크 20GB). 2026-12-26에 디스크를 30GB로 늘려 월 약 0.91달러가 더 든다. 서버를 멈춰도 공인 IP와 디스크 비용은 계속 나온다.

알아 둘 점:
- 데이터(`data/`)는 이 워크플로가 바꾸지 않는다. 데이터가 바뀌면 §6의 3번을 따로 한다
- 서버 저장소는 배포 뒤 해당 커밋에 detached 상태로 남는다. 손으로 업데이트할 때는 `git checkout main && git pull`부터 한다
- 손으로 배포·되돌리기를 할 때도 같은 스크립트를 쓴다. 예: `bash deploy/aws/deploy.sh <ACCOUNT_ID>.dkr.ecr.ap-northeast-2.amazonaws.com/jiwongak/api:<커밋>`
- 지금 떠 있는 이미지는 서버 `~/jiwongak/.deploy_image`에 적힌다

## 6-2. 검수 큐·수집 기록을 Supabase에 두기 (2026-11-30, 사용자 결정·팀 검토 전)

데이터 종류별 저장 위치: **그래프(공고·요건·조건·법령·지역·개념)는 Aura**, **사람이 고치는 운영 기록(검수 큐·수집 기록·감사·동의·대화)은 Supabase**, **원문·정리층·색인 파일은 서버 `data/`**(읽기 전용, 데이터 묶음으로 올림).

| 무엇 | Supabase 표 | 넣는 도구 | 언제 |
|---|---|---|---|
| 요건 검수 큐 | `review_queue` | `python tools/sync_review_queue_supabase.py --push` | `requirement_review_queue.py build`로 큐를 다시 만든 뒤. 검수 화면 저장은 API가 바로 표에 쓴다 |
| 수집 실행 기록 | `ingest_runs` | `python tools/record_ingest_runs.py --push` | 수집(`collect_bizinfo.py`·`collect_kstartup_full.py`) 뒤. 앞 실행과 비교해 새로·바뀜·빠짐 건수를 넣는다 |

- 서버 `.env`에 `REVIEW_STORE=supabase`. 없으면 예전처럼 `data/reviews/requirements/queue.jsonl`을 쓴다
- 두 도구 모두 인자 없이 돌리면 바꿀 건수만 보여 준다(쓰지 않음). 이미 넣은 실행·공고는 다시 넣지 않는다
- 판정 반영(검수 화면의 "판정에 반영")은 표의 검수 완료 행을 서버 `data/reviews/requirements/service/`에 내보내고 엔진이 다시 읽는다(파일 저장소와 같다)
- 운영 화면의 출처별 "새로·바뀜·실패"는 `ingest_runs`의 출처별 가장 늦은 실행이다(1분 캐시)

## 6-3. 장애 복구: 되돌리기·자동 재시작·밖에서 확인 (2026-12-22, 사용자 요청·팀 검토 전)

**배포가 실패하면(`deploy.sh`)**

| 상황 | 스크립트가 하는 일 |
|---|---|
| `.env`·compose 파일을 읽지 못함 | 돌던 서비스를 건드리지 않고 멈춤 |
| 새 이미지가 준비되지 않음 | 앞 이미지로 되돌림(`.env`는 그대로). 레지스트리가 안 돼도 서버에 남은 이미지로 띄움 |
| 이미지는 같고 `.env`만 바꾼 재배포가 실패, 또는 앞 이미지로도 안 됨 | 실패한 `.env`를 `.env.failed`로 옮기고 `.deploy_env_ok`(마지막으로 성공한 배포의 `.env`)로 되돌림 |
| `.env`가 성공 때와 같음, 성공 기록이 없음 | 되돌리지 않고 아래 수동 절차를 안내 |

- 어느 경우든 배포 결과는 실패(빨간색)다. 되돌림이 됐어도 원인을 보고 다시 배포한다
- `.deploy_env_ok`·`.env.failed`는 서버에만 있고 권한이 600이다. git과 이미지에 들어가지 않는다. 내용은 로그에 찍지 않는다(Actions 로그가 공개다)
- **이 기능을 합친 뒤 배포가 한 번 성공해야** `.deploy_env_ok`가 생긴다. 그 전의 첫 실패는 막지 못한다
- 키를 새로 발급하고 옛 키를 폐기했다면, 되돌린 `.env`에는 폐기한 키가 들어 있다. 되돌림 뒤 새 키를 다시 넣고 배포를 다시 돌린다
- 준비 확인은 이 서버의 엔진·데이터만 본다. **Aura·Supabase·모델 키를 잘못 넣어도 배포는 성공한다**(외부 장애로 배포가 막히지 않게). 그런 실수는 Grafana 알림(외부 저장소·외부 모델 전환)으로 드러난다
- compose 파일·Caddyfile·서버 스크립트는 되돌리지 않는다. 이것이 원인이면 앞 커밋으로 배포한다

**수동 절차**(Session Manager로 접속, `~/jiwongak`에서. 값은 화면·채팅에 옮기지 않는다)
1. `docker ps -a`, `df -h /`, `free -m`으로 컨테이너·디스크·메모리를 본다
2. `.env`가 원인이면 `cp .env.failed .env`(고쳐 쓸 때) 또는 `cp .deploy_env_ok .env`(되돌릴 때)로 바꾼 뒤 편집기로 확인한다
3. deploy-aws 워크플로를 다시 돌린다. 서버에서 `compose up`을 직접 하지 않는다

**멈춘 API 자동 재시작(`watchdog.sh`)**. docker는 프로세스가 끝났을 때만 다시 띄우고, 살아 있지만 응답이 없는 컨테이너는 `unhealthy`로 표시만 한다. 그래서 1분마다 보고 다시 띄운다.
- 서버에서 한 번: `bash deploy/aws/watchdog.sh --install-cron`
- 기준은 `/health/live`(이벤트 루프 응답)다. 약 4분 응답이 없어야 재시작하고, 외부 저장소·모델·데이터 문제로는 재시작하지 않는다
- 1시간 3번, 24시간 6번까지다. 넘으면 멈추고 관리자 메일을 한 번 보낸다. API가 `healthy`로 돌아오면(배포 등) 다시 지켜본다
- 기록은 `data/pipeline/watchdog.log`. 끄려면 `crontab -e`에서 `jiwongak-watchdog` 줄을 지운다
- 임베딩 서버와 일부러 멈춘 컨테이너는 건드리지 않는다

**밖에서 확인(`.github/workflows/uptime-check.yml`)**. 약 15분마다 API `/health`·`/health/ready`, 웹 첫 화면, 인증서 남은 날(14일)을 본다. 변수 `API_DOMAIN`이 있으면 켜지고, 웹 주소는 `WEB_URL`로 바꾼다. 한계:
- GitHub 예약 실행은 몇 분~수십 분 늦거나 빠질 수 있다. 몇 분 안에 알아야 하는 감시로 쓰지 않는다
- 저장소 활동이 60일 없으면 꺼진다. 교육 과정이 끝난 뒤에도 운영하면 다른 점검으로 바꾼다
- 실패 메일은 cron 줄을 마지막으로 고친 사람에게만 간다. 그 사람의 GitHub Notifications → Actions 메일이 켜져 있어야 한다
- 더 촘촘히 보려면 Grafana Cloud Synthetic Monitoring(무료 한도 있음)에서 같은 주소를 등록한다. 계정 설정이라 사용자가 한다

## 7. Supabase·Aura 새 계정 만들기 (2026-11-30 예정, 사용자 결정 2026-11-29, 팀 검토 전)

§6의 4번(비밀 값)보다 먼저 한다. 계정 만들기·로그인·키 복사는 사용자가 직접 한다.

**리전 원칙.** 사용자는 대부분 한국에 있지만, 한 요청 안에서 여러 번 오가는 구간은 **API 서버 ↔ DB**다. 그래서 DB를 사용자가 아니라 API(AWS 서울 `ap-northeast-2`) 옆에 둔다.

| 저장소 | 리전 | 플랜 | 이유·한계 |
|---|---|---|---|
| Supabase | 서울 `ap-northeast-2` | Free | 공식 리전 목록에 있다. 7일 동안 DB 활동이 적으면 일시 정지된다(복구는 90일까지) |
| Aura(Neo4j) | 서울 → 도쿄 → 싱가포르 순 | Free | 2026-11-29 기준 그래프는 노드 31,310개·관계 58,840개로 Free 한도(노드 20만·관계 40만)의 약 15%. **Free에서 고를 수 있는 리전은 확인 못 함**(콘솔 목록으로 확인). 오래 쓰지 않으면 일시 정지되는 것으로 알려져 있다 |

**Supabase**
1. 프로젝트 `jiwongak-prod` 하나만 만든다. 리전은 서울. 개발·시험은 로컬 stub 시험(`supabase/tests/run_local.sh`)으로 대신한다
2. 표는 대시보드에서 손으로 만들지 않는다. 저장소의 `supabase/migrations/20261129000000_system_tables.sql`을 SQL Editor에 그대로 넣어 실행한다(X-6). 같은 파일이 로컬·CI 시험을 통과했다
3. Authentication: §4대로 Site URL·Redirect URLs, Google 로그인을 켠다
4. 키(`SUPABASE_URL`·publishable·secret·JWT secret)는 서버 `.env`와 Vercel 환경 변수에만 넣는다

**Aura**
1. AuraDB Free 인스턴스를 만든다. 리전은 위 순서. 처음 한 번만 보이는 비밀번호는 바로 서버 `.env`(`NEO4J_*`)에 옮긴다
2. 내 PC에서 적재한다(쓰기는 이 새 인스턴스에만. 예전 팀 공용 Aura에는 쓰지 않는다)
   ```bash
   python tools/sync_graph_neo4j.py --build --with-rules --show 10 --report plan.json       # 먼저 비교만
   python tools/sync_graph_neo4j.py --apply --confirm-host <새 Aura 호스트> --with-rules     # 실제 적재
   python tools/check_graph_neo4j.py --save data/eval/aura_snapshots/20261130.json --check-definitions
   ```
3. `/health/graph`가 정상인지 본다(§5)

**일시 정지 대비.** 두 서비스 모두 무료 등급은 쓰지 않으면 멈춘다. 하루 한 번 읽기 질의만 보내는 예약 작업 `.github/workflows/db-keepalive.yml`(매일 03:17 KST, `tools/keepalive_ping.py`)이 있다. 계정을 만든 뒤 저장소 Settings → Secrets and variables → Actions에 `SUPABASE_URL`·`SUPABASE_SECRET_KEY`·`NEO4J_URI`·`NEO4J_USERNAME`·`NEO4J_PASSWORD`를 넣고 Actions에서 한 번 수동 실행(Run workflow)해 OK를 확인한다. 값이 없으면 그 대상은 SKIPPED. GitHub는 저장소 활동이 60일 없으면 예약 작업을 끈다. 시연·면접 직전에는 직접 한 번 열어 확인한다.

**측정·기록(포트폴리오용).**
- 배포 뒤 서버에서 `python tools/measure_service_latency.py --label aws`로 API → Aura 왕복 p50·p95를 잰다. 결과는 `data/eval/service_latency_aws_<날짜>.json`. Aura가 서울이 아니면 그 이유와 측정값을 함께 적는다
- API → Supabase 지연을 재는 도구는 아직 없다
- 결정 기록: `docs/adr/DECISIONS_사용자결정_팀검토전_v0.1.md` DEP-1에 고른 리전과 이유를 적는다

## 8. 모니터링 (Prometheus 지표, 2026-11-29 추가)

API가 `GET /metrics`로 Prometheus 형식 지표를 낸다(`api/core/metrics.py`).

| 지표 | 뜻 |
|---|---|
| `jiwongak_http_requests_total{method,route,status}` | 요청 수. route는 라우트 템플릿(예: `/api/eligibility/{notice_id}`)이라 실제 ID가 라벨에 들어가지 않는다 |
| `jiwongak_http_request_duration_seconds{method,route}` | 요청 지연 히스토그램(p50·p95 계산용) |
| `jiwongak_verdicts_total{verdict}` | 사용자에게 돌려준 공고별 판정 수. `ELIGIBLE` · `BASIC_MET`(기본 조건 충족) · `NEEDS_CHECK` · `NOT_ELIGIBLE` |
| `jiwongak_notices{state=all\|open}` | 전체·열린 공고 수 |
| `jiwongak_data_age_hours{source}` | 출처별 마지막 수집 뒤 지난 시간(신선도 알림용) |
| `jiwongak_data_snapshot_date` | 정리층 스냅숏 날짜(YYYYMMDD) |

- 사용자 입력·질문·공고 본문·사용자 ID는 지표에 넣지 않는다. 데이터 지표는 엔진이 올라온 뒤(첫 판정 요청 뒤)부터 나온다
- 보호: 서버 `.env`에 `METRICS_TOKEN`(임의 문자열)을 넣으면 `Authorization: Bearer <값>`이 있어야 열린다. prod에서 비우면 404로 닫히고 `deploy_check`가 WARN을 낸다
- Caddy는 밖에서 오는 `/metrics`를 404로 막는다. 수집기는 같은 Docker 네트워크에서 `http://api:8000/metrics`로 읽는다
- 확인: `docker compose -f deploy/aws/docker-compose.yml exec api python -c "import os,urllib.request as u;print(u.urlopen(u.Request('http://127.0.0.1:8000/metrics',headers={'Authorization':'Bearer '+os.environ['METRICS_TOKEN']})).read().decode()[:400])"`

**저장·대시보드(Grafana Cloud 무료, 2026-11-30 붙임, 사용자 결정·팀 검토 전).** t3.small(2GB)에 Prometheus+Grafana를 함께 띄우면 빠듯해서 수집기만 서버에 두고 저장·화면은 Grafana Cloud를 쓴다.
1. 👤 Grafana Cloud 무료 계정·스택을 만든다. Connections → Add new connection → **Hosted Prometheus metrics** → "Send metrics"에서
   - Remote write 주소(`https://prometheus-…grafana.net/api/prom/push`), 사용자 번호(숫자), 토큰(**metrics:write** 범위 Access Policy 토큰)을 확인한다
2. 👤 서버 `.env`에만 넣는다(채팅·git 금지): `COMPOSE_PROFILES=monitoring`, `GRAFANA_PROM_URL`, `GRAFANA_PROM_USER`, `GRAFANA_PROM_TOKEN`. `METRICS_TOKEN`은 이미 있다
3. 다시 띄운다: 서버에서 `bash deploy/aws/deploy.sh "$(cat .deploy_image)"` 또는 Actions → deploy-aws. `alloy` 컨테이너가 같이 뜬다(`deploy/aws/alloy/config.alloy`, 30초마다 `api:8000/metrics`를 Bearer로 읽어 remote write)
   - 확인: `docker compose --env-file .env -f deploy/aws/docker-compose.yml logs --tail 30 alloy`에 오류가 없고, Grafana → Explore에서 `jiwongak_http_requests_total`이 보인다
   - 끄기: `.env`에서 `COMPOSE_PROFILES`를 비우고 `docker compose --env-file .env -f deploy/aws/docker-compose.yml rm -sf alloy`
   - 수집기에는 `env_file`을 주지 않는다. Supabase·Neo4j 비밀 값이 수집기 컨테이너에 들어가지 않는다
4. 대시보드 `deploy/aws/grafana/dashboard.json`(Dashboards → New → Import로 올리고 Prometheus는 `grafanacloud-…-prom` 선택): 열린·전체 공고, 출처별 수집 후 지난 시간, 5xx 비율, 라우트별 요청 수·p95 지연, 상태 코드별 요청, 판정 분포
5. 알림 `deploy/aws/grafana/alert-rules.json`(폴더 `지원각`, 1분마다 평가). 파일 안 `_note`의 API로 넣는다
   | 규칙 | 조건 | 지속 |
   |---|---|---|
   | 수집 데이터 48시간 넘게 갱신 안 됨 | `jiwongak_data_age_hours > 48`(X-3 수집 지연 한도) | 30분 |
   | API 5xx 비율 5% 초과 | 5분 5xx 비율 > 5%, 초당 요청 0.02 넘을 때만 | 10분 |
   | API 지표 수집 끊김 | `up{job="jiwongak-api"}`가 1이 아니거나 없음 | 5분 |
6. 👤 알림을 받을 곳(Alerting → Contact points, 예: 메일)을 정하고 기본 알림 정책에 연결한다. 연결 전에는 Grafana 화면에서만 상태가 보인다

**적용 결과(2026-11-30).** 서버에 `COMPOSE_PROFILES=monitoring`과 `GRAFANA_PROM_*`를 넣고 Alloy를 띄웠다(키는 잠깐 쓴 SSM SecureString 파라미터로 옮기고 바로 지움). 전송 실패 0, Grafana에서 `up=1`, 열린 공고 1,472·전체 5,259, 수집 후 약 39시간. 대시보드 `지원각 API`(uid `jiwongak-api`)와 알림 3개를 만들었다

## 9. 일일 데이터 파이프라인 (2026-11-30, 사용자 결정·팀 검토 전, DATA-3)

서버가 매일 **05:30(KST)** 한 번 공고를 새로 받아 정리하고 Aura·Supabase에 싣는다. 사람이 할 일은 없다(실패하면 Grafana 알림 "수집 데이터 48시간 넘게 갱신 안 됨"이 메일로 온다).

| 순서 | 단계 | 도구 | 실패하면 |
|---|---|---|---|
| 1 | 기업마당·K-Startup 수집(K-Startup은 실행일 기준 1년) | `collect_bizinfo.py`·`collect_kstartup_full.py` | 멈춤(어제 데이터 유지). 종료 코드 75 → `pipeline.sh`가 30분 뒤 **한 번만** 다시 |
| 2 | 기업마당 파싱(이전 결과와 버전 비교) | `parse_bizinfo.py --prev` | 멈춤 |
| 3 | 첨부: 새 공고 파일만 받고 새 파일만 **kordoc**으로 읽음(표는 GFM 표, 이미지·스캔 PDF는 kordoc OCR, DATA-4) | `download_bizinfo_attachments.py --resume`·`extract_attachment_text.py --incremental --ocr` | 경고(API 본문으로 계속) |
| 4 | 정리층 만들기(LATEST는 아직 안 바꿈) | `preprocess_notices.py --no-latest` | 멈춤 |
| 5 | 검증: 공고·청크 ID 중복, 공고 없는 청크, 모집 중 공고가 전날의 절반 밑 | `tools/pipeline/daily.py` | 멈춤 |
| 6 | **마감 공고 분리**: 스냅숏에는 모집 중만, 마감은 `data/archive/closed/` | `tools/pipeline/archive.py` | 멈춤 |
| 7 | `data/cleaned/LATEST` 교체(같은 폴더 임시 파일 → `os.replace`, 원자적) | | |
| 8 | 그래프 내보내기 → Aura 적재(새로·바뀐 것만, 지우지 않음, `--with-rules`) | `graphrag/build.py export`·`sync_graph_neo4j.py --apply` | **부분 실패(degraded)** |
| 9 | 요건 검수 큐 다시 만들기 → Supabase `review_queue`(검수한 행은 안 덮음) | `requirement_review_queue.py build`·`sync_review_queue_supabase.py --push` | **부분 실패(degraded)** |
| 9-1 | **벡터 색인 다시 만들기**: 새 스냅숏 청크 중 내용이 바뀐 것만 임베딩(DATA-4). 임시 폴더에 쓴 뒤 바꿔 끼움 | `python -m agent.rag.build_index` | 경고(앞 색인 유지, 설정 없으면 건너뜀) |
| 10 | 수집 기록 → Supabase `ingest_runs` | `record_ingest_runs.py --push` | **부분 실패(degraded)** |
| 11 | 오래된 실행 폴더 정리(K-Startup 원본 3개, 기업마당 원본·파싱 14개, 정리층 5개, 실행 보고서 60개) | `daily.cleanup` | |
| 12 | API 재시작 → `/health`·`/api/meta` 데이터 버전 확인, 안 맞으면 앞 스냅숏으로 되돌림 | `deploy/aws/pipeline.sh` | 되돌림 |

**실패·부분 실패 알림(2026-12-04, 사용자 결정·팀 검토 전).** `tools/pipeline/daily.py` 종료 코드: 0 성공(경고 포함), 1 실패(검증 실패·예상 못 한 오류, 데이터 안 바뀜), 2 부분 실패(degraded: LATEST는 바뀌었지만 8~10 단계 중 실패, 정리층과 그래프·검수 큐·Supabase가 어긋날 수 있음), 75 수집 일시 실패(데이터 안 바뀜). degraded여도 LATEST는 되돌리지 않는다. 그래프·검수 큐·벡터 색인이 모두 LATEST 스냅숏을 읽어 먼저 바꿔야 하고, API가 시작할 때 꼭 읽는 것은 정리층(공고·판정)뿐이며 그래프는 Aura(어제 것), 색인·검수 큐는 앞 것으로 이어 가기 때문이다. 대신 실행 요약(`report.json`·Supabase `ingest_runs.steps.pipeline`)에 `status: degraded`와 `degraded_steps`를 남기고, `pipeline.sh`는 크론 로그에 `DEGRADED`를 크게 찍고 API를 새 데이터로 띄운 뒤 2로 끝난다. 실패·degraded는 관리자 메일로 바로 알린다(`tools/pipeline/notify.py`, 알림 메일과 같은 SES 보내는 주소, 새 AWS 자원 없음). 수집 일시 실패의 첫 시도는 알리지 않고 30분 뒤 다시 돌린 결과로 알린다. API 확인 실패로 되돌렸을 때도 알린다.

| 서버 `.env` 이름 | 뜻 | 없으면 |
|---|---|---|
| `PIPELINE_ALERT_TO` | 파이프라인 실패·부분 실패를 받을 관리자 주소(쉼표로 여러 개). SES 샌드박스에서는 인증한 주소만 받는다 | 보내지 않고 로그만(`alert` 단계 `skip`) |
| `ALERT_EMAIL_FROM` | SES에서 확인한 보내는 주소(알림 메일과 같은 값, `GUIDE_SES_메일발송_v0.1.md`) | 보내지 않고 로그만 |
| `AWS_REGION` | SES 리전 | `ap-northeast-2` |
| `PIPELINE_RETRY_DELAY` | 수집 일시 실패 뒤 다시 돌리기까지 초(`pipeline.sh`가 읽는 셸 환경 변수, 크론 줄에 붙인다) | 1800(30분) |

**적재만 다시 시도(2026-12-22).** 8~10 단계와 벡터 색인·올리기가 실패하면 `data/pipeline/pending_load.json`에 남기고, 다음 수집(`--if-changed`, 11:30·17:30·23:30)이 원본이 그대로여도 **실패한 단계만** 다시 한다. 예전에는 "변경 없음"으로 끝나 다음 매일 실행까지 어긋나 있었다.
- 최대 3번이다. 성공하거나 3번 모두 실패하면 메일을 한 번 보낸다. 남은 단계는 지표 `jiwongak_load_pending`에 계속 나온다
- Aura 하루 삭제 상한(500)에 걸려 멈춘 경우와 `NEO4J_URI`가 없는 경우는 다시 하지 않는다. 사람이 확인한다. 상한과 검수 보호는 그대로다
- 이 기록이 깨져 읽지 못하면 자동으로 적재하지 않는다. 모든 단계를 "사람 확인"으로 남기고 메일을 한 번 보내며, 다음 전체 실행이 새로 쓴다. 원본 지문(`last_inputs.json`)이 깨지면 경고를 남기고 전체를 다시 한다
- 검수 큐는 쓰는 순간에도 `UNREVIEWED`인 행만 바꾼다. 비교와 쓰기 사이에 사람이 검수한 행을 덮어쓰지 않는다
- 종료 코드 3은 다시 시도로 벡터를 새로 올렸다는 뜻이고, `pipeline.sh`가 API를 다시 띄운다
- LATEST를 바꾼 뒤 예상 못 한 오류로 앞 스냅숏으로 되돌리면 원본 지문도 되돌려 다음 수집이 새 공고를 다시 처리한다(3번까지)
- API 확인에 실패해 `pipeline.sh`가 되돌린 경우는 자동으로 다시 하지 않는다(수집 때마다 재시작이 되풀이되지 않게). 메일을 보고 원인을 고친 뒤 `bash deploy/aws/pipeline.sh -- --skip-collect`

**예약 작업 기록(2026-12-22).** `pipeline.sh`·`send_alerts.sh`는 끝날 때 `data/pipeline/status/`에 결과를 남기고 API가 지표로 낸다. `.env`가 없거나 메일을 못 보내도 "마지막 성공이 오래됨" 알림이 온다. 매일 실행은 다른 수집이 돌고 있으면 최대 1시간 기다린다(`PIPELINE_LOCK_WAIT`). 컨테이너가 메모리 부족 등으로 죽었거나(종료 코드 137 등) 종료 코드 1인데 이번 실행의 실패 보고서가 없으면(`daily.py`가 알리기 전에 죽음) `pipeline.sh`가 메일을 보낸다.

**마감 공고 분리.** 마감 기준은 엔진과 같다(`is_open`이 거짓이거나, 접수 기간형인데 마감일이 지남). 마감 공고는 지우지 않고 보관소로 옮기며 처음 보관된 날(`archived_at`)과 마감 이유(`NOT_IN_CURRENT_API`·`SOURCE_CLOSED`·`DEADLINE_PASSED`)를 남긴다. 엔진·API는 보관 공고를 ID로 찾을 수 있게 읽지만(정답셋·검수·판정 기록 보호) 판정 목록에는 나오지 않고, 검색 청크는 마감 90일 안 것만 싣는다(`ARCHIVE_CHUNK_DAYS`). 다시 열린 공고는 보관소에서 빠진다. Aura에서는 같은 Notice 노드가 `is_open=false`가 된다.

**서버 준비(한 번).**
1. 👤/🤖 서버 `.env`에 `BIZINFO_API_KEY`, `KSTARTUP_API_KEY`(채팅·git 금지)
2. 서버 `data/`에 이어받을 원본: 기업마당 `raw`·`parsed`(최근 실행), `extracted`, `files`(첨부, 약 0.5GB), K-Startup 최근 `*_full`
3. 이미지에 파이프라인이 들어간 뒤(`deploy-aws`) 한 번 돌려 보고 크론을 넣는다
   - `bash deploy/aws/pipeline.sh` (지금 한 번) → `data/pipeline/runs/<시각>/report.json`·`pipeline.log`
   - `bash deploy/aws/pipeline.sh --install-cron` (매일 05:30 KST)
   - 시험: `bash deploy/aws/pipeline.sh -- --no-load`(Aura·Supabase에 안 씀), `-- --skip-collect`(받은 원본으로 다시)

**첨부 추출 폴더 고르기(2026-12-16 바로잡음, 사용자 결정·팀 검토 전).** 정리 단계는 `data/bizinfo/extracted/` 안에서 추출 보고서(`extraction_report.json`)가 있는
가장 최근 폴더 하나와 `00_manual_*` 보충 폴더를 읽는다(`tools/preprocess_notices.py` `extraction_dirs`). 보고서 없는 양식 캐시 `extracted/forms`가 뽑혀
2026-12-08부터 운영 스냅샷에 기업마당 첨부 청크가 거의 없던 문제를 고쳤다(근거 `docs/evaluation/EVAL_공고지목_근거기준_20261215.md` 8절).
- 확인: `data/cleaned/$(cat data/cleaned/LATEST)/chunks.jsonl`에서 `section`이 `att_`로 시작하는 청크 수(수천 개여야 한다), 정리 보고서 `bizinfo_attachment_text_unreadable`이 0에 가까운지
- 서버에 추출 텍스트가 없을 때만(새 서버 등) 로컬에서 `bash deploy/aws/pack_data.sh --attachments`로 `.txt`를 묶어 배포 폴더에서 `tar -xzf … --skip-old-files`로 푼다(저장소·채팅에 올리지 않는다)

**첨부 추출(kordoc, DATA-4).** 이미지에 노드와 kordoc(`tools/kordoc/package-lock.json`으로 고정)이 들어 있고 OCR 모델(PP-OCRv5 한국어)은 빌드 때 받아 둔다. `extract_attachment_text.py`가 내장 추출기로 형식·배포용 여부를 먼저 보고 본문은 kordoc으로 다시 읽는다. 배포용(복사 방지)·암호 hwp는 kordoc에 넘기지 않는다(지금처럼 저장된 미리보기만). kordoc 결과의 한글이 내장 결과의 80%보다 적으면 내장 결과를 쓴다(`KORDOC_FALLBACK`). OCR 결과는 `OK_OCR`·`OCR_LOW_TRUST`로 표시해 청크가 `ATTACHMENT_OCR`이 된다(검토 전에는 요건 근거로 쓰지 않음). 보고서 `extraction_report.json`의 `engines`·각 파일 `engine`에 어느 쪽으로 읽었는지 남는다. 예전 파일을 kordoc으로 다시 읽을 때(한 번): `extract_attachment_text.py --files <폴더> --ocr --incremental --redo-builtin --workers 4`.

**벡터 색인(DATA-4).** 서버 `.env`에 `EMBED_BASE_URL`·`EMBED_MODEL`(text-embedding-3-small)·`EMBED_DIM`(512)·`EMBED_API_KEY`가 있으면 파이프라인이 색인을 다시 만들고, API는 재시작 때 새 색인을 읽어 BM25+벡터(RRF)로 검색한다. 같은 내용의 청크는 다시 임베딩하지 않아 매일 바뀐 청크만 비용이 든다(전체 3만여 청크를 처음부터 만들어도 1달러 아래). 임베딩 서버가 실패하면 검색은 BM25로 낮춘다. 확인: `/health/index`의 `dense`·`indexed`.

**하지 않는 것.** Aura에서 노드를 지우지 않는다(`--prune` 없음). OCR로 읽은 첨부를 사람 검토 없이 요건 근거로 올리지 않는다.

## 10. LLM 관측 (Langfuse Cloud, 2026-11-30, 사용자 결정·팀 검토 전, OBS-1)

키(`LANGFUSE_PUBLIC_KEY`·`LANGFUSE_SECRET_KEY`·`LANGFUSE_BASE_URL`, 일본 리전)가 서버 `.env`에 있으면 API가 Langfuse로 관측을 보낸다. 코드는 `agent/observability.py`.

| 무엇 | 어디서 | 보내는 것 |
|---|---|---|
| 트레이스 `api.eligibility` | `POST /api/eligibility` | 상위 N·마감 포함·출처, 판정 건수·결과 분포, 데이터 버전 |
| 트레이스 `api.chat` | `POST /api/chat` | 이벤트 종류별 건수, 오류 종류 |
| 하위 `rag.search`(retriever) | 트레이스 안의 검색 | 방식(bm25/hybrid), 후보 수, 공고 ID 20개, 벡터 오류 |
| 하위 `llm.<역할>`(generation) | 트레이스 안의 LLM 호출 | 모델·제공자·대체 단계·토큰 수·출력 파싱 여부 |

**무료 한도(Hobby 월 50,000 단위 = 트레이스 + 관측 + 점수) 지키기.**
- 트레이스는 위 두 요청에서만 시작한다. 헬스 체크·메트릭·목록·평가 스크립트·파이프라인은 보내지 않는다(트레이스 밖의 검색·LLM 호출은 버림)
- 월 상한 `LANGFUSE_MONTHLY_UNIT_CAP`=40,000(80%), 하루 상한 `LANGFUSE_DAILY_UNIT_CAP`=1,500. 사용량은 Langfuse 메트릭 API에서 30분마다 읽고 그 사이는 프로세스가 센다. 닿으면 새 관측을 만들지 않고(`dropped`) 다음 날·달(UTC)에 다시 보낸다
- 표본 비율 `LANGFUSE_SAMPLE_RATE`(기본 1.0). 요청 한 번에 3~6단위라 하루 250~500건까지 상한 안이다
- 끄기: `LANGFUSE_ENABLED=0`
- 확인: 관리자 화면 상태(`GET /api/admin/status`의 `observability.langfuse`: 이번 달·오늘 단위, 상한, 버린 수)

**보내지 않는 것.** 질문 원문·조건 값·답변 문장(answer 역할 데이터 정책과 같은 이유). 로컬 시험에서만 `LANGFUSE_CAPTURE_CONTENT=1`로 2,000자까지 보낸다.

