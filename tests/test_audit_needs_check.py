"""Diagnostic counts must distinguish leaves from actual notice blockers."""
import importlib.util
from pathlib import Path
import unittest
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location("audit_needs_check", Path(__file__).resolve().parents[1] / "tools/audit_needs_check.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class DiagnosticTests(unittest.TestCase):
    def result(self, status="UNKNOWN", logic="OR", source="gold", reasons=None, basis="explicit"):
        return {"verdict": "NEEDS_CHECK", "reasons": reasons or ["REQ_UNPARSED", "UNKNOWN_CONDITION"],
                "conditions": [SimpleNamespace(cond_id="c1", status="UNKNOWN", reason="업력 미입력"),
                               SimpleNamespace(cond_id="c2", status="SATISFIED", reason="ok")],
                "requirements": [{"status": status, "logic": logic, "source": source,
                                  "logic_basis": basis, "cond_ids": ["c1", "c2"]}]}

    def test_satisfied_or_unknown_leaf_does_not_block(self):
        r = self.result(status="SATISFIED", reasons=["REQ_UNPARSED"])
        self.assertEqual(audit.blockers(r), {"REQ_UNPARSED"})

    def test_multiple_blockers_overlap(self):
        self.assertEqual(audit.blockers(self.result()), {"REQ_UNPARSED", "PROFILE_MISSING"})

    def test_structured_and_unknown_still_recorded_after_soft_failure(self):
        r = self.result(status="UNSATISFIED", logic="AND", source=None)
        self.assertIn("PROFILE_MISSING", audit.blockers(r))

    def test_assumed_logic_with_satisfied_leaves(self):
        r = self.result(basis="assumed")
        r["conditions"][0].status = "SATISFIED"
        self.assertIn("ASSUMED_LOGIC", audit.blockers(r))

    def test_mixed_region_is_not_claimed_as_missing_profile(self):
        self.assertEqual(audit.unknown_kind("지역 미입력·미해소 표기·미검수 묶음 또는 상위 지역 입력으로 확정할 수 없음"),
                         "MIXED_REGION_UNCERTAINTY")

    def test_not_eligible_is_excluded_from_needs_check_count(self):
        r = self.result()
        r["verdict"] = "NOT_ELIGIBLE"
        self.assertEqual(audit.blockers(r), set())

    def test_company_scenario_uses_supported_applicant_option(self):
        from datetime import date
        from graphrag.evaluator import APPLICANT_OPTIONS
        for key, profile in audit.scenarios(date(2026, 12, 3)).items():
            if key not in {"empty", "pre_founder_seoul"}:
                self.assertIn(profile.applicant_type, APPLICANT_OPTIONS)


if __name__ == "__main__":
    unittest.main()
