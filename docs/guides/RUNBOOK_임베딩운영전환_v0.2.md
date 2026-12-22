# RUNBOOK 임베딩 운영 전환: OpenAI → 파인튜닝 EmbeddingGemma 2 v0.2

- v0.1(2026-12-08): 처음 작성
- v0.2(2026-12-08): 운영 서버 준비(모델·색인 올림)와 서버 시험 결과를 넣었다. 이미지에 pillow·torchvision을 더했다. 전환(.env 변경 + 배포)은 아직 하지 않았다
- **2026-12-11 운영 전환 완료**(사용자 결정, 팀 검토 전). 결과는 8절
- 사용자 결정(2026-12-08, 팀 검토 전): ADR-1 8절의 교체 후보로 운영 전환을 준비한다

## 1. 무엇이 바뀌나

| 항목 | 지금 | 전환 뒤 |
|---|---|---|
| 임베딩 모델 | OpenAI `text-embedding-3-small` 512차원 | `blanden77/jiwongak-embeddinggemma-2-ft-nat` 768차원(파인튜닝 2차, 비공개) |
| 질의 임베딩 위치 | OpenAI API | 운영 서버 안의 CPU 임베딩 서버(`embed` 컨테이너, fp32) |
| 접두어 | 없음 | 질의 `task: search result \| query: `, 문서 `title: none \| text: ` |
| RRF | k=60, BM25:Dense = 1:1 | k=30, 1:8 |
| 문서 색인 | `data/index/dense_text-embedding-3-small_512/` | `data/index/dense_blanden77_jiwongak-embeddinggemma-2-ft-nat_768/`(GPU에서 bf16으로 만듦, 36,618청크) |

- **접두어와 RRF는 모델 이름에 묶여 있다.** `config/models.yaml`의 `embedding.models`가 정한다. 그래서 `.env`에서 `EMBED_MODEL`만 바꾸면 접두어와 RRF가 같이 바뀐다
  - 환경변수로 덮어쓸 수 있다: `EMBED_QUERY_PREFIX`, `EMBED_DOC_PREFIX`, `RAG_RRF_K`, `RAG_RRF_W_BM25`, `RAG_RRF_W_DENSE`
- **색인 meta의 `doc_prefix`가 설정과 다르면 Dense를 끄고 BM25만 쓴다.** 접두어 없이 만든 색인을 접두어 질의로 검색하는 사고를 막는다
- **임베딩 서버가 죽었거나 모델을 올리는 중이면(약 30~60초) API는 BM25만 쓴다.** 서비스는 멈추지 않는다
- **관리자 화면의 검색 상태(`status`)에 `rrf`가 새로 보인다.** 전환 뒤 확인할 때 쓴다

## 2. 확인한 것(2026-12-08, 노트북)

- **CPU 임베딩 서버와 GPU 색인이 같은 공간이다.** 서버가 CPU에서 만든 문서 벡터와 GPU 색인 벡터의 코사인은 0.9995~0.9998이었다(무작위 8개)
- **운영 코드 경로 그대로 검색 품질을 쟀다.** API와 같은 `hybrid.from_env` → 임베딩 서버 → RRF k30·1:8 경로다. 질의는 v1의 일반 질의 40개(`data/eval/retrieval/v1/queries.jsonl`), 정답은 v2_sentence qrels를 썼다. 문장형 질의(S01~S60)는 넣지 않았다

| 방식 | nDCG@10 |
|---|---|
| 하이브리드 k30·1:8(전환 설정) | **0.693** |
| 하이브리드 k60·1:1 | 0.662 |
| BM25만 | 0.604 |

- 노트북 기준 질의 하나에 0.17~0.24초 걸렸다. t3.medium에서는 약 0.3초다(EXP_CPU임베딩_속도측정 3.1)
- 이 숫자는 질의 40개짜리 점검이다. 공식 비교는 ADR-1 8절의 질의 100개 교차검증(0.681)이다

## 3. 운영 서버에서 확인한 것(2026-12-08, t3.medium)

- 시험 컨테이너를 따로 띄워 API 컨테이너 안에서 불렀다. `.env`와 API 설정은 바꾸지 않았다
- **모델 적재:** 3.6~3.8초. 첫 요청은 3.5초 걸려서 서버가 뜰 때 한 번 미리 돌리게 했다
- **질의 하나:** 284~322ms(워밍업 뒤)
- **긴 문서 4건(같은 글자를 되풀이한 약 1,900자, 최악에 가까운 길이):** 8.4초. 하루 신규 청크 최대 약 440건이면 약 15분이다
- **CPU 벡터와 운영에 올린 GPU 색인의 코사인:** 0.9993~0.9998(6개)
- **메모리:** 임베딩 서버 약 1.0GB, API 약 0.35GB. 서버 전체 가용 약 2.9GB
- **처음 빌드에서 모델을 못 올렸다.** EmbeddingGemma 2 설정은 텍스트만 써도 이미지·영상 전처리기를 불러오기 때문이다. 그래서 pillow와 torchvision(CPU판)을 이미지에 넣었다
- 시험 컨테이너는 지웠다

## 4. 서버 준비(전환 전에 한 번)

- **2026-12-08 현재 1·2는 했다.** 모델과 색인을 운영 서버에 올렸다(전송 해시 일치, 전송 버킷 파일은 지웠다). 이미지는 pillow·torchvision을 넣은 판으로 다시 빌드해야 한다

1. **모델 파일을 올린다.** HF의 비공개 모델을 받아 `~/jiwongak/data/models/jiwongak-embeddinggemma-2-ft-nat/`에 둔다(약 1.1GB)
   - 서버에는 HF 토큰을 두지 않는다. 노트북에서 받아 전송 버킷(presigned URL)으로 옮긴다
   - `.cache` 폴더는 빼도 된다
2. **색인을 올린다.** `data/index/dense_blanden77_jiwongak-embeddinggemma-2-ft-nat_768/`(약 60MB)
   - 같은 파일이 HF 데이터셋 `blanden77/jiwongak-embedding-finetune`의 `index/` 아래에도 있다
3. **임베딩 서버 이미지를 빌드하고 띄워 본다.** `.env`는 아직 바꾸지 않는다

   ```bash
   cd ~/jiwongak
   docker compose --env-file .env -f deploy/aws/docker-compose.yml --profile embed build embed
   docker compose --env-file .env -f deploy/aws/docker-compose.yml --profile embed up -d embed
   # API 컨테이너 안에서 임베딩 서버가 보이는지
   docker exec jiwongak-prod-api-1 python -c "import urllib.request,json;print(json.load(urllib.request.urlopen('http://embed:8080/health')))"
   ```

## 5. 전환

1. 서버 `.env`에서 아래를 바꾼다(값은 문서에 적지 않는다. 키가 아닌 설정값만)
   - `COMPOSE_PROFILES`에 `embed`를 더한다(예: `monitoring,embed`)
   - `EMBED_BASE_URL=http://embed:8080/v1`
   - `EMBED_MODEL=blanden77/jiwongak-embeddinggemma-2-ft-nat`
   - `EMBED_DIM=768`
   - `EMBED_API_KEY`는 비운다(임베딩 서버는 내부망이라 키를 검사하지 않는다. 비우면 `VLLM_API_KEY`가 대신 가는데 내부망이라 괜찮다)
2. **배포 워크플로(deploy-aws)를 다시 돌린다.** `compose up`만 하면 옛 설정으로 뜬다
3. 확인
   - 관리자 화면 → 시스템 상태에서 검색이 `dense: true`, 모델 이름이 ft-nat, `rrf`가 `{k: 30, w_bm25: 1, w_dense: 8}`인지 본다
   - 검색·챗봇을 몇 번 돌려 본다. `last_error`가 비어 있어야 한다
   - `docker stats`로 메모리를 본다. API + 임베딩 서버가 3.8GB 안에 들어가야 한다
4. **색인에 빠진 새 청크를 채운다.** 색인을 만든 뒤 들어온 청크는 Dense 검색에서 빠져 있다. 밤 파이프라인(`dense_index` 단계)이 임베딩 서버를 불러 채운다. 바로 채우려면 아래를 돌린다

   ```bash
   docker compose --env-file .env -f deploy/aws/docker-compose.yml run --rm pipeline python -m agent.rag.build_index
   ```

## 6. 되돌리기

- 서버 `.env`의 `EMBED_BASE_URL`·`EMBED_MODEL`·`EMBED_DIM`·`EMBED_API_KEY`를 앞 값으로 되돌린다. 그런 뒤 배포 워크플로를 다시 돌린다
- OpenAI 색인(`dense_text-embedding-3-small_512/`)은 지우지 않고 둔다. 되돌리면 그대로 쓴다
- 밤 파이프라인은 지금 설정된 모델의 색인만 갱신한다. 전환 기간이 길어지면 OpenAI 색인은 그만큼 낡는다. 되돌린 뒤 첫 밤 파이프라인이 바뀐 청크만 다시 임베딩한다

## 7. 위험

- **메모리:** t3.medium(3.8GB)에 API(0.7~1.25GB)와 임베딩 서버(평소 1.8GB, 최고 2.5GB)가 같이 뜬다. 밤 파이프라인(상한 1.2GB)이 겹치면 빠듯하다. 임베딩 서버의 상한은 2.6GB다
- **CPU 크레딧:** t3는 크레딧이 바닥나면 vCPU당 20%로 묶인다. 그때는 질의 p95가 2.6초까지 늘어난다(EXP_CPU임베딩_속도측정 3.1). CloudWatch `CPUCreditBalance`를 본다
- **새 청크 임베딩:** CPU로 하루 최대 약 440건이면 약 15분이다(운영 서버 측정, 긴 청크 기준). 전체 재색인(3.6만 청크)은 CPU로 약 12.5시간이라 GPU(RunPod)에서 `tools/reindex_local_embed.py`로 한다

## 8. 전환 기록(2026-12-11)

- **전환 전 문제:** 12-09부터 3일 동안 밤 파이프라인의 색인 단계가 경고로 끝났다(`PermissionError: /app/data/index/.dense_...`). 12-08에 노트북에서 색인을 올릴 때 `data/index` 폴더의 소유자가 Windows 사용자 번호(197609)로 들어가, 컨테이너(1000:1000)가 임시 폴더를 만들지 못했다. 서비스는 멈추지 않았고, 새 청크만 Dense에서 빠졌다
  - 고침: `sudo chown 1000:1000 data/index`. **색인·모델을 서버에 올린 뒤에는 소유자를 꼭 확인한다**(`stat -c '%u:%g' data/index data/index/*`)
- **전환:** 서버 `.env`를 백업(`.env.bak-20261211-embed`)하고 5절의 다섯 줄을 바꾼 뒤 배포 워크플로를 다시 돌렸다. 임베딩 서버는 7.3초 만에 모델을 올렸다
- **색인 채우기:** `build_index`로 새 청크 198개를 CPU에서 임베딩했다(102초). 지금 청크는 25,065개다(마감 공고를 보관으로 옮겨 12-08의 36,618개보다 적다)
- **API를 한 번 더 다시 띄웠다.** API는 시작할 때 색인을 읽는다. 배포 직후에 읽은 것은 채우기 전 색인이었다. 그래서 **색인을 채운 뒤에 API를 다시 띄워야 한다**
- **확인(`GET /health/index`, 공개):** `dense: true`, `chunks 25,065 = indexed 25,065`, 모델 ft-nat 768차원, `rrf {k: 30, w_bm25: 1, w_dense: 8}`, `last_error: null`
- **메모리:** API 약 0.46GB, 임베딩 서버 약 1.2GB(상한 2.5GB). 서버 가용 약 2GB
- **되돌리기:** `.env.bak-20261211-embed`를 `.env`로 되돌리고 배포 워크플로를 다시 돌린다(6절). OpenAI 색인은 12-11 09:17까지 채워 두었다
