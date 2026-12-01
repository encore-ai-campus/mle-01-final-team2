"""'확인 필요' 공고의 직접 확인할 항목(api/services/checklist.py). 실제 공고와 비슷한 원문 조각으로 본다. 판정은 바꾸지 않는다."""
import unittest

from api.services.checklist import checklist, parse_age

GEOJE = ("신청자격\n"
         "- 관내 거주 청년농업인: 만 18세 이상 ~ 만 50세 미만\n"
         "- 거 주 지 : 거제시에 영농 기반이 있고 실거주(주민등록 포함)\n"
         "- 영농경력 3년 이하 독립경영(독립경영 예정자 포함)\n"
         "- 주 어업종사 분야(맨손어업 제외)\n")
EXCL = "〈 지원제외 대상 〉\n 대기업 및 대기업 운영 프랜차이즈 직영점\n 국세·지방세 체납 중인 업체는 지원 불가\n"
SME = "중소기업기본법 제2조에 따른 중소기업 또는 소상공인으로 제조업을 영위하는 기업\n업력 7년 이내 창업기업"


def chunks():
    return [{"chunk_id": "BIZINFO:9#eligibility_api:0", "notice_id": "BIZINFO:9", "section": "eligibility_api", "text": GEOJE},
            {"chunk_id": "BIZINFO:9#att_eligibility@f0-1:0", "notice_id": "BIZINFO:9", "section": "att_eligibility@f0-1", "text": SME},
            {"chunk_id": "BIZINFO:9#att_exclusion@f0-2:0", "notice_id": "BIZINFO:9", "section": "att_exclusion@f0-2", "text": EXCL},
            {"chunk_id": "BIZINFO:9#support_details:0", "notice_id": "BIZINFO:9", "section": "support_details", "text": "만 39세 이하 우대"}]


class TestChecklist(unittest.TestCase):
    def test_parse_age(self):
        self.assertEqual(parse_age("만 18세 이상 ~ 만 50세 미만"), {"min": 18, "min_inclusive": True, "max": 50, "max_inclusive": False})
        self.assertEqual(parse_age("청년(만 19~39세)"), {"min": 19, "min_inclusive": True, "max": 39, "max_inclusive": True})
        self.assertEqual(parse_age("만 39세 이하"), {"max": 39, "max_inclusive": True})
        self.assertIsNone(parse_age("2026년 공고"))

    def test_geoje_young_farmer(self):
        items = checklist(chunks(), {"founder_age": 35})
        age = [i for i in items if i["kind"] == "age"]
        self.assertEqual(len(age), 1)
        self.assertEqual(age[0]["parsed"], {"min": 18, "min_inclusive": True, "max": 50, "max_inclusive": False})
        self.assertIn("region", age[0]["also"])  # '관내 거주'도 같이 걸린다
        self.assertEqual(age[0]["source_chunk_id"], "BIZINFO:9#eligibility_api:0")
        self.assertEqual(age[0]["user_value_hint"], "입력한 대표자 나이: 만 35세")  # 충족 여부가 아니라 입력값만
        region = [i for i in items if i["kind"] == "region"]
        self.assertTrue(any("거제시" in i["text"] for i in region))
        self.assertEqual(region[0]["user_value_hint"], "소재지를 입력하지 않았습니다")
        self.assertTrue(any(i["kind"] == "business_age" and "3년 이하" in i["text"] for i in items))

    def test_size_industry_business_age(self):
        items = checklist(chunks())
        size = next(i for i in items if i["kind"] == "company_size")
        self.assertIn("industry", size["also"])
        self.assertTrue(any(i["kind"] == "business_age" and "업력 7년" in i["text"] for i in items))

    def test_exclusion_section_and_header_dropped(self):
        ex = [i for i in checklist(chunks()) if i["kind"] == "exclusion"]
        texts = [i["text"] for i in ex]
        self.assertIn("대기업 및 대기업 운영 프랜차이즈 직영점", texts)
        self.assertTrue(any("체납" in t for t in texts))
        self.assertFalse(any("지원제외 대상" in t for t in texts))  # 제목줄은 항목이 아니다
        self.assertFalse(any("맨손어업" in t for t in texts))       # 괄호 안 '제외'는 제외 대상 문장이 아니다

    def test_other_sections_ignored_and_dedup(self):
        dup = chunks() + [{"chunk_id": "BIZINFO:9#att_eligibility@f3-4:0", "notice_id": "BIZINFO:9",
                           "section": "att_eligibility@f3-4", "text": "관내 거주 청년농업인 : 만 18세 이상 ~ 만 50세 미만"}]
        items = checklist(dup)
        self.assertFalse(any("39세" in i["text"] for i in items))  # support_details는 보지 않는다
        self.assertEqual(sum(1 for i in items if i["kind"] == "age"), 1)  # 공백만 다른 같은 문장은 한 번

    def test_empty(self):
        self.assertEqual(checklist([]), [])


class TestLineCleanup(unittest.TestCase):
    """목차 줄은 버리고, 표 줄은 칸을 잇고, 조건이 든 번호 줄은 남긴다(배포 웹 점검 2026-12-01)."""

    def test_toc_table_heading(self):
        from api.services.checklist import _lines
        t = "\n".join(["8. 지원대상 제외 등 유의사항 11", "| 개최 기간<br>신청 불가 | B2B 박람회 참가 | |", "| --- | --- |",
                       "### □", "1. 만 39세 이하 청년 창업자 (2026년 기준) 3", "2. 업력 7년 이하 기업 2"])
        self.assertEqual(_lines(t), ["개최 기간 신청 불가 · B2B 박람회 참가",
                                     "1. 만 39세 이하 청년 창업자 (2026년 기준) 3", "2. 업력 7년 이하 기업 2"])


if __name__ == "__main__":
    unittest.main()
