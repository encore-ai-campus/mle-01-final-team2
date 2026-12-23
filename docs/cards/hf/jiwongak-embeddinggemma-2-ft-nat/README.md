---
base_model: google/embeddinggemma-2
library_name: sentence-transformers
pipeline_tag: sentence-similarity
license: apache-2.0
language:
  - ko
tags:
  - sentence-transformers
  - sentence-similarity
  - feature-extraction
  - information-retrieval
  - korean
  - government-support-programs
---

# jiwongak-embeddinggemma-2-ft-nat

정부 지원사업 공고를 한국어 문장으로 찾는 검색용 임베딩 모델입니다. `google/embeddinggemma-2`를 지원사업 공고 검색에 맞춰 파인튜닝했습니다. 문장을 768차원 벡터로 바꿉니다.

A Korean retrieval embedding model for government support program notices, fine-tuned from `google/embeddinggemma-2`.

- 만든 곳: 지원각 프로젝트(팀 근거 it)
- 코드: https://github.com/encore-ai-campus/mle-01-final-team2

## 사용법

질문과 문서에 서로 다른 접두어가 붙습니다. `prompt_name`을 빼면 학습 때와 입력이 달라집니다.

```bash
pip install "sentence-transformers==6.3.0" "transformers==5.27.0" pillow torchvision
```

```python
from sentence_transformers import SentenceTransformer

model = SentenceTransformer("<계정>/jiwongak-embeddinggemma-2-ft-nat")

query = "서울에서 창업한 지 3년 된 회사가 받을 수 있는 지원"
docs = [
    "서울시 소재 업력 7년 이내 창업기업에 사업화 자금을 지원합니다.",
    "부산 지역 전통시장 상인을 위한 시설 개선 사업입니다.",
    "만 39세 이하 예비창업자를 위한 창업 교육 과정입니다.",
    "수출 중소기업의 해외 전시회 참가비를 지원합니다.",
    "농업인을 위한 스마트팜 설비 융자 안내입니다.",
]

q = model.encode([query], prompt_name="query", normalize_embeddings=True)
d = model.encode(docs, prompt_name="document", normalize_embeddings=True)
scores = (q @ d.T)[0]

for i in scores.argsort()[::-1]:
    print(f"{scores[i]:.3f}  {docs[i]}")
```

CPU에서 실행한 결과입니다(2026-12-23, 공개 전 로컬 가중치).

```text
0.476  서울시 소재 업력 7년 이내 창업기업에 사업화 자금을 지원합니다.
0.145  만 39세 이하 예비창업자를 위한 창업 교육 과정입니다.
-0.100  수출 중소기업의 해외 전시회 참가비를 지원합니다.
-0.116  부산 지역 전통시장 상인을 위한 시설 개선 사업입니다.
-0.137  농업인을 위한 스마트팜 설비 융자 안내입니다.
```

| 입력 | `prompt_name` | 실제로 붙는 글 |
|---|---|---|
| 질문 | `query` | `task: search result \| query: ` |
| 문서 | `document` | `title: none \| text: ` |

기본 EmbeddingGemma 2의 벡터와 섞어 쓸 수 없습니다. 모델을 바꾸면 문서를 모두 다시 색인하고 점수 문턱도 다시 정해야 합니다.

## 평가

지원사업 공고 검색 질문 100개로 잰 nDCG@10입니다. 높을수록 좋습니다.

| 모델 | 벡터 검색만 | BM25와 1:1로 섞음(RRF) |
|---|---:|---:|
| OpenAI `text-embedding-3-small` | 0.476 | 0.567 |
| EmbeddingGemma 2 기본 | 0.588 | 0.639 |
| **이 모델** | **0.683** | **0.654** |

BM25와 벡터의 비율을 1:8로 다시 맞추면 0.681입니다(교차검증). 이 모델에서는 섞는 것이 벡터만 쓰는 것보다 낫지 않았습니다.

CPU 서버(AWS t3.medium)에서 질문 하나에 284~322ms가 걸렸고 메모리는 약 1.0GB를 썼습니다.

## 학습

| 항목 | 값 |
|---|---|
| 데이터 | 문장형 질문·정답 공고 조각·헷갈리는 오답 조각 묶음 7,384개(학습 6,679개) |
| 손실 함수 | CachedMultipleNegativesRankingLoss |
| 설정 | 1 epoch, 배치 128(미니배치 8), 학습률 2e-5, bf16, 최대 512토큰, 토큰 임베딩 고정 |
| 시간 | GPU 1개로 14.6분 |

질문은 Qwen3.5-35B-A3B가 공고를 보고 만들었습니다. 공고 원문은 기업마당과 K-Startup에서 모았습니다. 이 저장소에는 학습 데이터가 없습니다.

## 한계

- 평가 정답을 언어 모델이 두 번 판정해 만들었고, 사람은 아직 확인하지 않았습니다.
- 학습 질문도 언어 모델이 만들어 실제 사용자의 질문과 다를 수 있습니다.
- 지원사업 공고 밖의 문서에서는 재지 않았습니다.
- 비슷한 글을 찾을 뿐 신청 자격을 판단하지 않습니다. 결과는 공고 원문에서 확인하세요.

## 라이선스

기본 모델과 같은 Apache-2.0입니다. 기본 모델의 가중치를 파인튜닝으로 바꿨습니다. 공고 원문의 권리는 각 기관에 있습니다.
