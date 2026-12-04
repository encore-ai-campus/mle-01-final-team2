"""tools/crag_variance.py의 순수 함수 시험(모델·DB·파일 없이)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import crag_variance as cv  # noqa: E402


def row(top, kept=(), reason=None, outcome="answered", answer="", rewrites=0, labels=None):
    return {"top_chunks": list(top), "kept": list(kept), "reason_code": reason, "outcome": outcome, "answer": answer,
            "rewrites": rewrites, "grades_first": labels or [], "mode": "hybrid"}


class PureFunctions(unittest.TestCase):
    def test_jaccard(self):
        self.assertEqual(cv.jaccard([], []), 1.0)
        self.assertAlmostEqual(cv.jaccard(["a", "b"], ["b", "c"]), 1 / 3)

    def test_text_similarity(self):
        self.assertEqual(cv.text_ratio("같다", "같다"), 1.0)
        self.assertLess(cv.text_ratio("지원 금액은 1억", "신청 방법은 온라인"), 0.5)
        self.assertEqual(cv.token_jaccard("금액 1억 [A#x:0]", "금액 1억 [B#y:1]"), 1.0)  # 인용 표시는 빼고 본다

    def test_max_rank_shift(self):
        self.assertEqual(cv.max_rank_shift([["a", "b", "c"], ["a", "b", "c"]]), 0)
        self.assertEqual(cv.max_rank_shift([["a", "b", "c"], ["c", "b", "a"]]), 2)

    def test_identical_runs_are_stable(self):
        runs = [row(["N1#s:0", "N2#s:0"], ["N1"], answer="답 [N1#s:0]")] * 3
        s = cv.question_stats(runs)
        self.assertEqual(s["retrieval"]["chunk_jaccard"]["mean"], 1.0)
        self.assertFalse(s["retrieval"]["set_changed"])
        self.assertFalse(s["grade"]["abstain_flip"])
        self.assertFalse(s["grade"]["kept_changed"])
        self.assertTrue(s["answer"]["exact_same"])
        self.assertEqual(s["answer"]["len_sd"], 0.0)
        self.assertEqual(cv.instability(s), 0.0)

    def test_flip_detection(self):
        lab = lambda x: [{"chunk_id": "N1#s:0", "label": x}]  # noqa: E731
        runs = [row(["N1#s:0", "N2#s:0"], ["N1"], answer="가 [N1#s:0]", labels=lab("relevant")),
                row(["N2#s:0", "N1#s:0"], [], reason="NO_EVIDENCE", outcome="held", rewrites=1, labels=lab("irrelevant")),
                row(["N1#s:0", "N3#s:0"], ["N1"], answer="나 [N1#s:1]", labels=lab("relevant"))]
        s = cv.question_stats(runs)
        self.assertTrue(s["retrieval"]["set_changed"])
        self.assertTrue(s["retrieval"]["order_changed"])
        self.assertTrue(s["grade"]["abstain_flip"])
        self.assertTrue(s["grade"]["kept_changed"])
        self.assertTrue(s["grade"]["rewrite_flip"])
        self.assertAlmostEqual(s["grade"]["label_agreement"], 0.0)
        self.assertEqual(s["answer"]["answered_runs"], 2)
        self.assertTrue(s["answer"]["cite_changed"])
        self.assertFalse(s["answer"]["exact_same"])
        summ = cv.summarize({"Q1": s, "Q2": cv.question_stats([row(["N1#s:0"], ["N1"], answer="x")] * 2)})
        self.assertEqual(summ["grade"]["abstain_flip_share"], 0.5)
        self.assertEqual(summ["grade"]["abstain_flip_qids"], ["Q1"])
        self.assertEqual(summ["answer"]["questions_compared"], 2)
        self.assertGreater(cv.instability(s), 3.0)

    def test_mean_sd(self):
        m = cv.mean_sd([0.5, None, 0.7])
        self.assertAlmostEqual(m["mean"], 0.6)
        self.assertAlmostEqual(m["sd"], 0.1)
        self.assertEqual(cv.mean_sd([None])["mean"], None)


if __name__ == "__main__":
    unittest.main()
