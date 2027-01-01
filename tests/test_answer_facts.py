"""답변 사실 규칙(2026-12-27): 나이·업력 비교, 물은 값이 원문에 있는지, 짧은 단정, 빠진 접수처. 모델 없이 돈다."""
import os
import unittest
from unittest import mock

from agent import answer_facts as F
from tests.test_notice_qa_crag import HAS_DEPS, run
from tests.test_notice_qa_single import StreamRouter

AGE = {"N#a:0": "전국 만 19 ~ 39세 저신용, 저소득 청년사업자"}


class TestRanges(unittest.TestCase):
    def inside(self, q, text):
        return [f.inside for f in F.range_facts(q, {"N#a:0": text})]

    def test_age_boundaries(self):
        for age, ok in ((18, False), (19, True), (35, True), (39, True), (40, False)):
            self.assertEqual(self.inside(f"만 {age}세인데 신청할 수 있어?", AGE["N#a:0"]), [ok], age)
        self.assertEqual(self.inside("39세인데 돼?", "만 19세 이상 39세 미만"), [False])
        self.assertEqual(self.inside("60살도 돼?", "만 60세 이상 구직자"), [True])
        self.assertEqual(self.inside("만 45세인데 돼?", "만 45세 초과자"), [False])

    def test_lines_with_other_meaning_are_skipped(self):
        self.assertEqual(self.inside("만 35세인데 돼?", "만 34세 이하 청년 우대"), [])
        self.assertEqual(self.inside("만 35세인데 돼?", "단, 병역 이행자는 만 42세 이하"), [])
        self.assertEqual(self.inside("만 35세 이하만 되는 거야?", "만 39세 이하"), [])  # 사용자의 나이가 아니다

    def test_business_age(self):
        self.assertEqual(self.inside("창업한 지 8년 됐는데 돼?", "창업 7년 이내 기업"), [False])
        self.assertEqual(self.inside("창업한 지 5년 된 회사도 돼?", "업력 7년 이내"), [True])
        self.assertEqual(self.inside("창업한 지 7년 됐는데 돼?", "업력 7년 이내"), [])  # 날짜를 봐야 안다
        self.assertEqual(self.inside("창업한 지 4년 됐는데 돼?", "최근 3년 이내 지원 사업 수혜 기업"), [])

    def test_mixed_results_say_nothing(self):
        self.assertEqual(self.inside("창업한 지 8년 됐는데 돼?", "창업 7년 이내 창업기업\n- 신산업 분야 10년 이내 가능"), [])
        self.assertEqual(self.inside("만 40세인데 돼?", "만 39세 이하\n단, 병역 이행자는 만 42세 이하"), [])

    def test_wrong_conclusion_is_replaced(self):
        fs = F.range_facts("저 만 35세 저신용 개인사업자인데 신청할 수 있어?", AGE)
        out = F.fix_range("아니요, 지원 대상은 만 19~39세 저신용 청년사업자입니다 [N#a:0].", fs)
        self.assertTrue(out.startswith("공고의 나이 조건 '만 19 ~ 39세'에 만 35세는 들어갑니다. [N#a:0]"), out)
        self.assertIn("저신용 청년사업자입니다", out)
        self.assertNotIn("아니요", out)

    def test_right_or_other_reason_is_kept(self):
        fs = F.range_facts("만 35세인데 돼?", AGE)
        for s in ("네, 만 19~39세가 대상입니다 [N#a:0].", "아니요, 전남에 있는 기업만 대상입니다 [N#a:0]."):
            self.assertEqual(F.fix_range(s, fs), s)
        fs = F.range_facts("만 45세인데 돼?", AGE)
        self.assertIn("들어가지 않습니다", F.fix_range("네, 만 19~39세 청년사업자가 대상입니다 [N#a:0].", fs))


class TestLead(unittest.TestCase):
    def drop(self, q, s):
        return F.drop_unclear_lead(q, s) != s

    def test_conclusion_against_the_quoted_condition_is_removed(self):
        self.assertTrue(self.drop("수산물 가공업체도 신청할 수 있어?", "아니요, 신청 대상은 수산물 가공·유통업체입니다 [N#a:0]."))
        self.assertTrue(self.drop("아직 전북에 사무실이 없는데 돼?", "아니요, 신청 대상은 전북 소재 기업 또는 이전 예정인 기업입니다 [N#a:0]."))
        self.assertTrue(self.drop("중견기업도 돼?", "아니요, 중견기업도 신청 대상입니다 [N#a:0]."))

    def test_question_asked_in_the_negative(self):
        self.assertTrue(self.drop("세금 밀리면 신청 못 해?", "아니요, 체납 업체는 지원 대상에서 제외됩니다 [N#a:0]."))
        self.assertFalse(self.drop("세금 밀리면 신청 못 해?", "네, 체납 업체는 지원 대상에서 제외됩니다 [N#a:0]."))

    def test_clear_conclusions_are_kept(self):
        for q, s in (("시흥 말고 다른 지역도 돼?", "아니요, 지원 대상은 시흥시 소재 중소기업입니다 [N#a:0]."),
                     ("프랜차이즈 가맹점도 돼?", "아니요, 프랜차이즈 가맹점은 제외됩니다 [N#a:0]."),
                     ("사업자등록 안 돼 있어도 가능해?", "아니요, 신청 대상은 사업자등록증이 있는 업체입니다 [N#a:0]."),
                     ("창업한 지 8년 됐는데 돼?", "아니요, 신청 대상은 업력 7년 이내 기업입니다 [N#a:0]."),
                     ("수산물 가공업체도 돼?", "네, 신청 대상은 수산물 가공업체입니다 [N#a:0].")):
            self.assertFalse(self.drop(q, s), s)


class TestAsked(unittest.TestCase):
    def test_asked_value_absent(self):
        for q, text, want in (
                ("대출 금리는 몇 %야?", "보증 수수료 연 0.8% 고정. 이차보전 지원사업과 중복 가능", "interest"),
                ("대출 금리는 몇 %야?", "대출금리 연 2.5%", None),
                ("평가 점수는 어떤 항목으로 매겨?", "평가점수 60점 이상 기업에 한해 지원", "score_items"),
                ("평가 항목이 뭐야?", "사업성(40), 기술성(30)", None),
                ("입주하면 임대료 내야 해?", "사무공간 무상 제공", None),
                ("임대료는 얼마야? 신청은 어떻게 해?", "이메일 접수", None)):  # 물음이 둘이면 거절하지 않는다
            self.assertEqual(F.asked_value_absent(q, [text]), want, q)

    def test_amount(self):
        self.assertTrue(F.amount_unanswered("창업자금은 최대 얼마까지 지원돼?", "이 사업은 창업자금을 지원합니다."))
        self.assertFalse(F.amount_unanswered("얼마까지 지원돼?", "최대 1억원을 지원합니다."))
        self.assertFalse(F.amount_unanswered("선정까지 얼마나 걸려?", "선정 결과는 개별 안내합니다."))

    def test_bare_claim(self):
        for s in ("가능합니다.", "네, 신청 대상에 해당합니다.", "아니요, 신청 대상이 아닙니다."):
            self.assertTrue(F.bare_claim(s), s)
        self.assertFalse(F.bare_claim("네, 창업 7년 이내 기업이 대상입니다."))

    def test_missing_contacts(self):
        src = {"N#m:0": "접수: 이메일(apply@example.org), 문의 02-123-4567"}
        self.assertEqual(F.missing_contacts("어떻게 신청해?", "이메일로 접수합니다.", src), ["· 이메일: apply@example.org [N#m:0]"])
        self.assertEqual(F.missing_contacts("어떻게 신청해?", "apply@example.org 이메일로 접수합니다.", src), [])
        src = {"N#m:0": "전화 : 1600-1572\n팩스 : 053-289-4999"}
        self.assertEqual(F.missing_contacts("어떻게 신청해?", "전화와 팩스로 접수합니다.", src),
                         ["· 전화: 1600-1572 [N#m:0]", "· 팩스: 053-289-4999 [N#m:0]"])
        self.assertEqual(F.missing_contacts("지원 대상이 누구야?", "이메일로 접수합니다.", src), [])


    def test_uncovered_condition(self):
        src = {"N#e:0": "용산구에 6개월 이상 거주하고 용산구에 사업자등록을 한 39세 이하 청년"}
        self.assertEqual(F.uncovered_condition("신청할 수 있어?", "아니요, 6개월 이상 거주해야 합니다.", src), ("N#e:0", src["N#e:0"]))
        self.assertIsNone(F.uncovered_condition("신청할 수 있어?", "네, " + src["N#e:0"] + "이 대상입니다.", src))
        step = {"N#apply_method:0": "방문 접수: 2층 고객상담실 (방문 전 전화 문의 필수)"}
        self.assertEqual(F.uncovered_step("신청은 어디로 가서 해?", "2층 고객상담실에서 합니다.", step), ("N#apply_method:0", step["N#apply_method:0"]))
        self.assertIsNone(F.uncovered_step("지원 금액이 얼마야?", "1억원입니다.", step))
        self.assertIsNone(F.uncovered_condition("나이 제한이 얼마야?", "39세 이하입니다.", src))


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestInAnswer(unittest.TestCase):
    def setUp(self):  # 기본은 끔(2026-12-28 팀장 결정). 여기서는 켜고 본다
        p = mock.patch.dict(os.environ, {"NOTICE_QA_ANSWER_FACTS": "1"})
        p.start()
        self.addCleanup(p.stop)

    def ask(self, q, *pieces):
        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        r = StreamRouter(lambda user: list(pieces))
        ev = run(build_notice_qa(retriever(), r, META.get, lambda: {"N1", "N2"}, crag="single"), q, notice_ids=["N1"])
        return r, ev[-1], "".join(e.get("text", "") for e in ev if e["type"] == "token")

    def test_value_not_in_notice_abstains_without_model_call(self):
        r, done, _ = self.ask("사업화 지원 자금의 대출 금리는 얼마야?", "사업화 자금 최대 1억 원을 지원합니다 [1].")
        self.assertEqual((r.calls, done["reason_code"]), ([], "NO_EVIDENCE"))

    def test_promise_without_citation_shows_source_instead_of_empty_text(self):
        for piece in ("네, 지원받을 수 있습니다.", "사업화 자금을 지원합니다 [없는#id:0]."):
            _, done, text = self.ask("지원 자금은 얼마인가요?", piece)
            self.assertIn("공고 원문을 그대로 옮깁니다", text, piece)
            self.assertIn("1억 원", text)
            self.assertNotIn("지원받을 수 있습니다", text)
            self.assertNotIn("없는#id", text)
            self.assertEqual(done["reason_code"], "OUTPUT_BLOCKED")

    def test_one_unknown_citation_does_not_discard_the_answer(self):
        _, done, text = self.ask("지원 자금은 얼마인가요?", "사업화 자금을 지원합니다 [없는#id:0]. ", "사업화 자금 최대 1억 원을 지원합니다 [1].")
        self.assertIn("최대 1억 원", text)
        self.assertNotIn("없는#id", text)
        self.assertNotIn("주관 기관이 판단", text)
        self.assertTrue(done["cited"])

    def test_answer_without_any_source_is_not_answered(self):
        _, done, text = self.ask("이거 괜찮은 사업이야?", "무조건 선정됩니다.")
        self.assertIn("주관 기관이 판단", text)
        self.assertNotIn("무조건", text)
        self.assertEqual((done["outcome"], done["cited"]), ("degraded", []))

    def only(self, **env):
        for k in ("NOTICE_QA_ANSWER_FACTS", "NOTICE_QA_KEEP_ANSWER"):
            os.environ.pop(k, None)
        os.environ.update(env)

    def test_default_is_off(self):
        for env in ({}, {"NOTICE_QA_ANSWER_FACTS": ""}, {"NOTICE_QA_ANSWER_FACTS": "0"}):
            self.only(NOTICE_QA_EVIDENCE_CHECK="0", **env)  # 물은 값이 없으면 거절하는 것은 원문 확인도 함께 쓴다(2027-01-02)
            r, _, _ = self.ask("사업화 지원 자금의 대출 금리는 얼마야?", "사업화 자금 최대 1억 원을 지원합니다 [1].")
            self.assertEqual(r.calls, ["answer_notice"], env)

    def test_keep_answer_is_on_by_default(self):
        """답이 사라지는 결함만 고친 것(2026-12-28)은 답변 사실 규칙을 꺼도 돈다."""
        self.only()
        _, _, text = self.ask("지원 자금은 얼마인가요?", "사업화 자금을 지원합니다 [없는#id:0]. ", "사업화 자금 최대 1억 원을 지원합니다 [1].")
        self.assertIn("최대 1억 원", text)
        self.assertNotIn("없는#id", text)
        _, _, text = self.ask("지원 자금은 얼마인가요?", "네, 지원받을 수 있습니다.")
        self.assertIn("공고 원문을 그대로 옮깁니다", text)
        self.assertNotIn("지원받을 수 있습니다", text)
        _, done, _ = self.ask("이거 괜찮은 사업이야?", "무조건 선정됩니다.")
        self.assertEqual(done["outcome"], "degraded")

    def test_keep_answer_can_be_turned_off(self):
        self.only(NOTICE_QA_KEEP_ANSWER="0")
        _, done, text = self.ask("지원 자금은 얼마인가요?", "사업화 자금을 지원합니다 [없는#id:0]. ", "사업화 자금 최대 1억 원을 지원합니다 [1].")
        self.assertNotIn("최대 1억 원", text)  # 예전 동작: 없는 구역 번호가 하나라도 있으면 답 전체를 바꾼다
        self.assertEqual((done["reason_code"], done["outcome"]), ("OUTPUT_BLOCKED", "answered"))


if __name__ == "__main__":
    unittest.main()
