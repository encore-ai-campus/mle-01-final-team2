"""새 공고 알림 순서 = 저장 조건의 '보는 순서'(2026-12-16 멘토링, 사용자 결정·팀 검토 전)."""
import unittest

from tools.send_alerts import order_new


def n(nid, pub, end=None, amount=None):
    return {"notice_id": nid, "published_at": pub, "application_end": end, "support_amount_max": amount}


CAND = [n("A", "2026-12-10", "2026-12-31", 1e6), n("B", "2026-12-12", None, None),
        n("C", "2026-12-11", "2026-12-20", 5e8), n("D", "2026-12-09", "2026-12-25", 2e6)]
ids = lambda xs: [x["notice_id"] for x in xs]  # noqa: E731


class OrderNewTests(unittest.TestCase):
    def test_default_is_latest(self):
        for pref in (None, "", "latest", "relevance", "unknown"):
            self.assertEqual(ids(order_new(CAND, pref)), ["B", "C", "A", "D"], pref)

    def test_deadline_puts_missing_last(self):
        self.assertEqual(ids(order_new(CAND, "deadline")), ["C", "D", "A", "B"])

    def test_amount_puts_unknown_last(self):
        self.assertEqual(ids(order_new(CAND, "amount")), ["C", "D", "A", "B"])

    def test_relevance_amount_nudges_large_amount(self):
        # 최신순 B,C,A,D에 금액 가중치 0.3: 큰 금액 C가 맨 앞, 나머지는 최신순 유지에 가깝다
        self.assertEqual(ids(order_new(CAND, "relevance_amount")), ["C", "B", "A", "D"])

    def test_amount_read_from_text_when_missing(self):
        rows = [{"notice_id": "X", "published_at": "2026-12-01", "support_text": "최대 3억원 지원"},
                {"notice_id": "Y", "published_at": "2026-12-02", "support_text": "최대 1천만원"}]
        self.assertEqual(ids(order_new(rows, "amount")), ["X", "Y"])


if __name__ == "__main__":
    unittest.main()
