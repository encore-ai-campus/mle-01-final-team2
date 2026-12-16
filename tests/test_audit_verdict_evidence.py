"""판정 근거 점검 도구가 어긋난 근거를 실제로 잡는지(2026-12-16)."""
import unittest

from tools.audit_verdict_evidence import check_parsed, check_region
from tools.graphrag.evaluator import parse_business_age_options
from tools.graphrag.regions import RegionGraph


class AuditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rg = RegionGraph()

    def cond(self, attr, evidence, value):
        return {"cond_id": "N#C", "attribute": attr, "evidence": evidence, "value": value}

    def test_business_age_match_and_mismatch(self):
        ok = self.cond("business_age", "biz_enyy=예비창업자,3년미만", parse_business_age_options("예비창업자,3년미만"))
        bad = self.cond("business_age", "biz_enyy=예비창업자,3년미만", parse_business_age_options("7년미만"))
        self.assertEqual(check_parsed(ok), "일치")
        self.assertEqual(check_parsed(bad), "불일치")

    def test_region_match_mismatch_and_multi(self):
        seoul = self.rg.resolve_abbr("서울")
        busan = self.rg.resolve_abbr("부산")
        self.assertEqual(check_region(self.cond("region", "supt_regin=서울", {"concept_id": seoul}), self.rg)[0], "일치")
        self.assertEqual(check_region(self.cond("region", "supt_regin=서울", {"concept_id": busan}), self.rg)[0], "불일치")
        self.assertEqual(check_region(self.cond("region", "supt_regin=서울,부산", {"concept_id": seoul}), self.rg)[0],
                         "원문 지역 여럿·조건은 하나")
        self.assertEqual(check_region(self.cond("region", "supt_regin=전국", {"concept_id": "REGION:ALL"}), self.rg)[0], "전국")


if __name__ == "__main__":
    unittest.main()
