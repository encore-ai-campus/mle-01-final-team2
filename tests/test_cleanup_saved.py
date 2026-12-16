"""마감 지난 관심 공고 정리(tools/cleanup_saved.py) 시험. 네트워크 없이 계획 함수만 본다."""
import unittest
from datetime import date

from tools.cleanup_saved import plan_cleanup

TODAY = date(2026, 12, 16)


class CleanupSavedTest(unittest.TestCase):
    def test_only_saved_or_preparing_past_grace(self):
        deadlines = {"old": date(2026, 11, 1), "edge": date(2026, 11, 16), "recent": date(2026, 12, 10), "open": None}
        rows = [
            {"user_id": "u", "notice_id": "old", "stage": None},          # 저장(NULL), 45일 지남 → 지움
            {"user_id": "u", "notice_id": "old", "stage": "preparing"},   # 준비 중, 45일 지남 → 지움
            {"user_id": "u", "notice_id": "old", "stage": "submitted"},   # 제출 완료 → 남김
            {"user_id": "u", "notice_id": "old", "stage": "selected"},    # 선정 → 남김
            {"user_id": "u", "notice_id": "edge", "stage": "saved"},      # 딱 30일 → 아직 남김
            {"user_id": "u", "notice_id": "recent", "stage": None},       # 6일 지남 → 남김(연장 가능)
            {"user_id": "u", "notice_id": "open", "stage": None},         # 마감일 없음 → 남김
            {"user_id": "u", "notice_id": "gone", "stage": None},         # 공고 데이터에 없음 → 남김
        ]
        drop, why = plan_cleanup(rows, deadlines, TODAY)
        self.assertEqual([(r["notice_id"], r["stage"]) for r in drop], [("old", None), ("old", "preparing")])
        self.assertEqual(why, {"drop": 2, "keep_result": 2, "keep_not_yet": 2, "keep_no_deadline": 1, "keep_unknown_notice": 1})


if __name__ == "__main__":
    unittest.main()
