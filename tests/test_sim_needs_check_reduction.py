"""tools/sim_needs_check_reduction.py 후보 변환(검수 화면 fromCandidate와 같은 규칙)."""
import unittest

from api.routers.reviews import FIELD
from tools.sim_needs_check_reduction import candidate_to_input


def cand(**kw):
    return {"condition_type": "ELIGIBILITY", "evidence_reference": {"start_char": 0, "end_char": 5}, **kw}


class CandidateToInputTests(unittest.TestCase):
    def test_number_attribute(self):
        d = candidate_to_input(cand(attribute="business_age", operator="LT", value=7), FIELD)
        self.assertEqual((d["field"], d["operator"], d["value"]), ("BUSINESS_AGE", "LT", 7))

    def test_labels_attribute(self):
        d = candidate_to_input(cand(attribute="region", operator="IN", value=["REGION:1100000000"]), FIELD)
        self.assertEqual((d["field"], d["operator"], d["value"]), ("BUSINESS_LOCATION", "IN", ["REGION:1100000000"]))

    def test_preference_and_missing_value_dropped(self):
        self.assertIsNone(candidate_to_input(cand(condition_type="PREFERENCE", attribute="region", value="x"), FIELD))
        self.assertIsNone(candidate_to_input(cand(attribute="business_age", value=None), FIELD))

    def test_exclusion_and_unknown_attribute(self):
        d = candidate_to_input(cand(condition_type="EXCLUSION", attribute="exclusion"), FIELD)
        self.assertEqual((d["condition_type"], d["field"], d["operator"]), ("EXCLUSION", "OTHER", "EXISTS"))
        self.assertEqual(candidate_to_input(cand(attribute="weird", value="v"), FIELD)["field"], "OTHER")


if __name__ == "__main__":
    unittest.main()
