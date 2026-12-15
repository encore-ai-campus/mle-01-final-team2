"""화면 조건 없이 물으면 판정 설명 대신 관련 공고 소개(2026-12-15 사용자 결정)."""
import unittest

from agent.graph import BROWSE_DEFER_QUESTION, BROWSE_PROMPT, SYSTEM_PROMPT, answer_messages


class BrowseModeTest(unittest.TestCase):
    def test_browse_uses_intro_prompt(self):
        m = answer_messages("{}", "예비창업자가 받을 수 있는 지원사업 알려줘", False, browse=True)
        self.assertEqual(m[0]["content"], BROWSE_PROMPT)
        self.assertIn("예비창업자가 받을 수 있는 지원사업", m[1]["content"])

    def test_browse_does_not_use_verdict_words(self):
        self.assertIn("판정 말을 쓰지 않는다", BROWSE_PROMPT)

    def test_browse_with_defer_hides_question(self):
        m = answer_messages("{}", "원래 질문", True, browse=True)
        self.assertIn(BROWSE_DEFER_QUESTION, m[1]["content"])
        self.assertNotIn("원래 질문", m[1]["content"])

    def test_profile_given_keeps_verdict_prompt(self):
        self.assertEqual(answer_messages("{}", "q", False)[0]["content"], SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
