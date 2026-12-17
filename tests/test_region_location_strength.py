"""H-1: 검수 지역 조건이 신청자 위치(소재·관내·사업장·주소)를 말하면 hard, 지역 이름만이면 soft."""
import unittest
from dataclasses import replace

from tools.graphrag.evaluator import (DEFAULT_OPTIONS, UNSAT, Profile, evaluate_gold_condition,
                                      region_location_hard)
from tools.graphrag.regions import RegionGraph

SEOUL, BUSAN = "REGION:1100000000", "REGION:2600000000"


def region_cond(evidence: str, **kw) -> dict:
    return {"cond_id": "r1", "notice_id": "N-SYN", "attribute": "region", "strength": "soft", "gold": True,
            "negate": False, "evidence": evidence, "value": {"concept_ids": [BUSAN], "labels": ["부산"], "unresolved": False}, **kw}


class RegionLocationStrength(unittest.TestCase):
    def setUp(self):
        self.rg = RegionGraph()

    def test_location_phrases_are_hard(self):
        for text in ("부산 소재", "부산시 관내에 사업장", "본사가 부산에 있는 기업", "부산에 주소를 둔 자"):
            self.assertTrue(region_location_hard(region_cond(text)), text)

    def test_bare_region_name_stays_soft(self):
        for text in ("부산", "부산광역시", "강릉시"):
            self.assertFalse(region_location_hard(region_cond(text)), text)

    def test_reviewer_explicit_strength_wins(self):
        c = region_cond("부산 소재", strength_basis="REVIEWED_EXPLICIT", strength="soft")
        self.assertFalse(region_location_hard(c))
        self.assertEqual(evaluate_gold_condition(c, Profile(region=SEOUL), self.rg).strength, "soft")

    def test_option_soft_keeps_previous_behaviour(self):
        opts = replace(DEFAULT_OPTIONS, h1_gold_region_location="soft")
        self.assertFalse(region_location_hard(region_cond("부산 소재"), opts))

    def test_other_region_location_is_not_eligible(self):
        r = evaluate_gold_condition(region_cond("부산 소재"), Profile(region=SEOUL), self.rg)
        self.assertEqual((r.status, r.strength), (UNSAT, "hard"))
        bare = evaluate_gold_condition(region_cond("부산"), Profile(region=SEOUL), self.rg)
        self.assertEqual((bare.status, bare.strength), (UNSAT, "soft"))


if __name__ == "__main__":
    unittest.main()
