# 모니터링 안내 v0.1 (관리자 화면 · Prometheus · Grafana)

작성 2026-12-02. 관리자 화면 `/admin/monitoring`을 붙이면서 지표가 어디서 나오고 Grafana를 어떻게 연결하는지 한곳에 모았다. 서버 수집기(Alloy)·Grafana Cloud 연결의 처음 설정은 `docs/guides/GUIDE_배포점검_v0.1.md` §8(관측) "저장·대시보드"에도 있다.

## 1. 한눈에

```
API(FastAPI) ── /metrics(Bearer METRICS_TOKEN) ──► Alloy(같은 서버, 30초) ──► Grafana Cloud Prometheus ──► 대시보드·알림
     │
     └─ GET /api/admin/monitoring(관리자 로그인) ──► Next 라우트 /api/admin/monitoring ──► 화면 /admin/monitoring
```

- 관리자 화면은 **API 프로세스 안의 지표를 바로 요약**한다. `METRICS_TOKEN`은 쓰지 않고 관리자 로그인(`require_admin`)으로 막는다
- 값은 API가 켜진 뒤 누적이다. 배포·재시작하면 0부터 다시 센다. 며칠·몇 주 추세와 알림은 Grafana에서 본다
- Grafana 대시보드는 서버 환경변수로 주소를 넣었을 때만 화면 아래에 링크(또는 iframe)로 보인다

## 2. 관리자 화면 `/admin/monitoring`이 보여 주는 것

운영(`/admin`) 화면 위쪽 링크 "모니터링"으로 들어간다. 관리자가 아니면 다른 관리자 화면과 같이 "접근 권한이 없습니다"(EX-05)가 뜬다.

| 영역 | 내용 | 출처 지표 |
|---|---|---|
| 핵심 지표 | 요청 수(4xx 함께), 오류율(5xx 비율), 전체 p95·p50 지연, 데이터 신선도(늦음/정상), LLM 상태(차단기 열린 provider 수), 가동 시간 | `jiwongak_http_requests_total`, `jiwongak_http_request_duration_seconds`, `jiwongak_data_age_hours` |
| 라우트별 요청·지연 | 라우트 템플릿별 요청·4xx·5xx·p50·p95·평균. 막대는 요청 수·p95 상대 크기 | 위 두 지표 |
| 판정 수 | 사용자에게 돌려준 공고별 판정 개수와 비율. 화면과 같은 네 구분이다(`BASIC_MET` = 기본 조건 충족, 2026-12-28부터 `NEEDS_CHECK`에서 나눔) | `jiwongak_verdicts_total` |
| 데이터 신선도 | 전체·열린 공고 수, 출처별 마지막 수집 뒤 지난 시간. `APP_STALE_HOURS`(기본 48)를 넘으면 "늦음" | `jiwongak_notices`, `jiwongak_data_age_hours`, `jiwongak_data_snapshot_date` |
| LLM 차단기 | provider 이름별 차단기(closed=정상, open=연속 실패로 잠시 건너뜀), 역할 배정 | 모델 라우터 `status()` (주소·키는 내보내지 않음) |
| Grafana | `GRAFANA_DASHBOARD_URL`이 있으면 "Grafana에서 열기" 링크, `GRAFANA_EMBED_URL`이 있으면 iframe | 서버 환경변수 |

- 30초마다 자동으로 다시 읽는다(탭이 보일 때만). "지금 새로 고침" 버튼과 자동 갱신 끄기 체크가 있고 "마지막 갱신" 시각을 적는다
- 지연 p50·p95는 히스토그램 버킷 사이를 직선으로 나눠 어림한다(Prometheus `histogram_quantile`과 같은 방식). 버킷 경계: 10ms·25ms·50ms·100ms·250ms·500ms·1·2.5·5·10·30·60초
- 데이터 신선도는 공고 엔진이 올라온 뒤(첫 판정·목록 요청 뒤)부터 보인다. 지표 때문에 엔진을 올리지 않는다
- 이 화면도 30초마다 `/api/admin/monitoring`을 부르므로, 그 라우트 요청 수가 함께 늘어난다
- 실제 provider 연결 확인(`/v1/models` 호출)은 `/admin` 시스템 상태 카드(`/health/llm`)가 한다. 모니터링 화면은 호출하지 않는다

## 3. API `GET /api/admin/monitoring`

관리자만(일반 사용자 403). 응답 모양은 `docs/design/API_명세서_v0.1.md` §10.1 "O-03"에 있다. 요약:

```json
{
  "generated_at": 1764640000.0,
  "process": { "started_at": 1764600000.0, "uptime_seconds": 40000.0 },
  "requests": { "total": 1520, "errors_5xx": 3, "errors_4xx": 41, "error_rate": 0.002, "p50_ms": 38.2, "p95_ms": 840.0 },
  "routes": [{ "method": "POST", "route": "/api/eligibility", "requests": 310, "errors_4xx": 2, "errors_5xx": 1, "p50_ms": 120.5, "p95_ms": 2100.0, "avg_ms": 400.2 }],
  "verdicts": { "ELIGIBLE": 120, "NEEDS_CHECK": 800, "NOT_ELIGIBLE": 400 },
  "data": { "loaded": true, "notices": { "all": 5259, "open": 1472 }, "snapshot": "20261201", "stale_hours": 48,
            "sources": [{ "source": "BIZINFO", "age_hours": 12.5, "stale": false }], "stale": false },
  "llm": { "loaded": true, "providers": ["openai", "rule_template"], "breakers": { "openai": "closed", "rule_template": "closed" },
           "open_breakers": [], "roles": { "explain": ["openai", "rule_template"] } },
  "grafana": { "dashboard_url": null, "embed_url": null }
}
```

- 코드: `api/routers/monitoring.py`(라우터), `api/services/monitoring.py`(요약 계산), 시험 `tests/test_admin_monitoring.py`
- 웹: `web/app/api/admin/monitoring/route.ts`(프록시), `web/app/admin/monitoring/page.tsx`(화면)

## 4. Grafana Cloud 연결(이미 붙어 있음, 다시 할 때)

1. 서버 `.env`에 `COMPOSE_PROFILES=monitoring`, `GRAFANA_PROM_URL`, `GRAFANA_PROM_USER`, `GRAFANA_PROM_TOKEN`, `METRICS_TOKEN`을 넣는다(채팅·git 금지). 자세한 순서는 `docs/guides/GUIDE_배포점검_v0.1.md` §8
2. 다시 띄우면 `alloy` 컨테이너가 같이 뜬다(`deploy/aws/docker-compose.yml`의 monitoring 프로필, 설정 `deploy/aws/alloy/config.alloy`). 30초마다 `api:8000/metrics`를 Bearer로 읽어 Grafana Cloud로 보낸다
3. 대시보드: Grafana → Dashboards → New → Import → `deploy/aws/grafana/dashboard.json`을 올리고 Prometheus 데이터 소스로 `grafanacloud-…-prom`을 고른다(이미 `지원각 API`, uid `jiwongak-api`로 만들어 둠)
4. 알림: `deploy/aws/grafana/alert-rules.json`을 파일 안 `_note`의 provisioning API로 넣는다(인프라 3개: 데이터 48시간 지연·5xx 5% 초과·수집 끊김. 모델·데이터 3개(12-21): 채팅 degraded 30분 30% 초과·refused 1시간 50% 초과·판정 ELIGIBLE 1시간 20% 초과, 각각 트래픽 하한 3·10·50건. 문턱은 초기값이라 몇 주 운영 분포를 보고 고친다). 받을 곳(Contact point)은 Grafana에서 정한다

## 5. 관리자 화면에 Grafana 붙이기

서버 `.env`(API 컨테이너가 `env_file`로 읽는 파일)에 아래 둘 중 필요한 것만 넣고 API를 다시 띄운다. 둘 다 비우면 화면에 설정 안내만 나온다. `http://`·`https://` 주소만 받는다(그 밖은 무시).

| 환경변수 | 화면에서 | 넣을 값 |
|---|---|---|
| `GRAFANA_DASHBOARD_URL` | "Grafana에서 열기 ↗" 링크(새 창) | 대시보드 주소. 예: `https://<스택>.grafana.net/d/jiwongak-api`. Grafana 로그인한 사람만 열린다 |
| `GRAFANA_EMBED_URL` | 화면 안 iframe | **공개(외부 공유) 대시보드** 또는 **스냅숏** 주소. 로그인 없이 열리는 주소여야 iframe에 보인다 |

**대시보드 주소 얻기.** Grafana에서 대시보드를 열고 주소창의 `https://<스택>.grafana.net/d/<uid>/<이름>`을 그대로 쓴다. 기간을 정하려면 뒤에 `?from=now-24h&to=now`를 붙인다.

**임베드 주소 얻기(둘 중 하나).**
- 공개 대시보드: 대시보드 → Share(공유) → **Share externally**(이전 이름 Public dashboard) → 공개를 켜고 나온 `https://<스택>.grafana.net/public-dashboards/<토큰>` 주소. 시간 선택을 허용할지 고를 수 있다. 끄면 링크가 바로 죽는다
- 스냅숏: Share → Snapshot → 공개 스냅숏을 만들고 나온 주소. 만든 순간 값으로 고정되며 만료 기간을 정할 수 있다

**확인.** `/admin/monitoring` 아래 Grafana 칸에 링크·iframe이 보이는지 본다. iframe이 비어 있으면 브라우저 개발자 도구 콘솔에서 다음을 확인한다.
- `Refused to frame ... frame-src`: 웹(Next)이 CSP를 쓰는 경우 `frame-src`에 Grafana 주소(예: `https://*.grafana.net`)가 있어야 한다
- `X-Frame-Options`·`frame-ancestors`: Grafana 쪽이 임베드를 막은 경우. 이때는 `GRAFANA_EMBED_URL`을 비우고 링크만 쓴다

## 6. 보안 메모

- iframe에는 **공개로 내놔도 되는 대시보드만** 넣는다. 공개 대시보드 주소는 아는 사람 누구나 열 수 있다. 지표에는 사용자 입력·ID·본문이 없지만 요청량·오류율이 드러난다
- **Grafana API 토큰·서비스 계정 토큰·`GRAFANA_PROM_TOKEN`은 웹(Vercel)이나 `NEXT_PUBLIC_*`에 넣지 않는다.** 웹은 API가 돌려준 주소만 그리고, 토큰은 서버 `.env`에만 둔다
- 대시보드 주소 자체를 "URL에 토큰을 붙인" 형태(예: `?auth_token=`)로 만들지 않는다
- iframe은 `sandbox="allow-scripts allow-same-origin"`·`referrerPolicy="no-referrer"`로 띄운다. 상위 창 이동·팝업·폼 전송은 막힌다
- `/metrics`는 여전히 `METRICS_TOKEN`으로 막고 Caddy가 밖에서 오는 요청을 404로 막는다. 관리자 요약 API는 관리자 로그인 없이는 403이다

## 7. 장애 복구 지표와 알림(2026-12-22)

사용자에게는 답이 나가지만 예비 경로가 대신하는 상태를 알림으로 드러낸다. 코드는 `api/core/dependency_metrics.py`·`host_metrics.py`·`readiness.py`, 시험은 `tools/test_resilience_metrics.py`.

| 알림 | 울리는 조건(초기값) | 먼저 볼 곳 |
|---|---|---|
| 자체 모델 대신 외부 모델이 답함 | 30분 동안 모델 호출 5건 이상, 그중 30% 초과 | RunPod Pod, `/health/llm` |
| 벡터 검색 실패로 BM25만 씀 | 30분 동안 검색 5건 이상, 그중 50% 초과 | embed 컨테이너, `/health/index` |
| 벡터 색인 없음 | 30분 계속 | 마지막 파이프라인의 `dense_index` |
| Neo4j·Supabase 호출 실패 | 15분 동안 5건 이상, 그중 30% 초과(접속·인증·5xx·429만) | Aura·Supabase 상태(일시 정지), 키 |
| API 준비 안 됨 | 10분 계속 | `/health/ready`의 `reason`, API 로그 |
| 디스크 / 메모리 | 여유 15% 미만 10분 / 5% 미만 15분 | docker 이미지, `data/`, 컨테이너 메모리 |
| 예약 작업이 제때 성공하지 못함 | 6시간 간격 수집 14시간, 매일 수집·알림 메일 26시간 넘게 성공 없음(2026-12-29 전에는 3시간). 23:30 다음 차례가 11:30이라 평소에도 12시간까지 벌어진다 | `data/pipeline/cron.log`·`alerts.log` |
| 공고 수집 2번 연속 실패 | 6시간 간격 수집이 연달아 2번 실패(2026-12-29 전에는 3번) | 마지막 실행의 `pipeline.log`에서 멈춘 단계 |
| 적재 미완료 | 7시간 계속(다음 수집이 한 번 다시 해 본 뒤) | 마지막 실행의 `report.json` |

- 처음부터 외부 모델이 먼저인 역할(`draft_example`·`form_fields`)은 전환으로 세지 않는다
- 요청이 적으면 비율 알림은 울리지 않는다. 그래서 새벽에 9B만 죽으면 요청이 5건 쌓일 때까지 알 수 없다
- 차단기 지표(`jiwongak_llm_breaker_open`)는 30초 뒤 닫힌 것으로 바뀌므로 알림에 쓰지 않고 보기만 한다
- 예약 작업·적재 지표는 배포 스크립트가 `data/pipeline/`에 남긴 기록을 읽는다. 기록이 아직 없으면 알림도 없다. 적용한 뒤 `data/pipeline/status/`에 파일 세 쌍이 생겼는지 한 번 확인한다
- 디스크·메모리는 API가 읽는 서버 전체 값이다. 서버나 API가 완전히 멈추면 "API 지표 수집 끊김"이 대신 울린다
- **지표가 끊기면 상태 알림은 끊기기 전 상태를 유지한다(`noDataState: KeepLast`, 2026-12-27).** 2026-12-26 장애 때는 API가 멈춰 지표가 끊기자 디스크·예약 작업 알림이 "해결됨"으로 왔다. 비율 알림은 요청이 적으면 값이 없는 것이 정상이라 그대로 "정상"으로 본다. 새 규칙은 아래 "알림 적용"을 해야 듣는다
- 관리자 메일은 따로 온다(서버 `.env`의 `PIPELINE_ALERT_TO`가 있어야 한다). 6시간 간격 수집은 2번째 연속 실패에 한 통, 그 뒤로는 매일 실행이 하루 한 통. 디스크 여유가 15% 아래면 하루 한 통. 메일 첫머리에 원인(어림)과 할 일이 있다

**상태 주소 셋의 차이**

| 주소 | 보는 것 | 쓰는 곳 |
|---|---|---|
| `/health/live` | 이벤트 루프가 도는지 | 멈춘 컨테이너 재시작 |
| `/health/ready` | 판정 엔진·데이터로 공고 하나를 실제로 판정할 수 있는지(아니면 503) | 배포·데이터 교체 확인 |
| `/health` | 프로세스 응답과 설정 유무 | 기존 확인 |

셋 다 Neo4j·Supabase·모델에 접속하지 않는다. 외부 장애로 정상 서버를 재시작하거나 배포를 막지 않기 위해서다.

**알림 적용(사용자가 한다).** §4의 4번과 같은 방법으로 `alert-rules.json`을 넣는다. PowerShell에서는 아래처럼 한다(토큰은 화면에 보이지 않게 입력한다. Grafana → Administration → Service accounts에서 Editor 토큰을 만든다).

```powershell
$stack = Read-Host "Grafana 주소(https://...grafana.net)"
$t = Read-Host "토큰" -AsSecureString
$t = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($t))
$body = [IO.File]::ReadAllBytes("$PWD\deploy\aws\grafana\alert-rules.json")
Invoke-RestMethod -Method Put -Uri "$stack/api/v1/provisioning/folder/jiwongak/rule-groups/jiwongak-api" -Headers @{Authorization="Bearer $t"; "X-Disable-Provenance"="true"} -ContentType "application/json; charset=utf-8" -Body $body
```

규칙 묶음 전체를 바꾸므로 Grafana 화면에서 직접 고친 문턱이 있으면 파일에 먼저 옮긴다.

## 8. 요청별 비용(2026-12-24)

사용자가 챗봇에 묻거나 신청 문서 초안을 부를 때마다 모델 비용을 어림해 한 줄로 남긴다. 코드는 `api/core/cost.py`, 단가는 `config/models.yaml`의 `pricing`이다.

| 항목 | 내용 |
|---|---|
| 남는 곳 | 서버 `data/reviews/request_cost.jsonl`(운영에서만 켜짐, 20MB를 넘으면 `.1`로 넘긴다), 지표 `jiwongak_request_cost_usd_total{feature,kind}`·`jiwongak_request_cost_requests_total{feature,priced}` |
| 한 줄에 든 것 | 시각, 임의 번호, 기능, 에이전트, 결과, 걸린 시간, 호출 수, 토큰, GPU 초, 비용(자체 호스팅·외부) |
| 넣지 않는 것 | 질문, 답, 공고 번호, 사용자 ID |
| 자체 호스팅 모델 | 그 요청에서 모델이 돌던 시간 × 시간당 $0.29(A5000). 겹쳐 돈 호출은 한 번만 센다 |
| 외부 모델(gpt-6-luna) | 토큰 × 단가. 캐시 할인은 빼지 않아 실제보다 크거나 같다 |
| 단가나 토큰을 모를 때 | 0으로 치지 않고 `priced=false`로 표시하고 평균에서 뺀다 |

보는 법(서버에서):

```bash
export API_IMAGE="$(cat .deploy_image)"
docker compose --env-file .env -f deploy/aws/docker-compose.yml exec -T api python -m tools.request_cost
```

**이 값은 청구서가 아니다.** 요청이 없을 때도 나가는 GPU 대여료, EC2, CPU 임베딩, 실패해서 버린 호출은 들어 있지 않다. 여러 요청이 몰리면 GPU를 나눠 쓴 몫을 빼지 않아 크게 나온다. 답이 끝나기 전에 연결이 끊긴 채팅은 남지 않는다. 공고 수집에서 쓰는 모델 비용도 여기에 없다.

## 9. 변경 이력

| 일자 | 내용 |
|---|---|
| 2026-12-02 | 처음 작성. 관리자 모니터링 화면·`GET /api/admin/monitoring`·`GRAFANA_DASHBOARD_URL`/`GRAFANA_EMBED_URL` |
| 2026-12-22 | §7 장애 복구 지표, 알림 9개, `/health/live`·`/health/ready` 추가 |
| 2026-12-24 | §8 요청별 비용 기록 추가 |
