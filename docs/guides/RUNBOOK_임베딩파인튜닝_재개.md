# RUNBOOK 임베딩 파인튜닝 재개(EmbeddingGemma 2)

- 작성: 2026-12-06. 근거: `docs/ADR_001_임베딩모델_v0.2.md` 5절
- 도구: `tools/embedding_finetune.py`(시험 `tests/test_embedding_finetune.py`), 평가는 `tools/embedding_compare.py`

## 1. 어디까지 했나(2026-12-06)

| 단계 | 상태 | 결과 |
|---|---|---|
| sample | 끝 | 청크 5,351개(공고당 최대 4개, 공고 해시로 학습·검증 분리) |
| generate | 끝 | Pod vLLM Qwen3.5-35B-A3B(생각 모드 끔)로 청크마다 질의 2개. 질의 10,312개, 실패 150청크, 평가 질의와 글자가 겹쳐 버린 질의 36개. 47분, 입력 171만·출력 49만 토큰 |
| mine | 끝 | 기본 EmbeddingGemma 2로 hard negative를 골랐다. 평가 질의와 코사인 0.9 이상인 질의 138개를 버렸다. triplet 6,973개(학습 6,301·검증 672). 기본 모델의 정답 공고 상위 10 포함률 0.724 |
| train | 끝(2026-12-07) | 토큰 임베딩 표 고정, 배치 128·미니배치 8, 13.5분. 모델은 HF 비공개 `jiwongak-embeddinggemma-2-ft` |
| 색인·평가 | 끝(2026-12-07) | 키워드형 질의 40개에선 dense만 좋아졌고, 문장형을 더한 100개에선 2차 모델이 hybrid도 1위이고, RRF를 dense 8배로 바꾸면 0.681이다. 결과는 `docs/evaluation/ADR_001_임베딩모델_v0.8.md` 4~7절 |
| 2차(문장형) | 끝(2026-12-07) | `generate --style natural --tag natural` → `mine --tag natural` → `train --tag natural`. dense 1위(0.692). 평가 질의 100개·RRF dense 8배에서는 hybrid도 1위(0.681). 모델은 HF 비공개 `jiwongak-embeddinggemma-2-ft-nat`. 결과는 ADR-1 v0.7 5~7절. RAG 답변 단계 비교는 `docs/evaluation/EXP_RAG_임베딩5종_답변비교_v0.2.md` |

- 데이터는 HF 비공개 데이터셋 `jiwongak-embedding-finetune`(HF_TOKEN 주인 계정)에 올렸다. 로컬 사본은 `data/eval/embedding_finetune/`에 있다(커밋하지 않음).
- 같은 데이터셋에 평가 기록도 백업했다(2026-12-07): `eval/qrels/`(판정 v1_1·v1_2_embed·v1_3_ft·v1_4_ftnat·v2_sentence, 판정 로그 포함), `eval/results/`(4종·파인튜닝·문장형·RRF 교차검증 결과 JSON), `eval/mlflow/mlflow.db`(로컬 MLflow, run 48개), `logs/`(Pod 학습·생성·질의 임베딩 로그), `corpus/queries.jsonl`(평가 질의 108개: 일반 100 + 부정 8). 로컬 `data/eval`을 잃으면 여기서 되살린다.
- 파인튜닝 모델 두 개의 `model.safetensors` SHA-256은 Pod 원본과 HF가 같은 것을 확인했다.
- `triplets_top50.jsonl`은 처음 상위 50까지만 오답을 찾던 판(4,986개)이다. 비교용으로만 남겼다.

## 2. 새 Pod에서 이어 가기

1. RunPod에서 Pod를 만든다(사용자). 학습만 할 거면 vLLM 없이 PyTorch 템플릿도 된다. GPU 메모리를 다 쓸 수 있어 더 빠르다. vLLM 템플릿을 다시 쓰면 Pod id와 키가 바뀌므로 운영 `.env`의 VLLM_* 세 값을 다시 넣고 배포를 다시 돌린다.
2. SSH: TCP 22 포트를 열고 공개 키를 넣는다. vLLM 이미지에는 sshd가 없어 프록시 SSH로 들어가 설치한다.
3. Pod에서 환경을 준비한다(torch가 이미 있는 이미지 기준).

```
uv venv --system-site-packages /root/embenv
uv pip install -p /root/embenv -U "sentence-transformers>=6.1" transformers datasets huggingface_hub
uv pip uninstall -p /root/embenv torch torchvision torchaudio   # 시스템 torch를 쓴다(torchvision 짝 안 맞음 방지)
```

4. 도구를 올리고 데이터를 받는다. HF_TOKEN은 셸 환경 변수로만 넘기고 파일로 남기지 않는다.

```
mkdir -p /root/work/tools && scp tools/embedding_finetune.py root@<pod>:/root/work/tools/
cd /root/work && export EMBED_COMPARE_DIR=/root/work/cache EMBED_FT_DIR=/root/work/ft
HF_TOKEN=... /root/embenv/bin/python tools/embedding_finetune.py hf-pull
```

5. 학습한다. vLLM과 GPU를 나눠 쓰면(남는 메모리 약 13GB) 토큰 임베딩 표를 고정해야 한다. 고정하지 않으면 미니배치 16에서 메모리가 모자랐다(2026-12-07).

```
nohup /root/embenv/bin/python tools/embedding_finetune.py train --epochs 1 --batch 128 --mini-batch 8 --freeze-embeddings > train.log 2>&1 &
```

- 학습 전후 검증 지표(합성 검증 질의 672개 중 500개, 오답 청크 3,000개를 섞은 말뭉치)가 `train_stats.json`에 남는다. 모델은 `ft/models/embeddinggemma-2-ft/final`이다.

6. 평가한다(ADR-1과 같은 조건).
   - `embedding_compare.py`에 파인튜닝 모델 항목을 더한다(model_id는 위 final 경로, 접두어·bf16은 embeddinggemma-2와 같다).
   - `embed --device cuda`로 전체 17,779청크를 다시 색인한다.
   - 벡터를 로컬로 내려받는다.
   - 로컬에서 `evaluate --qrels-dir data/eval/retrieval/v1_2_embed`를 돈다. 새로 판정 없는 공고가 많으면 `augment pool/judge/qrels`를 한 번 더 돈다.
   - `log-mlflow`로 기록한다.
7. 결과를 ADR-1 v0.3에 적는다. 확정 조건은 hybrid nDCG@10 차이(대 OpenAI)의 95% 구간 하한이 0보다 큰 것이다.

## 3. 주의

- 평가 질의 40개(+부정 8)와 그 판정은 학습에 넣지 않는다. 누수 거르기는 generate(글자 2-gram 자카드 0.6)와 mine(코사인 0.9)에서 했다.
- 말뭉치는 평가 대상과 같은 모집 중 공고다. 운영도 같은 공고를 검색하므로 도메인 적응으로 본다. 결과에 이 점을 적는다.
- Pod 생성·중지·과금은 사용자가 한다.
