"""eval_gate 비교 규칙 시험(가짜 결과만 쓴다). 실행: python -m unittest tools.test_eval_gate"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from eval_gate import compare, summary_md  # noqa: E402

BASE = {"data_today": "2026-11-29", "preflight_errors": ["OLD"], "rules": {"f1_floor": 0.10, "f1_max_drop": 0.02},
        "extraction": {"micro_f1": 0.12, "case_count": 2, "per_case_f1": {"N1": 0.5, "N2": 0.0}},
        "missing_gold_notices": [], "verdicts": {"p0|N1": "NEEDS_CHECK", "p0|N2": "NOT_ELIGIBLE", "p1|N1": "ELIGIBLE"},
        "eligible_total": {"p0": 0, "p1": 1}}


def cur(**changes):
    c = copy.deepcopy(BASE)
    for k, v in changes.items():
        c[k] = v
    return c


class GateTests(unittest.TestCase):
    def test_same_result_passes_and_old_preflight_is_only_a_warning(self):
        r = compare(cur(), BASE)
        self.assertTrue(r["passed"])
        self.assertTrue(any("OLD" in w for w in r["warn"]))

    def test_floor_and_drop(self):
        low = cur(extraction={**BASE["extraction"], "micro_f1": 0.09})
        r = compare(low, BASE)
        self.assertFalse(r["passed"])
        self.assertEqual(len(r["fail"]), 2)  # 하한 미만 + 하락폭 초과
        small = cur(extraction={**BASE["extraction"], "micro_f1": 0.105})
        self.assertTrue(compare(small, BASE)["passed"])  # 하락 0.015는 허용

    def test_new_eligible_fails_but_safer_change_only_warns(self):
        r = compare(cur(verdicts={**BASE["verdicts"], "p0|N1": "ELIGIBLE"}), BASE)
        self.assertFalse(r["passed"])
        self.assertEqual([c["case"] for c in r["changes"] if c["unsafe"]], ["p0|N1"])
        r = compare(cur(verdicts={**BASE["verdicts"], "p1|N1": "NEEDS_CHECK"}), BASE)
        self.assertTrue(r["passed"])
        self.assertTrue(any("판정 변화 1건" in w for w in r["warn"]))
        self.assertIn("p1|N1", summary_md(r))

    def test_eligible_total_increase_fails(self):
        self.assertFalse(compare(cur(eligible_total={"p0": 3, "p1": 1}), BASE)["passed"])

    def test_completeness(self):
        self.assertFalse(compare(cur(preflight_errors=["OLD", "NEW"]), BASE)["passed"])
        self.assertFalse(compare(cur(missing_gold_notices=["N9"]), BASE)["passed"])
        self.assertFalse(compare(cur(verdicts={"p0|N1": "NEEDS_CHECK"}), BASE)["passed"])
        self.assertFalse(compare(cur(extraction={**BASE["extraction"], "case_count": 1}), BASE)["passed"])
        self.assertFalse(compare(cur(extraction=None), BASE)["passed"])


if __name__ == "__main__":
    unittest.main()
