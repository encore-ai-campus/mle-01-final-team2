"""같은 업종·지역의 모집 중 공고 모아 보기(api/services/industry_board.py) 시험.

실행: python -m unittest tests.test_industry_board -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.services.industry_board import INDUSTRIES, SOON_LIMIT, board, matches  # noqa: E402


class IndustryBoardTest(unittest.TestCase):
    def test_words_that_are_not_the_industry(self):
        for title, key, want in (("스마트공장 구축 지원", "manufacturing", True), ("중소기업 제조물배상책임보험 지원", "manufacturing", False),
                                 ("사회적경제조직 특별융자", "manufacturing", False), ("홍보 영상 제작 지원", "content", False), ("영상산업 육성", "content", True),
                                 ("소상공인 에너지바우처", "energy", False), ("AI·SW 기업 모집", "ict", True), ("NSWX 행사", "ict", False)):
            self.assertEqual(matches({"title": title}, key), want, title)
        self.assertTrue(matches({"title": "정책자금", "target": "제조업"}, "manufacturing"))
        self.assertFalse(matches({"title": "정책자금", "eligibility": "제조업 제외"}, "manufacturing"))  # 자격 글은 반대 뜻일 수 있다
        self.assertEqual(len({v[0] for v in INDUSTRIES.values()}), len(INDUSTRIES))

    def test_counts_and_soon(self):
        rows = [{"notice_id": f"N:{i}", "title": "스마트공장" if i % 2 else "창업", "category": "기술" if i < 8 else None,
                 "deadline": f"2026-12-{10 + i:02d}" if i != 3 else None} for i in range(16)]
        days = {f"2026-12-{10 + i:02d}": i for i in range(16)}
        out = board(rows, "manufacturing", days.get)
        self.assertEqual((out["total"], out["industry_total"], out["soon_total"]), (16, 8, 6))  # 1·5·7·9·11·13(3은 마감일 없음, 15는 14일 밖)
        self.assertEqual([n["notice_id"] for n in out["soon"]], ["N:1", "N:5", "N:7", "N:9", "N:11"][:SOON_LIMIT])
        self.assertEqual(sum(c["total"] for c in out["categories"]), 16)
        self.assertIn("분야 모름", [c["name"] for c in out["categories"]])
        everyone = board(rows, None, days.get)
        self.assertEqual((everyone["industry_total"], everyone["categories"][0]["industry_total"], everyone["soon_total"]), (None, None, 14))


if __name__ == "__main__":
    unittest.main()
