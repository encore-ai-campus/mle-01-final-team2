# 모델 카드 · 검색 임베딩 `jiwongak-embeddinggemma-2-ft-nat`

- 작성: 2026-12-21. 근거 문서의 숫자를 한 장으로 모았다. 새 측정은 없다
- 상태: 운영 사용 중(2026-12-11 전환, OpenAI `text-embedding-3-small` 대체). 사용자 결정, **팀 검토 전**
- 근거: [ADR-1 v0.8](../evaluation/ADR_001_임베딩모델_v0.8.md), [운영 전환 RUNBOOK v0.2](../guides/RUNBOOK_임베딩운영전환_v0.2.md), [파인튜닝 재개 RUNBOOK](../guides/RUNBOOK_임베딩파인튜닝_재개.md), [CPU 속도 측정](../evaluation/EXP_CPU임베딩_속도측정_v0.1.md)

## 하는 일

- 공고 청크와 질문을 768차원 벡터로 바꿔 하이브리드 검색(BM25 + 벡터, RRF)의 벡터 쪽을 맡는다
- 운영 설정: 질의 접두어 `task: search result | query: `, 문서 접두어 `title: none | text: `, RRF k=30·BM25:벡터 = 1:8
- 하지 않는 일: 답 생성·판정. 검색 후보만 낸다

## 학습

| 항목 | 값 |
|---|---|
| 베이스 | EmbeddingGemma 2(약 271M) |
| 방식 | 2차 파인튜닝(문장형 질의). CachedMultipleNegativesRankingLoss, 배치 128·미니배치 8, lr 2e-5, 1 epoch, bf16, 최대 512토큰, 토큰 임베딩 표 고정 |
| 데이터 | LLM으로 만든 문장형 질의와 hard negative(5~200위) triplet 7,384개(학습 6,679). 비공개 |
| 장비·시간 | GPU 서버 14.6분 |
| 산출물 | HF 비공개 `blanden77/jiwongak-embeddinggemma-2-ft-nat`, 색인·평가 기록 백업은 HF 데이터셋 `blanden77/jiwongak-embedding-finetune` |
| 도구 | `tools/embedding_finetune.py`, `tools/embedding_compare.py` |

## 평가(질의 100개, nDCG@10)

| 모델 | dense | hybrid(1:1) | RRF 재조정 교차검증 |
|---|---|---|---|
| OpenAI `text-embedding-3-small`(이전 운영) | 0.476 | 0.567 | – |
| EmbeddingGemma 2 기본 | 0.588 | 0.639 | – |
| **파인튜닝 2차(이 모델)** | **0.683** | 0.654 | **0.681** |

- 이전 운영 대비 +0.113, 교차검증 − 운영 설정 +0.027 [95% 구간 +0.005, +0.047], 60승 4무 36패
- 운영 서버(t3.medium CPU) 질의 하나 284~322ms, 메모리 약 1.0GB. CPU 벡터와 GPU 색인 코사인 0.9993~0.9998

## 한계

- 정답(qrels)이 LLM 판사 2회 판정이다(A/B 일치 0.90 안팎, 카파 0.82~0.88). 엇갈린 판정은 사람 검토 전이다
- 학습 질의도 LLM이 만들었다. 실제 사용자 질문 분포와 다를 수 있다
- 유사도 분포가 OpenAI 임베딩과 달라 문턱값을 다시 맞춰야 했다: 공고 질의 근거 문턱 0.44(12-14), 추천 '맞는 공고 없음' 문턱 0.47(12-21, [재측정](../evaluation/EVAL_추천_맞는공고없음_문턱_ftnat_20261221.md))
- 임베딩 서버가 죽거나 모델을 올리는 중이면 BM25만으로 검색한다(서비스는 계속)
- 되돌리기: 서버 `.env.bak-20261211-embed`와 `deploy-aws` 재실행
