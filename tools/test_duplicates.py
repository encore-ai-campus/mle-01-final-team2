"""동일 공고 숨김은 회차·기간을 합치거나 기관 미상의 공고를 지우면 안 된다."""
import unittest

from tools.graphrag.duplicates import duplicate_of, title_key
from tools.graphrag.orgs import org_key


def row(nid, title, org="가상기관", deadline="2099-12-31", source="BIZINFO", **kw):
    return {"notice_id": nid, "title": title, "org": org, "deadline": deadline, "source": source, **kw}


def duplicates(*rows):
    return duplicate_of(rows, lambda n: n.get("is_open", True), org_key)


class DuplicateBoundaryTests(unittest.TestCase):
    def test_round_range_decimal_and_numeric_separators_remain_distinct(self):
        for a, b in [("지원사업 1·2차 모집", "지원사업 12차 모집"),
                     ("대상 업력 1-3년", "대상 업력 13년"),
                     ("사업비 1.5억원", "사업비 15억원"),
                     ("2027/03 모집", "202703 모집"),
                     ("사업 1--2차", "사업 12차")]:
            with self.subTest(a=a):
                self.assertNotEqual(title_key(a), title_key(b))
                self.assertEqual(duplicates(row("A1", a), row("A2", b)), {})

    def test_whitespace_and_decorative_brackets_still_match(self):
        a = row("A1", "[청년] 창업 지원사업")
        b = row("A2", "청년창업지원사업")
        self.assertEqual(duplicates(a, b), {"A1": "A2"})
        self.assertEqual(title_key("1 · 2차"), title_key("1·2차"))

    def test_missing_organization_is_not_evidence_of_same_organization(self):
        for org in (None, "", "   ", "(주)"):
            with self.subTest(org=org):
                self.assertEqual(duplicates(row("A1", "같은 제목", org), row("A2", "같은 제목", org)), {})

    def test_other_portal_deadline_and_round_are_preserved(self):
        a = row("A1", "1차 모집")
        for b in (row("A2", "1차 모집", source="KSTARTUP"),
                  row("A2", "1차 모집", deadline="2099-12-30"), row("A2", "2차 모집")):
            with self.subTest(b=b):
                self.assertEqual(duplicates(a, b), {})

    def test_existing_priority_and_closed_records_are_preserved(self):
        a = row("A1", "같은 제목", gold_requirements=[{"req_id": "verified"}])
        b = row("A2", "같은 제목")
        self.assertEqual(duplicates(a, b), {"A2": "A1"})
        b["is_open"] = False
        self.assertEqual(duplicates(a, b), {})


if __name__ == "__main__":
    unittest.main()
