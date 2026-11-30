"""SQL 대 온톨로지 정확도 비교(tools/graphrag/compare_accuracy.py)의 순수 부분 시험. DB 없이 돈다.

실행: python -m unittest tools.test_compare_accuracy -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from graphrag import compare_accuracy as ca  # noqa: E402
from graphrag.evaluator import SAT, UNK, UNSAT  # noqa: E402

NAT = ca.cn.NATIONWIDE


class TruthTests(unittest.TestCase):
    def test_prefix_uses_digit_positions(self):
        self.assertEqual(ca.code_prefix("5000000000"), "50")  # 뒤 0만 떼면 '5'가 되어 강원(51)·전북(52)과 섞인다
        self.assertEqual(ca.code_prefix("4111000000"), "4111")  # 수원시는 일반구를 품는다
        self.assertEqual(ca.code_prefix("4111100000"), "41111")
        self.assertEqual(ca.code_prefix("1111000000"), "1111")
        self.assertIsNone(ca.code_prefix(None))
        self.assertIsNone(ca.code_prefix("GROUP"))

    def test_truth_status(self):
        t = ca.truth_status
        self.assertEqual(t("4111100000", NAT, None), SAT)
        self.assertEqual(t("4111100000", "R:41", "4100000000"), SAT)  # 구 사용자, 시도 공고
        self.assertEqual(t("4111100000", "R:4111", "4111000000"), SAT)  # 구 사용자, 시 공고
        self.assertEqual(t("5113000000", "R:50", "5000000000"), UNSAT)  # 강원 사용자, 제주 공고
        self.assertEqual(t("4100000000", "R:4111", "4111000000"), UNK)  # 시도 사용자, 시 공고
        self.assertEqual(t(None, "R:41", "4100000000"), UNK)
        self.assertIsNone(t("4100000000", "REGION_GROUP:X", None))  # 묶음은 정답 없음


class ScoreTests(unittest.TestCase):
    def test_perfect_and_flat(self):
        truth = [SAT, SAT, UNSAT, UNSAT]
        s = ca.scores(truth, truth)
        self.assertEqual((s["accuracy"], s["macro_f1"], s["kappa"]), (1.0, 1.0, 1.0))
        flat = ca.scores(truth, [SAT, UNSAT, UNSAT, UNSAT])  # 계층 없는 SQL처럼 충족 하나를 놓침
        self.assertEqual(flat["accuracy"], 0.75)
        self.assertEqual(flat["eligible_region_search"], {"precision": 1.0, "recall": 0.5, "f1": 0.6667})
        self.assertEqual(flat["confusion_truth_to_pred"][SAT][UNSAT], 1)
        self.assertEqual(flat["kappa"], 0.5)

    def test_absent_label_not_in_macro(self):
        s = ca.scores([SAT, UNSAT], [SAT, UNSAT])
        self.assertIsNone(s["per_label"][UNK]["f1"])
        self.assertEqual(s["macro_f1"], 1.0)


if __name__ == "__main__":
    unittest.main()
