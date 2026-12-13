"""답변 품질 자기점검 규칙(agent/answer_check.py, 명세 G7)."""
from __future__ import annotations

import unittest

try:
    from agent.answer_check import focus_question, unanswered
    HAS_DEPS = True
except ImportError:  # pragma: no cover
    HAS_DEPS = False


@unittest.skipUnless(HAS_DEPS, "agent 의존성이 필요하다")
class AnswerCheckTests(unittest.TestCase):
    def test_not_found_sentence_counts_as_missing(self):
        a = "제출 서류는 사업계획서와 신청서입니다. 마감일은 공고에 나와 있지 않습니다."
        self.assertEqual(unanswered("제출 서류랑 마감일 알려줘", a), ["period"])

    def test_item_never_mentioned_is_missing(self):
        self.assertEqual(unanswered("문의처 어디야", "신청은 누리집에서 합니다."), ["contact"])

    def test_yes_no_eligibility_answer_is_covered(self):
        self.assertEqual(unanswered("창업한 지 2년 됐는데 신청할 수 있어?", "3년 미만 창업자라면 신청할 수 있습니다."), [])

    def test_no_requirement_means_nothing_missing(self):
        self.assertEqual(unanswered("안녕", ""), [])

    def test_focus_question_appends_labels_only(self):
        self.assertEqual(focus_question("서류 알려줘", ["documents", "contact"]), "서류 알려줘 (제출 서류, 문의처)")


if __name__ == "__main__":
    unittest.main()
