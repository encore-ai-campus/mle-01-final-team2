# 알림 메일(SES) 발송 설정 안내 v0.1

작성일: 2026-12-02 · 사용자 결정(2026-12-02, 팀 검토 전)

관심 공고 마감 알림과 새 공고 알림 메일을 AWS SES로 보내기 위한 설정 순서다. 코드(`tools/send_alerts.py`, `deploy/aws/send_alerts.sh`)와 표(`supabase/migrations/20261202000000_alerts.sql`)는 이미 들어가 있다. 아래 순서는 **사람이 콘솔에서 해야 하는 일**이다(IAM·비밀 값은 Claude가 넣지 않는다).

함께 하는 일: 운영 서버에 OpenAI 키 넣기(§0). 같은 `.env`를 고치므로 한 번에 하면 편하다.

---

## 0. 운영 서버 `.env`에 OpenAI 키 넣기(먼저)

2026-12-02 배포 로그의 상태 점검에서 `"llm": false`였다. 서버 `.env`에 `OPENAI_API_KEY`가 없다는 뜻이다. 키가 없으면 챗봇은 규칙 템플릿으로만 답한다.

1. AWS 콘솔 → EC2 → 인스턴스(태그 `Project=jiwongak`) → **연결** → **Session Manager** → 연결. SSH(22)는 닫혀 있으므로 Session Manager를 쓴다.
2. 배포 폴더로 가서 `.env`를 연다. 값은 화면에 찍지 않는다.
   ```bash
   sudo -iu ubuntu
   cd ~/jiwongak          # 배포 폴더(서버 구성에 따라 다를 수 있다)
   grep -c '^OPENAI_API_KEY=.' .env   # 0이면 없음, 1이면 있음(값은 안 보인다)
   nano .env              # 맨 아래에 OPENAI_API_KEY=sk-... 한 줄 추가 후 저장
   ```
3. 필요하면 `OPENAI_MODEL=gpt-6-luna`(기본값이라 생략 가능), `OPENAI_REASONING_EFFORT=low`도 넣는다.
4. API를 다시 띄운다. GitHub → Actions → `deploy-aws` → **Run workflow**(main)가 가장 간단하다. 서버에서 바로 하려면 `bash deploy/aws/deploy.sh`.
5. 확인: 배포 로그의 상태 점검 줄이 `"llm": true`인지 본다. 웹 운영 화면의 LLM 표시가 "주의"에서 정상으로 바뀐다.

주의
- 키는 OpenAI 대시보드에서 **이 서버 전용 키**로 새로 만들고, 사용 한도(월 예산)를 걸어 둔다.
- 키를 채팅·이슈·커밋에 붙이지 않는다. 노출되면 바로 폐기하고 새로 만든다.
- 이 결정으로 사용자 조건·판정 결과가 담긴 설명 요청도 OpenAI로 나간다(`config/models.yaml`의 `allow_external_roles`). 개인정보 처리방침에 "외부 AI 처리 위탁"을 적어야 하는지 팀이 확인한다.

---

## 1. SES 보내는 주소(또는 도메인) 인증

1. AWS 콘솔 → **Amazon SES** → 리전 **아시아 태평양(서울) ap-northeast-2**. 서버와 같은 리전을 쓴다(`AWS_REGION` 기본값).
2. **Identities → Create identity**
   - 도메인이 있으면 **Domain**을 고른다(권장). DKIM(Easy DKIM, RSA 2048)을 켜고, 안내된 CNAME 3개를 도메인 DNS에 넣는다. 몇 분~몇 시간 뒤 "Verified"가 된다.
   - 도메인이 없으면 **Email address**로 보내는 주소 하나를 인증한다(받은 확인 메일의 링크 클릭). 발표·시연용으로 충분하다.
   - 운영 값(2026-12-02): 도메인 `jiwongak.site`(Vercel DNS), Custom MAIL FROM `mail.jiwongak.site`. 네이버·Gmail 주소를 보내는 주소로 쓰면 Gmail이 DMARC 정렬 실패로 반송하므로(2026-12-02 확인) 도메인 주소 `alerts@jiwongak.site`로 보낸다.
3. 도메인을 쓰면 SPF(`v=spf1 include:amazonses.com ~all`)와 DMARC(`_dmarc` TXT, 처음엔 `p=none`)도 넣는다. 스팸함으로 가는 것을 줄인다.

## 2. 샌드박스 해제(실제 사용자에게 보내려면)

새 계정의 SES는 **샌드박스**다. 이때는 **인증된 주소로만** 보낼 수 있고 하루 200통 제한이 있다.

- 시연만 할 거면: 받을 주소(팀원 주소)도 §1처럼 Email address로 인증해 두면 샌드박스에서 바로 시험할 수 있다.
- 실제 사용자에게 보내려면: SES → **Account dashboard → Request production access**. 용도(공공 지원사업 공고 마감 알림, 사용자 동의 기반, 수신 거부 방법), 예상 발송량(하루 수백 통 이하), 반송·수신 거부 처리 방법을 적는다. 보통 하루 안에 답이 온다.

## 3. 서버에 보내기 권한 주기(IAM, 사람이 콘솔에서)

메일은 EC2 서버의 **인스턴스 역할**로 보낸다. 액세스 키를 `.env`에 넣지 않는다.

1. IAM → 역할 → EC2 인스턴스에 붙은 역할(ECR 끌어오기 정책이 붙은 역할) → **권한 추가 → 인라인 정책 생성 → JSON**.
2. `deploy/aws/iam/ec2-ses-send-policy.json` 내용을 붙이고 `<REGION>`·`<ACCOUNT_ID>`·`<ALERT_EMAIL_FROM 값>`(주소만, 이름·`< >` 없이)을 채운다. `ses:SendEmail` 하나만 허용하고, 보내는 주소는 `ses:FromAddress` 조건으로 하나로 묶는다.
   - 자원을 `identity/*`로 두는 이유(2026-12-02 운영 확인): SES는 **받는 주소도 인증된 자격 증명이면 그 자격 증명에 대해서도** 권한을 본다. 샌드박스에서는 받는 주소를 인증해야 하므로, 보내는 주소만 적으면 `AccessDeniedException ... identity/<받는 주소>`로 실패한다. 보내는 주소는 조건이 막으므로 다른 주소로 보낼 수는 없다.
3. **컨테이너에서 인스턴스 역할 쓰기**: 발송은 도커 컨테이너 안에서 돈다. IMDSv2 기본 hop limit(1)이면 컨테이너가 역할 자격 증명을 못 받는다. EC2 → 인스턴스 → 작업 → 인스턴스 설정 → **인스턴스 메타데이터 옵션 수정** → "응답 홉 제한"을 **2**로 바꾼다(IMDSv2 필수는 그대로 둔다).

## 4. 서버 `.env`에 발송 설정 넣기

§0과 같은 방법으로 `.env`에 아래를 넣는다(값은 비밀이 아니지만 서버에만 둔다).

```
ALERT_EMAIL_FROM=알림 <alerts@인증한도메인>     # §1에서 인증한 주소
ALERT_SITE_URL=https://www.jiwongak.site  # 메일 속 공고 링크 앞부분
AWS_REGION=ap-northeast-2
```

`SUPABASE_URL`·`SUPABASE_SECRET_KEY`도 있어야 한다(받는 주소를 Supabase Auth 관리자 API에서 읽고, 발송 기록을 남긴다). 이미 검수 큐(`REVIEW_STORE=supabase`)에 쓰고 있으면 있는 것이다. 없으면 Supabase 대시보드 → Project Settings → API Keys의 **secret** 키를 넣는다.

넣은 뒤 이미지를 새로 받아야 boto3가 들어 있다(2026-12-02 `requirements-pipeline.txt`에 추가). `deploy-aws`를 한 번 돌린다.

## 5. 시험 발송

Session Manager로 서버에 들어가 배포 폴더에서:

```bash
bash deploy/aws/send_alerts.sh            # 건수만 본다(메일·기록 없음). {"mode": "dry-run", "DEADLINE": n, "NEW_NOTICE": m, ...}
```

웹에서 로그인 → 공고 목록 → ★ 관심 공고 탭 → 알림 설정에서 메일을 켜고(동의 체크) 마감이 가까운 공고에 ★를 눌러 둔 뒤 다시 돌리면 `DEADLINE`이 1 이상이 된다. 그다음:

```bash
bash deploy/aws/send_alerts.sh --send     # SES로 보내고 alert_deliveries에 남긴다
```

- 메일은 HTML(카드 모양, 표·인라인 스타일만)과 글자 본문을 함께 보낸다(`tools/alert_mail.py`, 2026-12-03 사용자 결정·팀 검토 전). HTML을 못 보는 메일 프로그램은 글자 본문을 보인다.
- 전 시도 태그지만 다른 시도 사업일 수 있는 공고는 빼지 않고 맨 뒤에 '○○ 지역 사업일 수 있음(원문 확인)'을 붙인다(공고 찾기 화면과 같은 규칙).
- 모양만 보려면 `bash deploy/aws/send_alerts.sh --preview-to 받을주소 [시도]`: 최근 모집 중 공고로 만든 견본 1통을 보내고 기록은 남기지 않는다. SES에서 인증한 주소로만 보낸다.
- 같은 사용자·종류·공고는 한 번만 보낸다(`alert_deliveries`). 실패(FAILED)는 다음 실행에서 다시 보낸다.
- 화면·로그에는 건수만 찍힌다. 사용자 ID·이메일 주소·키는 찍지 않는다.
- 오류별 확인
  - `AccessDenied`·`not authorized to perform: ses:SendEmail` → §3 정책·hop limit
  - `MessageRejected: Email address is not verified` → 샌드박스(§2) 또는 보내는 주소 미인증(§1)
  - `Unable to locate credentials` → hop limit(§3-3)
  - Supabase 401/403 → `SUPABASE_SECRET_KEY`

## 6. 매일 자동 발송

```bash
bash deploy/aws/send_alerts.sh --install-cron   # 매일 09:00(KST)에 --send, 실패한 날만 09:30·10:30·12:30·14:30에 --retry. 로그: data/pipeline/alerts.log
crontab -l | grep jiwongak-alerts               # 들어갔는지 확인
```

일일 데이터 파이프라인(05:30 KST, `deploy/aws/pipeline.sh`)이 끝난 뒤에 돌도록 09:00으로 잡았다. 멈추려면 `crontab -e`에서 `jiwongak-alerts`로 시작하는 표시가 붙은 세 줄을 지운다.

**실패한 날 자동으로 다시 보내기(2026-12-28).** 09:00 발송이 실패하면 같은 날 네 번까지 다시 보낸다. 오늘 이미 성공했으면 아무 일도 하지 않는다. 09:00에 서버가 꺼져 있던 날도 켜진 뒤 첫 시각에 보낸다.

- 오늘 이미 메일을 받은 사용자는 뺀다. 한 사람에게 하루 두 통이 가지 않는다.
- 관리자 메일은 첫 실패, 다시 보내기 성공, 마지막(14:30) 실패 때만 간다.
- 옛 서버에 이미 09:00 줄이 있어도 `--install-cron`을 한 번 더 실행하면 다시 보내는 두 줄만 더해진다.

## 7. 운영 중 지킬 것

- **반송·수신 거부**: SES → Configuration sets에서 반송(Bounce)·스팸 신고(Complaint) 알림을 SNS로 받도록 두고, 반송률 5%·신고율 0.1%를 넘지 않게 본다(넘으면 SES가 발송을 멈춘다).
- **동의**: 메일은 알림 설정에서 메일을 켜고 동의한(`consent_at`) 사용자에게만 간다. 끄면 동의 시각도 지운다.
- **수신 거부 링크**(2026-12-03 추가, 팀 검토 전): 메일 아래 '메일 알림 끄기' 링크(`/unsubscribe?t=토큰`)와 `List-Unsubscribe`·`List-Unsubscribe-Post` 헤더(RFC 8058)를 넣는다. 화면 단추나 메일 프로그램의 구독 취소가 `POST /api/alerts/unsubscribe`를 불러 로그인 없이 끈다(링크를 여는 것만으로는 끄지 않는다). 토큰은 사용자 ID에 대한 HMAC 서명이고 새 표는 없다(`api/core/unsubscribe.py`). 서명 키는 `ALERT_UNSUBSCRIBE_SECRET`, 없으면 `SUPABASE_SECRET_KEY`에서 파생한다. 키를 바꾸면 이미 보낸 메일의 링크는 맞지 않는다. 견본 메일은 `t=preview`라 눌러도 아무것도 끄지 않는다. 정보통신망법 광고성 정보 규정 검토는 팀이 한다(이 메일은 사용자가 요청한 알림이라 광고는 아니다).
- **비용**: SES는 1,000통당 약 0.1달러다. 하루 수백 통이면 한 달 몇 달러 이하다.

## 체크리스트

| 순서 | 할 일 | 하는 사람 |
|---|---|---|
| 0 | 서버 `.env`에 `OPENAI_API_KEY`, `deploy-aws` 다시 실행, `"llm": true` 확인 | 사용자 |
| 1 | SES 보내는 주소·도메인 인증(DKIM·SPF·DMARC) | 사용자 |
| 2 | (실사용) 샌드박스 해제 요청 / (시연) 받는 주소도 인증 | 사용자 |
| 3 | EC2 역할에 `ec2-ses-send-policy.json` 인라인 정책, hop limit 2 | 사용자 |
| 4 | 서버 `.env`에 `ALERT_EMAIL_FROM`·`ALERT_SITE_URL`·`AWS_REGION`, `deploy-aws` 실행 | 사용자 |
| 5 | `send_alerts.sh`(건수) → `--send` 시험 | 사용자(또는 Claude가 결과 확인) |
| 6 | `--install-cron` | 사용자 |

운영 상태(2026-12-02, 사용자 결정·팀 검토 전): 1~6 완료. 도메인 `jiwongak.site` 인증(DKIM·MAIL FROM·DMARC), 보내는 주소 `alerts@jiwongak.site`, Gmail 시험 메일 받은편지함 도착(DKIM·SPF·DMARC 통과). 서버 ubuntu crontab에 매일 KST 09:00 `--send`(수집 05:30 뒤), 기록은 `data/pipeline/alerts.log`. 아직 샌드박스라 인증한 받는 주소로만 간다(2번 실사용은 남음).
