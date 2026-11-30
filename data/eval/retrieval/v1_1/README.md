# 검색 평가셋 v1.1 (qrels 보강)

사용자 결정(2026-11-30, 팀 검토 전). v1(`../v1/`)은 그대로 두고 판정 쌍만 더했다. 질의·나누기는 v1과 같다.

- 왜: v1 판정 풀은 11-29 builtin 첨부 텍스트의 bm25·dense 상위 20에서 만들었다. kordoc 텍스트로 바꾸자 판정 없는 공고가 상위에 올라와(rrf 상위 10의 16%) 비교가 한쪽에 불리했다.
- 무엇을 더했나: builtin·kordoc·청크 수정본 각각에서 bm25·dense 상위 20 ∪ rrf 상위 10을 뽑아 v1에 없는 쌍 468개(`pool_new.jsonl`의 `found_by`)를 v1과 같은 판사(gpt-6-luna)·같은 A/B 방식으로 판정했다(`judge_log.jsonl`).
- 합치기: A/B가 같으면 그 값, 다르면 판정 없음(28쌍, `review_queue.csv`). 사람이 `human_labels.csv`(qid·notice_id·label)를 채우고 `augment-qrels`를 다시 돌리면 사람 값이 이긴다. v1에 있던 쌍은 바꾸지 않는다.
- 새 쌍의 A/B 일치율 0.942(kappa 0.872). 판정 분포와 토큰은 `qrels_stats.json`.

```powershell
python tools/retrieval_eval.py augment-pool --tag kordoc   # 지금 정리층·색인 기준 새 쌍
python tools/retrieval_eval.py augment-judge
python tools/retrieval_eval.py augment-qrels
$env:RETRIEVAL_QRELS_DIR="data/eval/retrieval/v1_1"; python tools/eval_mlflow.py --suite retrieval --label kordoc
```
