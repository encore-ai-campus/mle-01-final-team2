# 장애 복구와 플랜B 실행 절차서 v0.2

- 작성: 2026-12-22, 고침: 2026-12-27. API 서버와 Supabase의 복구 목표만 2026-12-23에 팀장이 확정했고, **나머지는 제안이며 팀 검토 전**이다. 기준 코드는 main `30a7243`
- 점검 배경은 [PR 469의 점검 문서](https://github.com/encore-ai-campus/mle-01-final-team2/pull/469), 설계는 [기초 설계서 "배포 Plan B"](../plan/MLE_2팀_기초%20설계.md)
- 이 문서에는 비밀번호·키·주소의 **이름만** 적는다. 값은 서버 `.env`와 담당자의 비밀번호 관리자에 있다
- 표시: **측정** = 2026-12-22 로컬에서 재어 본 값, **확정** = 팀장이 정한 목표, **제안** = 아직 정하지 않은 목표, **미확인** = 근거를 찾지 못함

## 1. 먼저 볼 것

1. 서비스 전체가 안 되면 4-8, 일부만 안 되면 아래 표에서 찾는다
2. **발표 중에는 5분 안에 복구되지 않으면 플랜B로 바꾼다**(설계서 기준, 제안)
3. 바꾸기 전에 지금 상태를 남긴다: 시각, 증상, 아래 확인 명령의 결과

```powershell
curl.exe -s https://api.jiwongak.site/health
curl.exe -s https://api.jiwongak.site/health/llm
curl.exe -s https://api.jiwongak.site/health/graph
curl.exe -s https://api.jiwongak.site/health/index
```

| 보이는 것 | 의심할 곳 | 절차 |
|---|---|---|
| `/health/llm`에서 `vllm_primary`가 `false` | 9B Pod | 4-1 |
| `/health/llm`에서 `openai_default`가 `false` | OpenAI | 4-2 |
| `/health`가 답하지 않음 | API 서버 | 4-3 |
| 로그인 실패, 관심 공고·조건·검수 화면 오류 | Supabase | 4-4 |
| `/health/graph`의 `reachable`이 `false` | Aura | 4-5 |
| API는 정상인데 웹이 열리지 않음 | Vercel | 4-6 |
| "수집 데이터가 오래됨" 안내, 파이프라인 메일 | 수집 배치 | 4-7 |

## 2. 역할

이름은 적지 않는다. 평소 운영 담당자는 [배포 운영보고서](../submission/%5B배포%5D%20MLE_웹애플리케이션_배포_운영보고서_2팀_v0.5.docx) 5장에 있다. 발표 전에 역할마다 한 사람과 대리 한 사람을 정한다.

| 역할 | 하는 일 | 필요한 접근 |
|---|---|---|
| 상황 책임 | 플랜B 전환을 결정하고 시각을 기록 | 없음 |
| 모델 담당 | 9B Pod, OpenAI | RunPod, OpenAI 콘솔 |
| 서버 담당 | EC2, 배포, 수집 배치 | AWS 콘솔, GitHub Actions |
| 데이터 담당 | Supabase, Aura, 백업·복원 | 두 콘솔, 백업 암호화 키 |
| 발표 담당 | 로컬 플랜B, 저장된 응답, 녹화본 | 발표용 PC |

## 3. 복구 목표

RTO는 복구에 걸리는 시간, RPO는 잃을 수 있는 데이터의 기간이다. API 서버와 Supabase의 목표는 2026-12-23에 확정했고 나머지는 제안이다. 운영에서 잰 값은 2026-12-26 실제 장애 한 번뿐이다(4-9): API가 약 10시간 30분 멈춰 60분 목표를 지키지 못했다. 디스크를 늘리고 재부팅한 뒤에는 약 1분 만에 돌아왔다. 2026-12-28에 서버 디스크 스냅샷을 처음 손으로 찍었다. **매일 찍는 설정은 아직 꺼져 있어, 켜기 전에는 24시간 RPO를 지킬 수 없다.**

| 대상 | RTO 목표 | RPO 목표 | 지금 실제 | 로컬 측정 |
|---|---|---|---|---|
| 9B Pod | 60분(제안) | 없음(상태 없음) | OpenAI로 자동 전환 | 새 Pod 준비 시간 미확인 |
| API 서버 | **60분**(확정) | **24시간**(확정) | **12-31에 자동 스냅샷으로 새 서버를 되살려 봤다(6-1): API 5분 48초, 의미 검색까지 8분 20초.** 자동 스냅샷은 12-29부터 사흘 모두 완료 | 로컬 API 기동 4초 |
| Supabase | **120분**(확정) | **24시간**(확정) | 2026-12-23에 처음 백업했다. 2026-12-28에 Pro로 바꿨다. **Pro의 자동 백업이 만들어졌는지는 콘솔(Database → Backups)에서 확인하지 않았다** | 복원·대조 6.9초(운영 백업) |
| Aura | 30분(제안) | 마지막 수집 파일(제안) | 그래프 파일에서 재적재 가능 | 로컬 재적재 63초 |
| Vercel | 15분(제안) | 없음 | 직전 배포로 되돌리기 | 로컬 웹 화면 응답만 확인 |
| 발표 시연 | 5분(제안) | 해당 없음 | 저장된 응답 | 저장 4.7초, 재생은 바로 |

로컬 측정은 가짜 행 약 6,700개와 이 PC의 파일로 쟀다. 운영에서는 네트워크, 새 프로젝트 만들기, 로그인 설정 시간이 더해진다.

## 4. 장애별 절차

### 4-1. 9B Pod

- **증상**: 답이 느려지거나 말투가 바뀐다. `/health/llm`에서 `vllm_primary`·`vllm_notice`가 `false`
- **확인**: RunPod 콘솔에서 Pod 상태. Pod의 `/v1/models`에 이름 **두 개**(`qwen35-v3-r16`, `Qwen/Qwen3.5-9B`)가 모두 있는지 본다
- **자동 동작**: 9B → 대체 9B(`VLLM_ALT_*`, 지금 비어 있음) → OpenAI → 규칙 문장. 연속 3번 실패하면 30초 동안 건너뛴다(`config/models.yaml`). 판정은 모델을 쓰지 않아 그대로다
- **사람이 할 일**
  1. 콘솔에서 멈췄으면 다시 켠다. 켜지면 아래 "새 Pod" 5번부터 한다
  2. GPU가 없어 켜지지 않으면 새 Pod를 만든다
- **되돌리기**: 서버 `.env`의 `VLLM_*`를 앞 값으로 되돌리고 `deploy-aws`를 다시 실행한다
- **확인**: `/health/llm`의 두 항목이 `true`. 공고 질의 하나를 물어 답이 오는지 본다

#### 새 9B Pod 띄우기

**지금 운영 Pod의 설정**(2026-12-23 확인)

| 항목 | 값 | 확인 방법 |
|---|---|---|
| 이미지 | `runpod/vllm-openai:1.1.0-vllmv0.33.0` | 모델 담당이 콘솔에서 확인 |
| GPU | RTX A5000 24GB | 위와 같음 |
| 디스크 | 컨테이너 디스크 150GB, 경로 `/workspace` | 위와 같음 |
| 요금 | 시간당 $0.29 | 위와 같음 |
| vLLM | 0.33.0 | 서버 `/version` |
| 최대 길이 | 4096 | 서버 `/v1/models` |
| 어댑터 | `qwen35-v3-r16` = 비공개 HF 저장소에서 바로 불러옴(이름은 모델 담당에게) | 서버 `/v1/models` |
| 동시 처리·메모리 | `--max-num-seqs 8`, `--gpu-memory-utilization 0.90` | Pod의 실행 명령 |
| 키 검사 | `--api-key` 대신 이미지에 든 `--middleware runpod_vllm_auth.BearerAuth` | 위와 같음 |

모델과 어댑터를 HF에서 다시 받을 수 있어 디스크를 잃어도 새로 만들 수 있다. 비공개 저장소라 `HF_TOKEN`이 필요하다. 네트워크 볼륨을 쓴다는 정보는 없으므로, **Pod를 지우면 디스크 내용도 사라진다고 보고 준비한다.**

운영 Pod에서 실제로 돌고 있는 명령이다(2026-12-23, 저장소 이름만 가림).

```bash
/usr/bin/python3 /usr/local/bin/vllm serve --model Qwen/Qwen3.5-9B --revision c202236235762e1c871ad0ccb60c8ee5ba337b9a \
  --dtype bfloat16 --language-model-only --max-model-len 4096 --max-num-seqs 8 --gpu-memory-utilization 0.90 \
  --enable-lora --max-lora-rank 16 --lora-modules qwen35-v3-r16=<비공개 HF 저장소> \
  --middleware runpod_vllm_auth.BearerAuth --host 0.0.0.0 --port 8000
```

**같은 이미지로 만들 때는 이 명령을 쓴다.** 새 Pod의 환경 변수에는 `VLLM_API_KEY`(API 서버와 같은 값)와 `HF_TOKEN`을 넣는다. 지금 Pod에 이 두 이름이 있는 것을 확인했다(2026-12-23). 인증 기능의 코드를 본 것은 아니므로, 띄운 뒤에는 키 없이 부르면 거절되는지 꼭 확인한다.

아래 순서의 4번 명령은 다른 이미지를 쓸 때의 것이다. 2026-12-11 평가 때 쓴 명령에 외부 접속용 값만 바꾼 것이며, 두 방법 모두 새 Pod를 띄워 보지는 않았다.

1. **Pod**: 위 표의 이미지와 GPU로 만들고 HTTP 포트 8000을 연다. 이 이미지에는 vLLM이 들어 있어 2번을 건너뛴다
2. **vLLM 설치**(다른 이미지를 쓸 때만): 평가에서 쓴 버전은 0.34.0, 운영은 0.33.0이다
   ```bash
   uv venv --python 3.12 /workspace/venv && uv pip install --python /workspace/venv/bin/python 'vllm==0.34.0'
   ```
3. **어댑터 준비**: 운영처럼 `--lora-modules`에 그 HF 저장소 이름을 바로 쓰거나(`HF_TOKEN` 필요), 비공개 HF 백업 또는 팀장 PC의 `outputs/sft/qwen35-9b-v3-r16-nothink/`를 `/workspace/adapters/qwen35-v3-r16`에 둔다. 해시가 모델 카드와 같은지 본다. PC 사본은 2026-12-22에 같음을 확인했다
   ```bash
   sha256sum /workspace/adapters/qwen35-v3-r16/adapter_model.safetensors
   # 63b8bea408d216e4aa25f7b0eb258dbe85edcc410104b92ff0897cd43dd8016e
   ```
4. **실행**(같은 이미지면 위의 운영 명령을 쓴다): 키는 `VLLM_API_KEY`라는 환경 변수로 Pod에 넣어 둔다
   ```bash
   /workspace/venv/bin/vllm serve Qwen/Qwen3.5-9B --revision c202236235762e1c871ad0ccb60c8ee5ba337b9a \
     --host 0.0.0.0 --port 8000 --api-key "$VLLM_API_KEY" \
     --dtype bfloat16 --language-model-only --max-model-len 4096 --gpu-memory-utilization 0.90 \
     --enable-lora --max-lora-rank 16 --lora-modules qwen35-v3-r16=/workspace/adapters/qwen35-v3-r16 \
     --default-chat-template-kwargs '{"enable_thinking":false}'
   ```
   - 평가 때는 `--max-num-seqs 2`였다. 운영은 8이다. 메모리가 부족하면 2로 시작한다
   - 최대 길이는 평가와 운영 모두 4096이다. 8192로 올리자는 제안은 적용하지 않았다
5. **두 이름 확인**
   ```bash
   curl -s -H "Authorization: Bearer $VLLM_API_KEY" http://127.0.0.1:8000/v1/models | grep -o '"id":"[^"]*"'
   ```
   `Qwen/Qwen3.5-9B`가 없으면 공고 질의 답변(`vllm_notice`)이 실패한다
6. **서버 연결**: 서버 `.env`의 `VLLM_BASE_URL=https://<pod-id>-8000.proxy.runpod.net/v1`, `VLLM_MODEL=qwen35-v3-r16`, `VLLM_API_KEY`를 바꾸고 Actions → deploy-aws를 실행한다. Pod를 새로 만들면 주소가 바뀐다

### 4-2. OpenAI

- **증상**: 9B가 정상이면 거의 보이지 않는다. 신청서 양식 칸 정리(`form_fields`)는 대체 모델이 없어 실패한다. 작성 예시(`draft_example`)는 9B로 넘어간다
- **확인**: `/health/llm`의 `openai_default`, OpenAI 상태 페이지와 사용 한도
- **자동 동작**: 9B까지 함께 죽었으면 규칙 문장과 원문 구역만 보여 준다(**로컬에서 확인**, 7절)
- **사람이 할 일**: 한도 초과면 한도를 조정한다. 키 문제면 새 키를 만들어 서버 `.env`의 `OPENAI_API_KEY`를 바꾸고 배포를 다시 실행한다
- **되돌리기**: 앞 키로 되돌린다. 유출된 키면 되돌리지 않고 폐기한다
- **확인**: `/health/llm`, 작성 예시 한 번

### 4-3. API 서버(EC2)

- **증상**: `/health`가 답하지 않는다. 웹의 판정·상담이 모두 실패한다. 수집과 알림 메일도 멈춘다(서버 한 대)
- **확인**: EC2 콘솔의 상태 검사. 열리면 Session Manager에서
  ```bash
  cd ~/jiwongak && docker compose -f deploy/aws/docker-compose.yml ps; df -h /; free -m; cat .deploy_image
  ```
- **자동 동작**: 프로세스가 죽으면 Docker가 다시 켠다. 배포 뒤 `/health`가 실패하면 앞 이미지로 되돌린다. 응답 없이 멈추면 1분마다 도는 `watchdog.sh`가 다시 켠다(2026-12-23 서버에 설치. 실제로 멈춰 본 적은 없다)
- **사람이 할 일**(위에서부터, 되면 멈춘다)
  1. API만 멈췄으면 `docker compose -f deploy/aws/docker-compose.yml restart api`
  2. 방금 배포한 것이 원인이면 앞 이미지로: `bash deploy/aws/deploy.sh <앞 이미지 주소>`
  3. 접속도 안 되면 콘솔에서 인스턴스 **재부팅**. 종료(Terminate)는 하지 않는다
  4. 디스크가 깨졌으면 스냅샷으로: EC2 → Actions → Monitor and troubleshoot → **Replace root volume** → 스냅샷 선택. 자동으로 재부팅되고 IP는 그대로다([AWS 문서](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/replace-root.html)). "Delete replaced root volume"은 **선택하지 않는다**. 6절의 스냅샷을 켠 뒤에만 된다. 이 메뉴는 실습하지 않았다. **새 서버로 되살리는 방법은 6-1에서 해 봤다**
  5. 스냅샷이 없으면 [배포 안내서](GUIDE_배포점검_v0.1.md) 6절 순서로 새로 깐다. 서버 `.env`는 되살리지 못한다. 신고 기록은 Supabase `error_reports` 표에 남아 있다(2026-12-24부터)
- **되돌리기**: 4번은 떼어 낸 원래 볼륨을 다시 붙인다
- **확인**: `/health`, `/api/meta`의 데이터 날짜, 판정 한 번, 크론(`crontab -l`)

### 4-4. Supabase

- **증상**: 로그인, 저장한 조건, 관심 공고, 검수 화면이 실패한다
- **확인**: 대시보드에서 프로젝트가 **Paused**인지 먼저 본다. 상태 페이지도 본다
- **자동 동작**: 공고 판정 규칙 자체는 Supabase를 쓰지 않는다. 다만 로그인이 필요한 화면은 막힌다. 연결 장애 때는 500 대신 503 안내를 낸다([PR 470](https://github.com/encore-ai-campus/mle-01-final-team2/pull/470), 2026-12-22 배포). 매일 `db-keepalive`가 읽기 질의를 보내 정지를 막는다
- **사람이 할 일**
  1. Paused면 대시보드에서 Restore. 정지된 Free 프로젝트는 90일 안에만 되살릴 수 있다
  2. 표 일부를 잘못 지웠으면 **운영에 바로 복원하지 않는다.** 5-3의 순서로 빈 DB에 복원한 뒤 필요한 행만 옮긴다
  3. 프로젝트를 잃었으면 5-3의 순서로 새 프로젝트에 복원한다
- **되돌리기**: 새 프로젝트로 바꾼 경우 `SUPABASE_*`를 앞 값으로 되돌린다. 그 사이 새 프로젝트에 쌓인 행은 따로 옮겨야 한다
- **확인**: 로그인, 조건 불러오기, 검수 큐 건수가 백업 요약(`.json`)의 행 수와 같은지
- **무료 요금제의 전송량(2026-12-26 확인)**: 한도는 조직 전체 합쳐 월 5GB다. 넘으면 유예 기간 뒤 API가 402로 막힐 수 있고, 그러면 로그인과 검수 화면이 멈춘다([Supabase 안내](https://supabase.com/docs/guides/platform/billing-faq))
  - 원인: API가 시작할 때마다 벡터 41,575개를 모두 내려받았다(압축된 실제 크기로 **한 번에 약 60MB**). 새 데이터가 들어오면 API를 다시 띄우므로 많은 날은 수집만으로 9번이다. 배포와 측정도 더해진다
  - 추정: 벡터 표를 만든 12-11부터 약 14GB. 요청 10,038번에 1,000개당 1.45MB를 곱한 값이고, 대시보드의 값은 보지 못했다
  - 고침(2026-12-27): 서버 파일 색인이 표와 같으면 내려받지 않는다. 다르면 다른 청크만 받는다([설계 기록](../plan/PLAN_벡터색인_pgvector이전_v0.1.md)). 이미 쓴 양은 줄지 않으니 대시보드의 유예 안내를 확인한다
  - 그래도 늘면: 서버 `.env`의 `VECTOR_STORE`를 비우고 배포 워크플로를 다시 돌리면 서버의 파일 색인을 쓴다

### 4-5. Aura(Neo4j)

- **증상**: 그래프 화면과 경로 설명이 줄어든다. 판정은 계속된다
- **확인**: `/health/graph`, Aura 콘솔에서 Paused인지
- **자동 동작**: 경로 설명의 출처가 `neo4j`에서 내장 계산(`evaluator`)으로 바뀐다. 로컬에서 Neo4j를 끄고 물으니 상담이 세 번 모두 200으로 끝났고 3.2초에서 약 4.7초로 늘었다(**측정**)
- **사람이 할 일**
  1. Paused면 콘솔에서 Resume. Free는 72시간 쓰지 않으면 멈추고, 30일 넘게 멈춰 있으면 **지워진다**([Aura 문서](https://neo4j.com/docs/aura/preview/managing-instances/instance-actions/))
  2. 지워졌거나 내용이 깨졌으면 새 인스턴스를 만들고 그래프 파일로 다시 싣는다. 먼저 쓰지 않는 비교로 건수를 본 뒤 승인받고 싣는다
     ```powershell
     python tools/sync_graph_neo4j.py --with-rules --show 10
     python tools/sync_graph_neo4j.py --with-rules --apply --confirm-host <새 호스트>
     ```
  3. 그래프 파일은 **서버의 `data/graph`**가 최신이다. 팀원 PC의 파일은 오래됐을 수 있다
- **되돌리기**: 앞 인스턴스가 살아 있으면 `NEO4J_*`를 되돌린다
- **확인**: `python tools/check_graph_neo4j.py`, `/health/graph`

### 4-6. Vercel(웹)

- **증상**: 웹 주소만 열리지 않거나 방금 배포한 화면이 깨졌다
- **확인**: Vercel 대시보드의 배포 상태, `web` 워크플로 결과
- **자동 동작**: 없다. 빌드에 실패한 배포는 올라가지 않는다
- **사람이 할 일**
  1. 대시보드에서 **Instant Rollback**. Hobby는 바로 앞 운영 배포로만 된다([Vercel 문서](https://vercel.com/docs/instant-rollback))
  2. Vercel 자체 장애면 발표용 PC에서 로컬 웹을 띄운다(7-2). AWS 서버에 웹을 올리는 설계는 **준비도 실습도 하지 않았다**
- **되돌리기**: 고친 커밋을 `web` 워크플로로 다시 올린다
- **확인**: 첫 화면, 로그인, 판정 한 번

### 4-7. 수집 배치

- **증상**: 파이프라인 실패 메일, "48시간 넘게 갱신 안 됨" 알림, 화면의 오래된 데이터 안내
- **확인**: 서버의 `data/pipeline/runs/<시각>/report.json`과 `pipeline.log`
- **자동 동작**: 수집이 실패하면 전날 데이터로 계속 서비스하고 30분 뒤 한 번 다시 한다
- **사람이 할 일**
  1. 보고서에서 멈춘 단계를 본다. API 키 만료면 새 키를 서버 `.env`에 넣는다
  2. 다시 돌린다: `bash deploy/aws/pipeline.sh`. 원본은 받았는데 뒤 단계가 실패했으면 `bash deploy/aws/pipeline.sh -- --skip-collect`
  3. 발표 직전이면 고치지 않고 전날 데이터로 간다
- **되돌리기**: 새 데이터가 이상하면 `data/cleaned/LATEST`를 앞 폴더 이름으로 바꾸고 API를 재시작한다
- **확인**: `/api/meta`의 데이터 날짜

### 4-8. 발표 중 전체 장애

위에서부터 시도하고 되는 곳에서 멈춘다.

| 순서 | 방법 | 준비 상태 |
|---|---|---|
| 1 | 운영을 5분 안에 복구 | 4-1~4-7 |
| 2 | 발표용 PC의 로컬 플랜B(7-2). 인터넷이 없어도 규칙 판정과 원문 검색이 된다 | 실습함. 데이터가 11월 30일 것 |
| 3 | **저장된 응답** 화면 | 도구 있음. 발표 전날 다시 저장해야 함 |
| 4 | 녹화 영상 | **없음.** 사람이 녹화해야 한다 |

저장된 응답은 발표 전날 로컬 API가 떠 있을 때 만들고, 발표 때는 HTML 파일만 연다.

```powershell
python tools/demo_cache.py build --api http://127.0.0.1:18000
```
```powershell
python tools/demo_cache.py replay --html outputs/demo/demo.html
```

- 화면 위와 항목마다 **"저장된 응답 · 실시간 결과가 아님 · 평가 점수에 쓰지 않음"**이 나온다. 말로도 저장된 응답이라고 밝힌다
- 가짜 회사 조건만 쓴다. 공고 원문이 일부 들어 있어 `outputs/`(git 제외)에만 둔다
- 마감이 지난 공고가 나오지 않게 전날 다시 저장한다. 공고를 정하려면 `--notice <공고 ID>`

### 4-9. 실제 장애 기록: 디스크가 차서 API가 멈춤(2026-12-26)

약 10시간 30분 동안 API가 502였다. 웹 화면은 떴지만 판정과 상담은 되지 않았다.

| 한국 시각 | 일어난 일 |
|---|---|
| 12-25 05:17 | 수집의 공고 정리 단계가 실패하기 시작했다. 원본에서 사라진 K-Startup 공고 하나(180006)를 검증이 찾다가 `KeyError`로 멈췄다 |
| 그 뒤 | 64번 이상 같은 오류로 실패했고, 실패할 때마다 약 44MB짜리 폴더가 `data/cleaned`에 남았다. 정리는 성공한 실행만 했다 |
| 12-25 아침부터 | Grafana 디스크 알림과 예약 작업 알림이 여러 번 왔지만 처리하지 못했다 |
| 12-26 12:42 | 디스크 100%. API가 상태 점검에 실패했고 다시 띄우지 못했다 |
| 12-26 12:47 | 지표가 끊기며 앞의 알림이 "해결됨"으로 왔다. 실제로는 고쳐지지 않았다 |
| 12-26 23:16 | 디스크를 20GB에서 30GB로 늘리고 서버를 재부팅해 API가 돌아왔다 |
| 12-26 23:29 | 원인을 고친 [PR 530](https://github.com/encore-ai-campus/mle-01-final-team2/pull/530)을 배포했다 |

**같은 일이 생기면**

1. 디스크가 완전히 차면 SSM 명령도 출력 없이 바로 실패한다. 서버 안에서 지울 수 없다
2. EC2 콘솔 → Volumes → Modify volume으로 디스크를 늘린다(늘리기만 되고 월 $0.0912/GB)
3. 인스턴스를 **재부팅**한다. 켜질 때 파일 시스템이 저절로 넓어지고 컨테이너도 다시 뜬다. 이번에는 약 1분 걸렸다
4. `df -h /`와 `/health/ready`를 보고, `data/cleaned`에서 `cleaning_report.json`이 없는 폴더(실패한 실행의 중간 결과)를 지운다. `LATEST`가 가리키는 폴더는 남긴다

**고친 것:** 사라진 공고는 건너뛰고 건수만 남긴다. 실패한 실행도 오래된 폴더를 치운다.

## 5. Supabase 백업과 복원

2026-12-28에 Pro로 바꿨고, 자동 백업이 만들어졌는지는 아직 확인하지 않았다. Free 요금제에는 자동 백업이 없고, Supabase도 정기적으로 직접 내보내라고 안내한다([공식 문서](https://supabase.com/docs/guides/platform/backups)). 도구는 `tools/backup_supabase.py`다. 2026-12-23에 운영 DB로 처음 돌렸다: 17개 표 5,850행, 7.8MB, 27초. 이 PC의 빈 DB에 복원해 행 수와 내용이 모두 같음을 확인했다(6.9초). 실제 Supabase 프로젝트로 복원해 보지는 않았다.

### 5-1. 무엇을 담나

| 대상 | 담나 | 이유와 복구 방법 |
|---|---|---|
| `public`의 모든 표 | 예 | 새 표가 생겨도 자동으로 들어간다. 검수 큐, 감사 로그, 사용자 조건, 대화 등 |
| `dense_vectors`, `dense_index_sets` | 아니요 | 서버 색인 파일에서 다시 만들 수 있다: `python -m agent.rag.vector_store push` 뒤 `verify`. DB 용량의 대부분으로 추정한다 |
| `auth.users`, `auth.identities` | 예 | 모든 사용자 표가 사용자 ID를 가리킨다. Google 로그인이 같은 ID로 이어지려면 둘 다 필요하다 |
| 로그인 세션·토큰 | 아니요 | 복원 뒤 모두 다시 로그인한다 |
| Storage 파일(`user-documents`) | 아니요 | 가장 민감한 서류이고 원본은 사용자에게 있다. DB 백업에는 원래 파일이 들어 있지 않다. 빠진 개수만 기록한다. **복원 뒤 사용자가 다시 올려야 한다** |

### 5-2. 백업하기

보관 규칙(제안):

- **위치**: 비공개 S3 버킷(6절) 또는 데이터 담당 PC의 git 밖 폴더. git과 GitHub Actions 산출물에는 올리지 않는다(공개 저장소). 도구도 git 폴더와 CI에서 실행을 거부한다
- **암호화**: 파일을 쓰기 전에 메모리에서 암호화한다. 키 `BACKUP_ENCRYPTION_KEY`는 백업과 **다른 곳**(비밀번호 관리자)에 둔다. 키를 잃으면 백업을 풀 수 없다
- **보관**: 14일. 발표와 과정이 끝나면 전부 지운다
- **주기**: 하루 한 번, 검수를 많이 한 날과 마이그레이션 직전에는 따로 한 번

키는 한 번만 만든다. 화면에 나온 값을 비밀번호 관리자에 넣는다.

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

`SUPABASE_DB_URL`(대시보드 Connect의 **Session pooler**, 포트 5432)과 `BACKUP_ENCRYPTION_KEY`를 환경 변수로 넣고 실행한다. PC에 `pg_dump`가 없으면 Docker를 쓴다. `psycopg`가 필요하다.

```powershell
python tools/backup_supabase.py backup --out D:\jiwongak-backup
```
```powershell
python tools/backup_supabase.py verify D:\jiwongak-backup\<파일>.tar.gz.fernet
```

- DB는 읽기만 한다. 행 수와 내용 해시를 덤프와 같은 시점에서 재고, 쓴 파일을 다시 풀어 확인한 뒤에만 완성된 이름을 준다
- 종료 코드: 0 성공, 1 실패, 2 설정 오류·안전 규칙에 막힘. **0이 아니면 백업이 없는 것이다**

### 5-3. 복원하기

1. 새 Supabase 프로젝트를 서울에 만든다. 시험이면 로컬 Postgres를 쓴다
2. `supabase/migrations/*.sql`을 이름 순서로 SQL Editor에서 실행한다. 사용자는 아직 만들지 않는다(비어 있어야 복원된다)
3. `RESTORE_DB_URL`에 새 DB 주소를 넣고 복원한다. 대상이 원본이거나 비어 있지 않으면 거부한다
   ```powershell
   python tools/backup_supabase.py restore <파일>.tar.gz.fernet --confirm-target <사용자>@<호스트>
   ```
4. 표마다 행 수와 내용이 같은지 도구가 대조한다. 다르면 종료 코드 1
5. 새 프로젝트면 Google 로그인, Site URL, Redirect URL을 다시 설정한다([배포 안내서](GUIDE_배포점검_v0.1.md) 7절)
6. 서버 `.env`와 Vercel의 `SUPABASE_*`를 바꾸고 다시 배포한다. 벡터는 `python -m agent.rag.vector_store push`로 채운다

**한계**: 로컬 실습은 Supabase의 `auth`를 흉내 낸 표로 했다. 실제 Supabase의 `auth` 표에 복원하는 것과 Google 로그인이 같은 ID로 이어지는지는 **미확인**이다.

## 6. 서버 디스크 백업

서버에만 있는 것은 `data/`, `.env`다. 2026-12-28에 첫 스냅샷을 손으로 찍고(`jiwongak-api-manual-20261228`, 암호화됨) **매일 스냅샷을 켰다**(DLM 정책 `policy-0a5cb48e44cca5a89`, 새벽 4시, 7개 보관, `Name=jiwongak-api` 디스크만). 정책은 AWS에서 직접 만들었다. `infra/terraform/backup.tf`에도 같은 정책이 있으니 terraform으로 켜면 두 벌이 된다. 켜기 전에 이 정책을 지우거나 import한다. 신고 기록은 2026-12-24부터 Supabase `error_reports` 표에도 남는다([PR 472](https://github.com/encore-ai-campus/mle-01-final-team2/pull/472)).

| 방법 | 되살리는 것 | 월 비용 | 판단 |
|---|---|---|---|
| EBS 스냅샷 매일·7개(DLM) | 디스크 전체 | $0.05/GB. 첫 스냅샷 최대 30GB $1.50 + 바뀐 블록 14GB(하루 2GB **가정**) $0.70 = **최대 약 $2.2** | **켬(12-28)** |
| S3에 폴더 복사 | 고른 파일만. 서버는 새로 깐다 | $0.025/GB. 3GB 7벌이면 약 $0.53 | 서버에 쓰기 권한과 스크립트가 더 필요 |
| S3 버킷(Supabase 덤프) | 암호화한 덤프 | 100MB 14벌(**가정**)이면 약 $0.04 | **제안** |

- 단가는 2026-12-22 AWS 공개 가격표(서울)에서 읽었다. 요청 요금은 PUT 1,000건에 $0.0045라 무시할 만하다
- 두 제안을 함께 켜면 월 약 $2.25, 2026-12-27부터 발표일(2027-01-08)까지 12일이면 **약 $0.9**다. 남은 크레딧은 콘솔에서 확인해야 한다(미확인)
- 2026-12-28에 확인했다: 그 전까지 스냅샷 0개, DLM 정책 0개, 정책에 필요한 역할 `AWSDataLifecycleManagerDefaultRole`도 없었다. 같은 날 셋 다 만들었다. 손으로 찍은 스냅샷은 정책이 지우지 않으니 필요 없어지면 직접 지운다
- 켜는 순서는 [Terraform 안내](../../infra/terraform/README.md)의 "백업". 스냅샷에는 `.env`가 들어 있으니 공유하지 않는다

### 6-1. 스냅샷으로 새 서버 되살리기(2026-12-31 실습)

12-31 새벽 4시 28분 자동 스냅샷으로 같은 크기(t3.medium)의 새 서버를 띄우고, 확인한 뒤 지웠다. 운영 서버는 그대로 두었다.

| 시각(한국) | 한 일 | 걸린 시간(누적) |
|---|---|---:|
| 21:31:23 | 시작. 스냅샷을 서버 이미지로 등록하고 서버를 띄움 | 0분 |
| 21:32:34 | 부팅 끝 | 1분 11초 |
| 21:34:37 | 공인 IP를 붙임. 자동으로 주지 않아 여기서 막혔다 | 3분 14초 |
| 21:37:11 | API 정상 | **5분 48초** |
| 21:39:43 | 임베딩 서버 정상(의미 검색 가능) | **8분 20초** |

확인한 것
- `.env`가 운영과 같고, 공고 자료는 12-30 23:30 수집분까지 있었다. 잃는 것은 스냅샷 뒤의 수집분이고 다음 수집이 다시 채운다. RPO 24시간 안이다.
- 저장을 끈 채 질문 16개를 두 번 보냈다. 임베딩 준비 전 16/16, 준비 뒤 15/16이다. 실패한 N01을 8번 다시 보내니 모두 통과했다. 한 번 실패한 까닭은 확인하지 못했다.
- 임베딩이 준비되기 전에는 낱말 검색만으로 답한다. 켠 뒤 첫 자격 판정은 약 40초 걸렸다. 새 디스크는 처음 읽을 때 느리다.

**그대로 켜면 안 된다.** 되살린 서버에는 운영 `.env`와 크론이 들어 있다. 앞 서버가 살아 있으면 수집과 알림 메일이 두 번 돈다. 순서는 이렇다.

1. 앞 서버가 멈춘 것을 먼저 확인한다. 살아 있으면 크론을 지운다.
2. 나가는 연결이 없는 보안 그룹으로 새 서버를 띄운다. 사용자 데이터(`#cloud-boothook`)로 `cron`과 `docker`를 `systemctl mask`한다.
3. 콘솔 출력에서 둘 다 꺼진 것을 보고 나가는 연결을 연다. **공인 IP를 붙여야 Session Manager에 접속된다.**
4. `docker`를 풀고 API와 임베딩 컨테이너를 켠다. 질문 하나를 보내 답을 확인한다.
5. 실제 복구라면 운영 IP를 새 서버로 옮기고, `caddy`·`alloy`를 켜고, 컨테이너의 자동 재시작(`unless-stopped`)과 크론을 되살린다. 배포 워크플로가 보는 서버 ID도 바꾼다. **5번은 해 보지 않았다.**

비용은 약 $0.02로 계산된다(서버 13분, 공인 IP, 디스크). 시험에 쓴 서버, 디스크, IP, 이미지, 보안 그룹은 모두 지웠다.

## 7. 로컬 실습 결과(2026-12-22)

운영 `.env`를 쓰지 않고 시험용 값만 넣었다. 운영 Supabase·Aura·서버에는 접속하지 않았다.

### 7-1. 해 본 것

| 실습 | 결과 | 시간 |
|---|---|---|
| Postgres 17에 마이그레이션과 가짜 행(17개 표, 검수 큐 5,288행) → 백업 | 성공, 약 0.6MB | 10.7초 |
| 원본 DB 삭제 → 새 DB에 마이그레이션·복원 | 성공 | 6.8초 |
| 대조 | 17개 표의 행 수와 내용이 같음. 도구와 별도로 psql로도 비교. 감사 로그 삭제 차단과 가입 트리거도 정상 | |
| 막혀야 하는 5가지(비어 있지 않은 대상, 원본에 복원, 마이그레이션 전, 잘린 파일, 없는 DB) | 모두 막힘 | |
| 로컬 Neo4j 기동 | 성공 | 42초 |
| 그래프 재적재 | 노드 31,334·관계 58,897, 파일과 같음 | 63초 |
| API 이미지 빌드 | 성공. 앞서 중단된 빌드의 캐시를 일부 썼으므로 처음부터면 더 걸린다 | 79초 |
| API 기동 → `/health` | 성공, 메모리 약 540MB | 4초 |
| 판정·상담 | 판정 200(약 0.5초), 상담 200(3.2초). 경로 설명이 로컬 Neo4j에서 나옴 | |
| 모델이 하나도 없을 때 | 규칙 문장과 원문 구역으로 답함(`degraded`) | |
| Neo4j를 껐을 때 | 상담 3번 모두 200, 다시 켜고 19초 뒤 연결 | 약 4.7초 |
| 웹(3주 전 이미지) → 로컬 API | `/`, `/chat`, `/api/meta` 200. 화면 조작은 하지 않음 | |
| 저장된 응답 저장·재생 | 4건 저장, 터미널과 HTML 재생 | 4.7초 |

복원 실습은 다시 돌릴 수 있다: `PY=<python> bash supabase/tests/run_backup_drill.sh`(Docker 필요, 약 1분).

### 7-2. 로컬 플랜B 띄우기

저장소 루트의 Git Bash에서 실행한다. 비밀번호는 이 PC에서만 쓰는 시험값이다. **운영 `.env`를 넣지 않는다.**

```bash
export MSYS_NO_PATHCONV=1 NEO4J_URI=bolt://localhost:17687 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=drill-local-only NEO4J_DATABASE=neo4j
docker network create jiwongak-planb
docker run -d --name jiwongak-planb-neo4j --network jiwongak-planb -p 127.0.0.1:17687:7687 -e NEO4J_AUTH=neo4j/drill-local-only neo4j:5.26-community
# Neo4j가 뜬 뒤(약 40초)
python tools/sync_graph_neo4j.py --apply --confirm-host localhost
docker build -f api/Dockerfile -t jiwongak-api:planb .
docker run -d --name jiwongak-planb-api --network jiwongak-planb -p 127.0.0.1:18000:8000 \
  -e APP_ENV=local -e APP_DEV_AUTH=1 -e LANGFUSE_ENABLED=0 -e RAG_INDEX_DIR=/app/data/index \
  -e NEO4J_URI=bolt://jiwongak-planb-neo4j:7687 -e NEO4J_USERNAME=neo4j -e NEO4J_PASSWORD=drill-local-only -e NEO4J_DATABASE=neo4j \
  -v "$(pwd -W)/data:/app/data:ro" -v "$(pwd -W)/data/reviews:/app/data/reviews" jiwongak-api:planb
docker run -d --name jiwongak-planb-web --network jiwongak-planb -p 127.0.0.1:13000:3000 -e API_BASE_URL=http://jiwongak-planb-api:8000 jiwongak-web:latest
```

- `APP_DEV_AUTH=1`은 로그인 없이 가짜 사용자로 쓰는 **시연 전용** 설정이다. `127.0.0.1` 밖으로 열지 않는다
- 웹 이미지가 없으면 먼저 `docker build -t jiwongak-web:latest web`
- 끝나면 `docker rm -f -v jiwongak-planb-web jiwongak-planb-api jiwongak-planb-neo4j`와 `docker network rm jiwongak-planb`

### 7-3. 막힌 점

| 막힌 점 | 영향 | 해야 할 일 |
|---|---|---|
| **디스크가 100% 찼다** | 첫 이미지 빌드가 실패했고 Docker 엔진이 멈췄다. 그때 받은 Postgres 이미지도 깨져 `Bus error`가 났다 | 발표용 PC에 여유 20GB(제안)를 두고 이미지를 미리 받아 한 번 띄워 본다 |
| **이 PC의 공고 데이터가 2026-11-30 것이다** | 로컬 플랜B가 오래된 공고로 답한다(`stale: true`) | 발표 전에 서버 데이터를 옮긴다. 서버의 22번 포트가 닫혀 있어 옮기는 방법을 정해야 한다(미실습) |
| 로컬에 벡터 검색이 없다 | 키워드 검색으로만 답한다 | 받아들인다(제안) |
| 로컬에 9B가 없다 | 설명 대신 규칙 문장이 나온다 | 인터넷이 되면 `VLLM_*`를 넣어 운영 9B에 붙일 수 있다(미실습) |

### 7-4. 하지 않은 것

- 실제 Supabase 프로젝트로의 복원(운영 덤프와 로컬 복원은 2026-12-23에 했다)
- 운영 IP를 새 서버로 옮기기, `Replace root volume` 메뉴(스냅샷으로 새 서버를 띄우는 것은 12-31에 했다, 6-1), Terraform `plan`·`apply`
- 새 9B Pod 띄우기, 대체 9B 연결
- 새 Aura로 바꾸기, Vercel 되돌리기, AWS에 웹 올리기
- 팀원이 이 문서만 보고 따라 하는 연습, 5분 전환 기준 측정

## 8. 사람이 할 일

| 순서 | 할 일 | 역할 | 비용 |
|---|---|---|---|
| 1 | (끝남, 2026-12-23. 매일 백업은 정하지 않음) **운영 Supabase 첫 백업 승인.** DB 비밀번호와 암호화 키를 준비하고 5-2를 실행 | 데이터 담당 | 없음(PC 보관) |
| 2 | (끝남, 2026-12-23) 백업 하나를 로컬 빈 DB에 복원해 보기 | 데이터 담당 | 없음 |
| 3 | (끝남, 2026-12-28) DLM 역할을 만들고 매일 스냅샷 켜기, Supabase 백업 확인. 남은 일: 12-29에 첫 자동 스냅샷과 남은 크레딧 확인 | 서버 담당 | 월 약 $2.25 |
| 4 | (끝남, 2026-12-23. 4-1에 적음) 지금 9B Pod의 실제 시작 명령, 이미지, 볼륨, 요금 적기 | 모델 담당 | 없음 |
| 5 | D-3: 이 문서로 전체 연습. 역할과 연락 방법 정하기 | 상황 책임 | 없음 |
| 6 | D-1: 로컬 플랜B 띄우기, 저장된 응답 다시 만들기 | 발표 담당 | 없음 |
| 7 | **시연 화면 녹화**: 로그인, 조건 입력, 판정 근거, 상담 질문 2개. 화면에 "녹화"라고 표시하고 발표 PC와 USB에 둔다 | 발표 담당 | 없음 |
