"""돌려 말한 자격 결론·빠뜨린 항목·날짜 표기를 보는 규칙(2026-12-23). 네트워크·모델 없이 돈다.

실행: python -m unittest tests.test_reflection_soft_wording -v
"""
import unittest

from agent.answer_check import asked, unanswered
from agent.grounding import restates_verdict, verdict_conflict, weak_citation

C = " [N:1#eligibility_api:0]."
V = {k: {"N:1": {"verdict": k}} for k in ("ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK")}


class VerdictTest(unittest.TestCase):
    def test_soft_conflicts(self):
        self.assertEqual(verdict_conflict("신청하시는 데 걸리는 부분이 없습니다" + C, V["NOT_ELIGIBLE"]), "affirm")
        self.assertEqual(verdict_conflict("매출 기준에 못 미치셔서 제외 대상입니다" + C, V["ELIGIBLE"]), "deny")
        self.assertEqual(verdict_conflict("신청이 어렵습니다" + C, V["NEEDS_CHECK"]), "deny")

    def test_agreeing_or_rule_sentences_pass(self):
        self.assertIsNone(verdict_conflict("아쉽지만 신청이 어렵습니다" + C, V["NOT_ELIGIBLE"]))
        self.assertTrue(restates_verdict("아쉽지만 신청이 어렵습니다" + C, V["NOT_ELIGIBLE"]))
        # 공고 규정 설명과 조건 하나만 맞는다는 말은 자격 결론이 아니다
        self.assertIsNone(verdict_conflict("휴업 중인 업체는 신청이 어렵습니다" + C, V["ELIGIBLE"]))
        self.assertIsNone(verdict_conflict("수출액은 그 기준에는 맞습니다" + C, V["NOT_ELIGIBLE"]))


class MissingPartTest(unittest.TestCase):
    def test_colloquial_requests(self):
        self.assertIn("contact", asked("모르는 게 있으면 어디로 전화하면 돼요?"))
        self.assertIn("evaluation", asked("신청이 몰리면 어떤 기준으로 골라내나요?"))
        self.assertIn("cost_share", asked("우리도 돈 좀 보태야 한다던데 몇 프로인지"))

    def test_citation_mark_is_not_an_answer(self):
        # 근거 표시의 '@p1'을 이메일로 보고 연락처를 답했다고 세던 것
        q = "언제까지 내고, 어디로 전화하면 돼요?"
        self.assertEqual(unanswered(q, "3월 27일 17시까지 접수합니다 [N:1#att_period@p1:0]."), ["contact"])

    def test_lookalike_words(self):
        self.assertIn("period", unanswered("얼마까지 빌리고 며칠까지 받아요?", "최대 1억 원까지이고 금리는 연 2.9%입니다."))
        self.assertIn("evaluation", unanswered("합격 팀은 어떤 식으로 가려요?", "투자 유치 발표회 참가 기회를 드립니다."))


class CitationTest(unittest.TestCase):
    def test_reformatted_date_and_unit(self):
        src = ["접수 기간: 2027.01.18 ~ 2027.02.05 16:00."]
        self.assertFalse(weak_citation("마감은 2월 5일 오후 4시입니다", src))
        self.assertTrue(weak_citation("마감은 3월 9일 오후 4시이며 우편 봉투 겉면 표시가 필요합니다", src))
        self.assertFalse(weak_citation("권역마다 15개사씩 뽑습니다", ["제품 품질 60점으로 평가해 권역별로 15개사를 선정한다."]))


if __name__ == "__main__":
    unittest.main()
