import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import dense_min_sweep as dm  # noqa: E402


def row(qid, kind, p1, p2=(), mode="hybrid"):
    hits = lambda xs: [{"notice_id": n, "dense": d} for n, d in xs]  # noqa: E731
    return {"qid": qid, "kind": kind, "mode1": mode, "mode2": mode, "pass1": hits(p1), "pass2": hits(p2)}


class DecideTests(unittest.TestCase):
    def test_answers_when_first_pass_clears_threshold(self):
        d = dm.decide(row("Q1", "normal", [("A", 0.6), ("B", 0.4)]), 0.5)
        self.assertTrue(d["answered"])
        self.assertFalse(d["rewritten"])
        self.assertEqual(d["kept"], ["A"])

    def test_rewrite_rescues_then_abstains(self):
        r = row("Q1", "normal", [("A", 0.45)], [("B", 0.55)])
        self.assertEqual(dm.decide(r, 0.5)["kept"], ["B"])
        self.assertTrue(dm.decide(r, 0.5)["rewritten"])
        self.assertFalse(dm.decide(r, 0.6)["answered"])

    def test_bm25_mode_never_counts_as_evidence(self):
        self.assertFalse(dm.decide(row("Q1", "normal", [("A", None)], mode="bm25"), 0.3)["answered"])


class EvaluateTests(unittest.TestCase):
    def test_abstain_f1_and_false_abstain(self):
        rows = [row("N1", "negative", [("X", 0.52)]), row("Q1", "normal", [("A", 0.58)]), row("Q2", "normal", [("B", 0.54)])]
        qrels = {"Q1": {"A": 2}, "Q2": {"B": 1, "C": 1}}
        low, high = dm.evaluate(rows, qrels, 0.50), dm.evaluate(rows, qrels, 0.53)
        self.assertEqual(low["abstain"]["f1"], 0.0)
        self.assertEqual(high["correct_abstain"], 1)
        self.assertEqual(high["false_abstain"], 0)
        self.assertEqual(high["abstain"]["f1"], 1.0)
        self.assertEqual(high["evidence"], dm.prf(2, 0, 1))  # A·B 맞힘, C 놓침

    def test_pick_prefers_f1_then_fewer_false_abstains(self):
        res = [{"t": 0.5, "abstain": {"f1": 0.5}, "false_abstain_rate": 0.0, "evidence": {"f1": 0.3}},
               {"t": 0.6, "abstain": {"f1": 0.8}, "false_abstain_rate": 0.2, "evidence": {"f1": 0.2}},
               {"t": 0.56, "abstain": {"f1": 0.6}, "false_abstain_rate": 0.0, "evidence": {"f1": 0.25}}]
        self.assertEqual(dm.pick(res)["t"], 0.56)  # 0.6은 잘못 거절 5% 초과라 뺀다


if __name__ == "__main__":
    unittest.main()
