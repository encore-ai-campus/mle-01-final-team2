"""RRF 전후 비교(tools/eval_rrf_arms.py): 판정 없는 공고를 뺀 Recall@k, 판정 없는 질의 제외, 짝 차이(데이터 없이)."""
from __future__ import annotations

import unittest

from tools import eval_rrf_arms as R

QREL = {"A": 2, "B": 0, "C": 1, "D": None}  # D는 판정 없음


class RecallTests(unittest.TestCase):
    def test_recall_skips_unjudged_before_cutting(self):
        ranked = ["X", "D", "B", "A", "C"]  # X·D는 판정 없음 → 빼면 B, A, C
        self.assertEqual(R.recall_at(ranked, QREL, 1), 0.0)
        self.assertEqual(R.recall_at(ranked, QREL, 2), 0.5)
        self.assertEqual(R.recall_at(ranked, QREL, 3), 1.0)

    def test_recall_none_without_relevant(self):
        self.assertIsNone(R.recall_at(["B"], {"B": 0}, 10))


class ScoreTests(unittest.TestCase):
    def test_query_without_judgments_is_excluded_everywhere(self):
        row = R.score_query(["A", "B"], {})
        self.assertEqual(set(row), set(R.METRICS))
        self.assertTrue(all(v is None for v in row.values()))

    def test_summarize_means_and_pairs(self):
        good = R.score_query(["A", "C", "B"], QREL)
        bad = R.score_query(["B", "C", "A"], QREL)
        per = {"bm25": {"q1": bad, "q2": R.score_query([], {})}, "rrf": {"q1": good, "q2": R.score_query([], {})}}
        s = R.summarize(per)
        self.assertEqual(s["arms"]["rrf"]["n_scored"], 1)
        self.assertEqual(s["arms"]["rrf"]["mrr"], 1.0)
        self.assertEqual(s["arms"]["bm25"]["mrr"], 0.5)
        d = s["paired"]["rrf - bm25"]["ndcg@10"]
        self.assertEqual((d["n"], d["wins"], d["losses"]), (1, 1, 0))
        self.assertGreater(d["mean"], 0)


if __name__ == "__main__":
    unittest.main()
