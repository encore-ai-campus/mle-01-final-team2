"""Final selective regressions using synthetic wording, not evaluation IDs."""
import unittest

from agent.agents.notice_qa import answer_requirements, assess_answer_evidence
from tests import test_notice_qa_sufficiency as sufficiency_tests
from tests.test_notice_qa_sufficiency import hit


class TestFinalGrade(unittest.TestCase):
    def assess(self, question, text):
        return assess_answer_evidence(question, [hit(text, section="title_body")])

    def test_declared_recipient_enumeration_without_trailing_etc(self):
        a = self.assess("창업 프로그램 졸업기업도 참가할 수 있어?", "올해 사업 선정기업 및 졸업기업의 참여를 바랍니다.")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("eligibility_context", a["covered"])
        self.assertIn("target", a["missing"])

    def test_exclusion_never_becomes_positive_eligibility(self):
        a = self.assess("졸업기업도 신청할 수 있어?", "지원대상: 중소기업. 졸업기업은 제외합니다.")
        self.assertNotEqual(a["status"], "FULL")
        self.assertIn("target", a["missing"])

    def test_positive_and_negative_condition_are_quoted_not_decided(self):
        for text in ["지원대상: 올해 선정기업 및 졸업기업", "지원대상: 미선정기업은 제외, 올해 선정기업 및 졸업기업"]:
            with self.subTest(text=text):
                a = self.assess("프로그램 졸업기업도 참가할 수 있어?", text)
                self.assertEqual(a["status"], "PARTIAL")
                self.assertEqual(a["covered"]["eligibility_context"][0]["text"], text)

    def test_consultation_fields_are_not_recipient_eligibility(self):
        a = self.assess("어느 분야 컨설팅을 받을 수 있나요?", "컨설팅 범위: 수출 인증, 계약 검토 및 제품 시험")
        self.assertEqual(a["status"], "FULL")
        self.assertNotIn("target", a["requirements"])

    def test_unknown_consultation_fields_remain_held(self):
        for text in ["상담 접수: 이메일", "상담분야: 미정, 추후 공지", "기업 및 소상공인 등"]:
            with self.subTest(text=text):
                a = self.assess("상담 분야를 알려주세요", text)
                self.assertEqual(a["status"], "INSUFFICIENT")

    def test_field_list_before_consultation_predicate(self):
        a = self.assess("어떤 분야 상담을 받을 수 있어?", "수출 인증, 제품 시험, 계약 검토 등 분야별 전문가 상담")
        self.assertEqual(a["status"], "FULL")

    def test_negative_consultation_list_not_accepted(self):
        a = self.assess("어떤 분야 상담을 받을 수 있어?", "컨설팅 범위: 제품 시험, 계약 검토는 상담 불가")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_explicit_support_list(self):
        a = self.assess("참여하면 어떤 것을 지원하나요?", "지원항목: 장비 대여, 시제품 촬영 및 전시 공간 제공")
        self.assertEqual(a["status"], "FULL")

    def test_narrative_support_with_objects_and_predicate(self):
        a = self.assess("참여하면 뭘 지원해줘?", "참여기업에게 생산 공정 진단 및 제품 설계 교육을 제공합니다.")
        self.assertEqual(a["status"], "FULL")

    def test_negative_support_list_not_accepted_as_positive(self):
        a = self.assess("지원 항목은 무엇인가요?", "지원항목: 법률 상담, 통역 서비스는 제공하지 않습니다.")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_section_and_topic_words_without_a_fact_are_insufficient(self):
        a = self.assess("지원 내용은 무엇인가요?", "기업 지원 프로그램 운영 안내")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_cost_membership_does_not_prove_standalone_support(self):
        a = self.assess("인쇄비만 따로 지원받을 수 있어?", "지원항목: 부스 임차료, 인쇄비 등 지원")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_similar_costs_do_not_prove_requested_amount(self):
        a = self.assess("제품 배송비는 최대 얼마까지 지원돼?", "지원항목: 제품 촬영, 전시 홍보 지원")
        self.assertNotEqual(a["status"], "FULL")
        self.assertNotIn("amount_limit", a["covered"])

    def test_multiple_demands_keep_missing_cost(self):
        a = self.assess("컨설팅 분야와 참가비를 알려주세요", "컨설팅 범위: 회계 감사, 계약 검토")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("cost", a["missing"])

    def test_unknown_narrative_is_not_guessed(self):
        a = self.assess("지원 내용은 무엇인가요?", "기업의 성장과 발전을 위해 함께합니다.")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_number_of_sessions_is_not_consultation_field_list(self):
        a = self.assess("컨설팅을 몇 회까지 받을 수 있어?", "컨설팅 범위: 회계 감사, 계약 검토")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_all_fields_list_does_not_imply_money_is_known(self):
        q = "컨설팅 분야는 무엇이고 참가비는 얼마인가요?"
        self.assertIn("consulting_fields", answer_requirements(q))
        a = self.assess(q, "컨설팅 범위: 회계 감사, 계약 검토")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("cost", a["missing"])


class TestFinalGradeIntegration(unittest.TestCase):
    def test_partial_consultation_response_marks_unknown_fee(self):
        s = sufficiency_tests.TestEvidenceSufficiency().run_graph(
            "컨설팅 분야와 참가비를 알려주세요", ["컨설팅 범위: 회계 감사, 계약 검토"])
        self.assertEqual(s["evidence_assessment"]["status"], "PARTIAL")
        self.assertIn("회계 감사", s["answer_text"])
        self.assertIn("확인이 필요", s["answer_text"])
        self.assertNotIn("무료", s["answer_text"])
