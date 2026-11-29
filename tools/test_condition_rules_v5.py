"""규칙 v5(R18·R19·R21) 시험. 네트워크 없이 돈다.

실행: python -m unittest tools.test_condition_rules_v5 -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_rules_v5 as r5  # noqa: E402


def row(text, title="공고"):
    return {"notice_id": "T:1", "source_system": "BIZINFO", "title": title, "raw_text": text, "chunk_ids": [], "evidence": []}


def got(preds, field):
    return [(p["value"], p["raw_text"]) for p in preds if p.get("field") == field]


class RulesV5Tests(unittest.TestCase):
    def test_r18_sido_with_e(self):
        out = r5.r18_sido_e(row("본사가 대구시에 소재한 기업, 강원도에 사업장을 둔 소상공인"), [])
        self.assertEqual(got(out, "BUSINESS_LOCATION"), [("대구광역시", "대구시에 소재"), ("강원특별자치도", "강원도에 사업장")])

    def test_r19_bare_age_and_guard(self):
        out = r5.r19_age_bare(row("예비창업자, 3년미만 창업기업 / 졸업 후 5년 이내 기업 / 최근 3년 이내 기업"), [])
        self.assertEqual([(p["value"], p["operator"], p["raw_text"]) for p in out], [(3, "LT", "3년미만")])

    def test_r19_skips_when_age_already_found(self):
        rw = row("창업 7년 이내 기업")
        base = [r5.v2._make(rw, "BUSINESS_AGE", 7, "LTE", "YEAR", 0, 9, category="BUSINESS_AGE")]
        self.assertEqual(len(r5.r19_age_bare(rw, base)), 1)

    def test_r21_donae_needs_one_do_in_title(self):
        self.assertEqual(r5.title_do("2026년 충북 소상공인 지원"), "충청북도")
        self.assertIsNone(r5.title_do("서울 창업 지원"))  # 광역시·특별시는 '도내'가 아니다
        self.assertIsNone(r5.title_do("충북·충남 공동 공고"))
        out = r5.r21_donae(row("도내 소재 중소기업, 도내 거주자", title="경남 수출 지원"), [])
        self.assertEqual(got(out, "BUSINESS_LOCATION"), [("경상남도", "도내")])
        self.assertEqual(got(out, "APPLICANT_ADDRESS"), [("경상남도", "도내")])
        self.assertEqual(r5.r21_donae(row("도내 소재 중소기업", title="지원 공고"), []), [])

    def test_extract_runs_v4_then_v5(self):
        out = r5.extract(row("부산 소재 기업, 2년 미만 기업"), [])
        self.assertIn(("부산광역시", "부산 소재"), got(out, "BUSINESS_LOCATION"))
        self.assertIn((2, "2년 미만"), got(out, "BUSINESS_AGE"))


if __name__ == "__main__":
    unittest.main()
