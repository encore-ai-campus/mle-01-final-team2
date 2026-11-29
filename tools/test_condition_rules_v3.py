"""조건 추출 규칙 v3(tools/condition_rules_v3.py) 합성 시험. 정답 파일 없이 규칙 하나씩 본다.

실행: python -m unittest tools.test_condition_rules_v3 -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_rules_v3 as r  # noqa: E402


def row(text):
    return {"notice_id": "T:1", "source_system": "BIZINFO", "raw_text": text, "chunk_ids": [], "evidence": []}


def pred(rw, field, value, s, e, op="EQ"):
    return r.v2._make(rw, field, value, op, None, s, e, category=field)


def spans(preds, field):
    return [(p["value"], p["raw_text"]) for p in preds if p.get("field") == field]


class RuleTests(unittest.TestCase):
    def test_r1_moves_word_out_of_law_name_and_includes_citation(self):
        t = "「중소기업기본법」제2조 및 시행령 제3조에 따른 중소기업"
        rw = row(t)
        out = r.r1_citation(rw, [pred(rw, "BUSINESS_TYPE", "중소기업", 1, 5)])
        self.assertEqual(spans(out, "BUSINESS_TYPE"), [("중소기업", t)])
        for p in out:  # 근거 범위와 원문이 맞는다
            s, e = r._loc(p)
            self.assertEqual(t[s:e], p["raw_text"])

    def test_r1_leaves_plain_words(self):
        t = "서울 소재 중소기업"
        rw = row(t)
        self.assertEqual(spans(r.r1_citation(rw, [pred(rw, "BUSINESS_TYPE", "중소기업", 6, 10)]), "BUSINESS_TYPE"), [("중소기업", "중소기업")])

    def test_r2_social_types_longest_match_and_yebi(self):
        rw = row("- 「협동조합 기본법」에 따른 사회적협동조합(비영리 가능)\n「사회적기업 육성법」에 따른 (예비)사회적기업")
        out = r.r1_citation(rw, r.r2_social(rw, []))
        got = spans(out, "BUSINESS_TYPE")
        self.assertIn(("사회적협동조합", "- 「협동조합 기본법」에 따른 사회적협동조합(비영리 가능)"), got)
        self.assertIn((["사회적기업", "예비사회적기업"], "「사회적기업 육성법」에 따른 (예비)사회적기업"), got)
        self.assertNotIn("협동조합", [v for v, _ in got])

    def test_r3_official_region_names(self):
        self.assertEqual(r._official("대구"), "대구광역시")
        self.assertEqual(r._official("대구시"), "대구광역시")
        self.assertEqual(r._official("경남"), "경상남도")
        self.assertEqual(r._official("칠곡군"), "칠곡군")

    def test_r4_sigungu_and_stopwords(self):
        rw = row("홍천군 관내 소재지 기업, 상시 근로자, 칠곡군 내 사업장")
        got = spans(r.r4_sigungu(rw, []), "BUSINESS_LOCATION")
        self.assertEqual(got, [("홍천군", "홍천군 관내 소재지"), ("칠곡군", "칠곡군 내 사업장")])

    def test_r5_age_range_and_r6_person(self):
        rw = row("19세 이상 45세 이하, 5인 이상 기업")
        out = r.r6_person(rw, r.r5_age_range(rw, []))
        age = [p for p in out if p["field"] == "APPLICANT_AGE"][0]
        self.assertEqual(age["operator"], "BETWEEN")
        self.assertEqual(age["value"], {"lower": {"value": 19, "inclusive": True}, "upper": {"value": 45, "inclusive": True}})
        emp = [p for p in out if p["field"] == "EMPLOYEE_COUNT"][0]
        self.assertEqual((emp["operator"], emp["value"], emp["unit"], emp["raw_text"]), ("GTE", 5, "PERSON", "5인 이상"))

    def test_r7_keeps_first_duplicate(self):
        rw = row("중소기업 밀집지역 소재 중소기업")
        out = r.r7_dedupe(rw, [pred(rw, "BUSINESS_TYPE", "중소기업", 14, 18), pred(rw, "BUSINESS_TYPE", "중소기업", 0, 4)])
        self.assertEqual([r._loc(p) for p in out], [(0, 4)])

    def test_r8_industry_with_parenthetical_and_exclusions(self):
        rw = row("제조업(스마트제조, 제조AI 등), 정보통신산업 분야\n7대 전략산업, 한국산업기술진흥원, 지식기반산업(지식산업, 첨단기술활용 산업)")
        got = spans(r.r8_industry(rw, []), "INDUSTRY")
        self.assertEqual(got, [("제조업", "제조업(스마트제조, 제조AI 등)"), ("정보통신산업", "정보통신산업"),
                               ("지식기반산업", "지식기반산업(지식산업, 첨단기술활용 산업)")])

    def test_r9_sido_donae(self):
        rw = row("공고일 기준 경남 도내에 소재하고 있는 기업")
        self.assertEqual(spans(r.r9_sido_donae(rw, []), "BUSINESS_LOCATION"), [("경상남도", "경남 도내에 소재하고 있는")])

    def test_r10_compound_types_replace_overlapping_single(self):
        rw = row("중소ㆍ중견기업 및 「중소기업기본법」에 따른 중ㆍ소기업")
        out = r.r10_compound_type(rw, [pred(rw, "BUSINESS_TYPE", "중견기업", 3, 7)])
        self.assertEqual(spans(out, "BUSINESS_TYPE"), [(["중소기업", "중견기업"], "중소ㆍ중견기업"), (["중기업", "소기업"], "중ㆍ소기업")])
        self.assertTrue(all(p["operator"] == "IN" for p in out))


if __name__ == "__main__":
    unittest.main()
