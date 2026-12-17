"""막연한 준비 질문("뭘 준비해야 돼?")에 서류 검색어를 붙이는 규칙(2026-12-18, 팀 검토 전)."""
import unittest

from agent.agents.notice_qa import prep_search_query

DOC_WORDS = "제출 구비서류 증빙서류"


class TestPrepSearchQuery(unittest.TestCase):
    def test_vague_prep_questions_get_document_words(self):
        for q in ["뭘 준비해야 돼?", "신청하려면 뭐 준비해야 해?", "준비할 거 있어?", "뭐 챙겨야 돼?",
                  "준비물 있어?", "예비창업자도 준비해야 할 게 있어?", "뭘 더 준비하면 돼?"]:
            with self.subTest(q=q):
                self.assertEqual(prep_search_query(q), f"{q} {DOC_WORDS}")

    def test_other_questions_unchanged(self):
        for q in ["", "창업 준비 중인데 신청돼?", "준비 기간이 얼마나 돼?", "지원 금액 얼마야?",
                  "신청은 어디서 해?", "제출 서류 알려줘", "창업을 준비하고 있어요 대상인가요?"]:
            with self.subTest(q=q):
                self.assertEqual(prep_search_query(q), q)

    def test_idempotent_and_no_duplicates(self):
        once = prep_search_query("뭘 준비해야 돼? 제출")
        self.assertEqual(once.count("제출"), 1)
        self.assertEqual(prep_search_query(once), once)


if __name__ == "__main__":
    unittest.main()
