import unittest

from tools.compare_context_extraction import _combine
from tools.condition_extractor_context_v1 import extract_context_candidates
from tools.extract_condition_candidates import extract_one


def row(text):
    return {"notice_id": "REGRESSION:1", "source_system": "SYNTHETIC_TEST",
            "raw_text": text, "evidence": []}


class ContextExtractionRegressionTests(unittest.TestCase):
    def test_location_inside_institution_name_is_not_a_condition(self):
        text = "서울산업진흥원과 부산테크노파크가 사업을 소개한다."
        self.assertFalse([x for x in extract_context_candidates(row(text), include_existing=False)
                          if x["field"] in {"BUSINESS_LOCATION", "RESIDENCE"}])

    def test_industry_inside_policy_name_or_description_is_not_a_condition(self):
        for text in ("AI·바이오 산업혁신 정책 안내", "AI 기술을 활용한 바이오 제품 소개"):
            self.assertFalse([x for x in extract_context_candidates(row(text), include_existing=False)
                              if x["field"] == "INDUSTRY"])

    def test_company_type_inside_law_name_is_not_a_condition(self):
        text = "「중소기업기본법」의 적용 범위를 설명한다."
        self.assertFalse([x for x in extract_context_candidates(row(text), include_existing=False)
                          if x["field"] == "BUSINESS_TYPE"])

    def test_funding_and_revenue_descriptions_are_not_condition_candidates(self):
        text = "지원금은 5천만원이고 전년도 매출액은 1억원이었다."
        outputs = extract_context_candidates(row(text))
        self.assertFalse([x for x in outputs if x.get("field") in {"REVENUE_FINANCIAL", "FINANCIAL_REQUIREMENT"}])

    def test_preference_and_post_selection_obligation_do_not_become_eligibility(self):
        texts = ("우대 가점은 지방기업에 3점 부여한다.", "선정 후 협약 체결 및 사업비 정산 의무를 이행한다.")
        for text in texts:
            outputs = extract_context_candidates(row(text), include_existing=False)
            self.assertFalse([x for x in outputs if x["condition_type"] == "ELIGIBILITY"])

    def test_combination_does_not_merge_different_targets_or_reference_dates(self):
        def condition(target, ref_date, start):
            return {"condition_type": "ELIGIBILITY", "field": "BUSINESS_TYPE", "operator": "EQ",
                    "value": "SME", "unit": None, "applicability_scope": target,
                    "reference_date": ref_date, "raw_text": "SME", "source": {"source_field": "f",
                    "location": {"start_char": start, "end_char": start+3}, "evidence_text": "SME"}}
        source = row("SME SME SME")
        merged = _combine(source, [condition("APPLICANT", "2026-01-01", 0),
                                   condition("BUSINESS", "2026-01-01", 4),
                                   condition("APPLICANT", "2027-01-01", 8)])
        self.assertEqual(len(merged), 3)

    def test_existing_rule_path_remains_callable(self):
        text = "李쎌뾽 ??7???댄븯?대ŉ, 以묒냼湲곗뾽?닿퀬 ?쒖슱?밸퀎?쒖뿉 ?뚯옱"
        self.assertEqual(extract_context_candidates(row(text)), extract_one(row(text)))


if __name__ == "__main__":
    unittest.main()
