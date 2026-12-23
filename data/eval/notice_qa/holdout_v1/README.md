# 공고 질의 확인용 문항 holdout_v1 (자격·제외)

v1 평가셋(`../v1`, 160문항)은 프롬프트·그래프 근거·덧붙임 규칙을 고칠 때 실패를 찾는 데 써 왔다. 같은 문항으로 효과를 재면 과적합을 가를 수 없어서, **v1에 없던 공고로 자격·제외 질문만** 따로 만들었다. 규칙을 고치는 데는 쓰지 않는다(확인 전용).

| 항목 | 내용 |
|---|---|
| 만든 날 | 2026-12-14 |
| 원천 | `data/cleaned/20261129`(v1과 같음). 읽기만 했다 |
| 공고 | v1 공고 40개를 뺀 모집 중 공고 20개. 시드 20261214 층화: K-Startup 8 · 기업마당 첨부 있음 7 · 첨부 없음 5. v1과 같은 크기 조건(청크 3~40개, 글자 합 20,000 이하)에 자격·제외 구역 청크가 있는 공고만. 그래프 조건 유무로는 고르지 않았다 |
| 질문 | 공고마다 답 있는 자격·제외 질문 2개(본인 상황을 말하고 되는지 묻는 질문 1 + 자격·제외를 묻는 질문 1). 자동 검사 탈락 3·유형 밖 2를 빼고 **40문항**(신청자격 32 · 제외대상 8). 답 없는 질문은 없다 |
| 초안 | gpt-6-luna(`config/models.eval.yaml` extract 역할). 답 쓰는 규칙은 v1 초안 규칙 문장을 그대로 썼다(질문 유형만 좁힘) |
| 자동 검사 | v1과 같음: 근거 청크가 그 공고 것인지, 인용문이 원문에 글자 그대로 있는지 |
| 사람 검수 | 2026-12-22 완료(`label_source=human_reviewed`): 통과 30 · 수정 10 · 삭제 0. Claude가 원문과 대조한 의견·수정안(`review_hints.jsonl`)을 사람이 확인하고 그대로 확정했다. AI 의견을 먼저 본 검수라 독립 검수가 아니다 |

## 주의

- 초안 모델이 공고 질의 답변·채점 모델과 같은 계열(gpt-6-luna)이다. v1은 Claude 초안 + 사람 검수였다.
- 2026-12-22 전에 낸 점수(`runs/`, 아래 결과)는 검수 전 정답 기준이다. 정답이 바뀐 문항은 H019·H025·H028·H029·H033·H034·H035·H037·H039·H040이다.

## 파일

| 파일 | 내용 |
|---|---|
| `notices.json` | 고른 공고 20개와 선택 조건·풀 크기 |
| `questions.jsonl` | 문항 40개(v1과 같은 필드, `qid` H001~) |
| `questions_draft.jsonl` | 검수 전 초안 원본 |
| `review_hints.jsonl` | 검수용 사전 의견과 수정안 |
| `review_sheet.csv`, `검수_holdout_v1.xlsx` | 검수 시트 |
| `draft_stats.json` | 초안 모델·토큰·탈락 수 |
| `runs/` | 2026-12-14 그래프 근거 끔·켬 각 3회 실행과 채점(`*_ragas.json`), 요약 `holdout_repeat_summary.json` |

## 다시 만들기·재기

```
uv run python tools/build_notice_qa_holdout.py select
MODELS_CONFIG=config/models.eval.yaml uv run python tools/build_notice_qa_holdout.py draft
MODELS_CONFIG=config/models.eval.yaml LLM_ALLOW_EXTERNAL_ANSWER=1 uv run python tools/eval_notice_qa.py run \
  --gold data/eval/notice_qa/holdout_v1/questions.jsonl --crag v2 [--graph] --out <결과>.json
MODELS_CONFIG=config/models.eval.yaml uv run python tools/eval_ragas.py judge <결과>.json
uv run python tools/graph_facts_repeat_compare.py --holdout
```

## 2026-12-14 결과

그래프 근거 + 덧붙임 규칙(`NOTICE_QA_GRAPH=1`), 검색 그래프 신호 4(운영과 같게), 끔·켬 각 3회. 정답 일치 0.906 → **0.970**(+0.064, 95% 구간 +0.013~+0.12), 근거 충실도 0.972 → 0.981. 자세한 내용은 `docs/evaluation/EVAL_그래프근거_GraphRAG_20261214.md` 4.3절.
