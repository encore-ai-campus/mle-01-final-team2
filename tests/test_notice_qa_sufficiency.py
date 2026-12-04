"""Conservative field/value evidence validation; no external model calls."""
import asyncio
import hashlib
import unittest
from unittest.mock import AsyncMock

from agent.agents.notice_qa import (
    answer_requirements,
    assess_answer_evidence,
    build_notice_qa,
)
from agent.rag.hybrid import HybridRetriever
from tests.test_search_eligibility import chunk, engine, metadata


def hit(text, i=0, section="apply_method"):
    return {"chunk": {**chunk(i), "text": text, "section": section}, "score": 1.0}


class TestEvidenceSufficiency(unittest.TestCase):
    def assess(self, question, text, section="apply_method"):
        return assess_answer_evidence(question, [hit(text, section=section)])

    def test_method_relation_without_lexical_overlap(self):
        a = self.assess("신청은 어디서 해?", "이메일 접수")
        self.assertEqual(a["status"], "FULL")
        self.assertEqual(a["requirements"], ["apply_method"])

    def test_partial_fee_and_method(self):
        a = self.assess("참가비 내야 돼? 신청은 어디서 해?", "온라인 접수 (구글폼)")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("cost", a["missing"])

    def test_documents_and_method_are_distinct(self):
        a = self.assess("신청은 어디로 하고 뭘 내야 돼?", "이메일 접수")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("documents", a["missing"])

    def test_email_is_not_a_document_list(self):
        a = self.assess("이메일로 신청할 때 어떤 서류를 내야 돼?", "이메일 접수")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_explicit_document_list(self):
        a = self.assess("제출 서류는 무엇인가요?", "제출서류: 신청서, 사업계획서")
        self.assertEqual(a["status"], "FULL")

    def test_other_documents_need_more_than_named_document(self):
        a = self.assess("사업계획서 말고 다른 서류도 내야 해?", "제출서류: 사업계획서")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_complete_list_not_inferred(self):
        a = self.assess("모든 제출 서류를 알려줘", "제출서류: 신청서, 사업계획서")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("complete_documents", a["missing"])

    def test_rate_repayment_and_amount_do_not_conflict(self):
        self.assertEqual(answer_requirements("융자 금리는 몇 퍼센트고 상환기간은 얼마나 돼?"), ["interest", "repayment"])
        a = self.assess("융자 금리는 몇 퍼센트고 상환기간은 얼마나 돼?", "지원 한도 1억원 이내", "support_details")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_explicit_rate_and_duration(self):
        a = self.assess("금리와 상환기간을 알려줘", "금리 연 2.5%\n상환기간 5년")
        self.assertEqual(a["status"], "FULL")

    def test_rate_without_duration_is_partial(self):
        a = self.assess("금리와 상환기간을 알려줘", "금리 연 2.5%")
        self.assertEqual(a["status"], "PARTIAL")

    def test_operating_period_is_not_application_channel(self):
        a = self.assess("온라인 채용관은 언제부터 언제까지 운영돼?", "온라인 접수 (구글폼)")
        self.assertEqual(a["status"], "INSUFFICIENT")
        self.assertEqual(a["requirements"], ["operating_period"])

    def test_visit_does_not_prove_online_unavailable(self):
        a = self.assess("온라인으로 신청 가능해? 어디로 가야 돼?", "방문 접수")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("online", a["missing"])

    def test_per_unit_amount_does_not_prove_personal_maximum(self):
        a = self.assess("개인이면 최대 얼마까지 받을 수 있어?", "어선 1척당 150만원 정액 지급", "title_summary")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("amount_limit", a["missing"])

    def test_consultant_choice_not_inferred_from_email(self):
        a = self.assess("신청은 어떻게 해? 컨설턴트는 직접 골라야 해?", "이메일 접수")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("consultant_selection", a["missing"])

    def test_costs_need_values_not_general_benefits(self):
        a = self.assess("임대료나 관리비는 얼마 내야 돼?", "회의실 및 공간 이용 지원", "support_details")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_lexical_relevance_does_not_imply_sufficiency(self):
        a = self.assess("제출 서류", "제출 서류는 추후 확인 필요")
        self.assertTrue(a["related_ids"])
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_section_only_cannot_prove_sufficiency(self):
        self.assertEqual(self.assess("지원금 최대 금액은?", "멘토링 제공", "support_details")["status"], "INSUFFICIENT")

    def test_unknown_conjunct_prevents_full(self):
        a = self.assess("신청 방법과 보험 가입 여부는?", "이메일 접수")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("unresolved", a["missing"])

    def test_ordered_procedure_has_explicit_stages(self):
        a = self.assess("선정 절차는 어떻게 진행돼?", "요건검토 → 발표평가 → 심사위원회", "evaluation")
        self.assertEqual(a["status"], "FULL")
        self.assertEqual(self.assess("선정 절차는 어떻게 진행돼?", "평가 안내", "evaluation")["status"], "INSUFFICIENT")

    def test_target_evidence_does_not_decide_applicant_eligibility(self):
        a = self.assess("예비창업자도 신청할 수 있어?", "중소기업, 예비창업자 등", "eligibility_api")
        self.assertEqual(a["status"], "PARTIAL")
        self.assertIn("business_age", a["missing"])
        self.assertIn("eligibility_context", a["covered"])

    def test_receiving_money_is_not_a_question_about_amount(self):
        a = self.assess("사업주 가족을 채용해도 지원금 받을 수 있어?", "지원 금액 100만원 지급", "support_details")
        self.assertEqual(a["status"], "INSUFFICIENT")

    def test_frequency_is_not_a_question_about_recipient_groups(self):
        a = self.assess("한 기업이 몇 번까지 상담받을 수 있어?", "기업 및 소상공인 등", "eligibility_api")
        self.assertEqual(a["status"], "INSUFFICIENT")
        self.assertIn("frequency", a["missing"])

    def run_graph(self, question, texts, *, router=None, crag="v1", excluded=False):
        docs = [hit(text, i)["chunk"] for i, text in enumerate(texts)]
        for c in docs:
            c["content_hash"] = hashlib.sha256(c["text"].encode()).hexdigest()
        records = [metadata(c) for c in docs[:1] if excluded] if excluded else [metadata(c) for c in docs]
        view = engine(docs).with_search_eligibility(records)
        r = HybridRetriever(view.chunks, view.bm25)
        graph = build_notice_qa(r, router, lambda _: {"title": "Mock"}, lambda: {"N1"}, crag=crag,
                                reranker=None, expand=True, intent_expansion=True, evidence_validation=True)
        return asyncio.run(graph.ainvoke({"question": question, "notice_ids": ["N1"], "rewrites": 0,
                                           "tools_used": [], "failures": {}}))

    def test_partial_answers_only_supported_fields_without_model(self):
        router = AsyncMock()
        s = self.run_graph("참가비와 신청 방법은?", ["이메일 접수"], router=router)
        self.assertEqual(s["evidence_assessment"]["status"], "PARTIAL")
        self.assertIn("확인이 필요", s["answer_text"])
        self.assertIn("이메일 접수", s["answer_text"])
        self.assertNotIn("무료", s["answer_text"])
        router.open_stream.assert_not_called()
        router.generate.assert_not_called()

    def test_insufficient_rewrites_once_then_holds(self):
        s = self.run_graph("제출 서류를 알려줘", ["이메일 접수"])
        self.assertEqual(s["outcome"], "held")
        self.assertEqual(s["rewrites"], 1)
        self.assertEqual(s.get("cited", []), [])

    def test_v2_without_model_uses_same_conservative_policy(self):
        s = self.run_graph("참가비와 신청 방법은?", ["이메일 접수"], crag="v2")
        self.assertEqual(s["evidence_assessment"]["status"], "PARTIAL")

    def test_filtered_neighbors_never_supply_missing_fee(self):
        s = self.run_graph("참가비와 신청 방법은?", ["이메일 접수", "참가비: 무료"], excluded=True)
        self.assertEqual(s["evidence_assessment"]["status"], "PARTIAL")
        self.assertNotIn("무료", s["answer_text"])
        self.assertNotIn(chunk(1)["chunk_id"], s["cited"])

    def test_guarantee_in_source_not_repeated(self):
        s = self.run_graph("지원 금액은 얼마야?", ["지원 금액 100만원, 무조건 선정됩니다."])
        self.assertNotIn("무조건", s.get("answer_text", ""))
        self.assertNotIn("선정됩니다", s.get("answer_text", ""))

    def test_full_model_input_excludes_unchecked_statements(self):
        from agent.llm import LLMError

        class Router:
            messages = None

            async def open_stream(self, role, messages):
                self.messages = messages
                raise LLMError("mock failure")

        router = Router()
        q = "신청은 어디서 해?"
        self.run_graph(q, ["이메일 접수\nUNVERIFIED_OTHER_TOPIC"], router=router)
        self.assertTrue(router.messages[-1]["content"].endswith("질문: " + q))
        self.assertNotIn("UNVERIFIED_OTHER_TOPIC", router.messages[-1]["content"])

    def test_full_path_keeps_invalid_citation_guard(self):
        class Stream:
            degraded = False
            usage = None
            provider = "mock"
            fallback_depth = 0
            closed = False

            async def tokens(self):
                try:
                    yield "접수 안내입니다 [N9#support_details:0]. "
                    yield "SHOULD_NOT_STREAM"
                finally:
                    self.closed = True

        stream = Stream()

        class Router:
            async def open_stream(self, role, messages):
                return stream

        s = self.run_graph("신청은 어디서 해?", ["이메일 접수"], router=Router())
        self.assertEqual(s["reason_code"], "OUTPUT_BLOCKED")
        self.assertTrue(stream.closed)
        self.assertNotIn("SHOULD_NOT_STREAM", s.get("answer_text", ""))
