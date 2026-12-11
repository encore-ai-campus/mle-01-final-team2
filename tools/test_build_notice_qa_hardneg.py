"""build_notice_qa_hardneg 자동 검사 시험(모델·데이터 없이 돈다)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.build_notice_qa_hardneg import check

TEXTS = {"N#c1": "휴업 또는 폐업 중인 기업은 신청할 수 없습니다. 지원금은 최대 5천만원입니다."}


def item(**kw):
    base = {"kind": "answerable_hard", "hard_type": "negation", "qtype": "제외대상", "chunk_ids": ["N#c1"],
            "quote": "휴업 또는 폐업 중인 기업은 신청할 수 없습니다."}
    base.update(kw)
    return base


class HardnegCheckTest(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(check(item(), TEXTS), [])

    def test_quote_must_be_verbatim(self):
        self.assertIn("인용이 근거 원문에 없음", check(item(quote="휴업 기업은 안 됩니다"), TEXTS))

    def test_unanswerable_needs_no_evidence(self):
        bad = item(kind="unanswerable_near", hard_type="near_miss")
        self.assertIn("답 없는 질문에 근거가 있음", check(bad, TEXTS))
        self.assertEqual(check(item(kind="unanswerable_near", hard_type="near_miss", chunk_ids=[], quote=""), TEXTS), [])

    def test_unknown_hard_type(self):
        self.assertIn("방식 밖", check(item(hard_type="other"), TEXTS))


if __name__ == "__main__":
    unittest.main()
