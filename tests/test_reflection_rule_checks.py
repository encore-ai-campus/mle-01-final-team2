"""Reflection 보강 규칙 대조(agent/grounding.py, 2026-12-17)와 밀집 검색 장애 기록(notice_qa.dense_fell_back).
모델·네트워크 없이 돈다(가짜 스트림 라우터, 가짜 임베더).
"""
import asyncio
import unittest

from agent.grounding import (
    content_terms,
    unsupported_uncited,
    verdict_conflict,
    weak_citation,
)
from tests.test_notice_qa_crag import HAS_DEPS
from tests.test_notice_qa_single import StreamRouter

ELIG = {"N1": {"verdict": "ELIGIBLE", "title": "청년 창업 지원"}}
NOT_ELIG = {"N1": {"verdict": "NOT_ELIGIBLE", "title": "청년 창업 지원"}}
SUPPORT = "지원 내용: 과제당 최대 1억 원(정부지원금)을 지원하며 기업 자부담은 총사업비의 25% 이상이다."
APPLY = "신청 방법: 범부처통합연구지원시스템(IRIS)에서 온라인으로 접수한다."


class TestVerdictConflict(unittest.TestCase):
    def test_deny_when_eligible(self):
        self.assertEqual(verdict_conflict("아쉽지만 이 공고의 신청 대상이 아닙니다 [N1#eligibility_api:0].", ELIG), "deny")

    def test_affirm_when_not_eligible(self):
        self.assertEqual(verdict_conflict("귀사는 지원 대상에 해당합니다 [N1#eligibility_api:0].", NOT_ELIG), "affirm")

    def test_consistent_sentences_pass(self):
        self.assertIsNone(verdict_conflict("판정 결과 신청 불가로 나왔습니다 [N1#eligibility_api:0].", NOT_ELIG))
        self.assertIsNone(verdict_conflict("판정 결과 이 공고는 신청 가능으로 나왔습니다 [N1#eligibility_api:0].", ELIG))
        self.assertIsNone(verdict_conflict("신청 대상이 아닙니다.", None))  # 판정이 없는 공고 질의에는 걸지 않는다

    def test_uncited_sentence_needs_one_verdict_value(self):
        mixed = {"N1": {"verdict": "ELIGIBLE"}, "N2": {"verdict": "NOT_ELIGIBLE"}}
        self.assertIsNone(verdict_conflict("신청 대상이 아닙니다.", mixed))
        self.assertEqual(verdict_conflict("신청 대상이 아닙니다 [N1#x:0].", mixed), "deny")
        self.assertIsNone(verdict_conflict("신청 대상이 아닙니다 [N2#x:0].", mixed))


class TestCitationSupport(unittest.TestCase):
    def test_miscited_sentence_is_weak(self):
        self.assertTrue(weak_citation("신청은 IRIS에서 온라인으로 접수합니다 [N#support_details:0].", [SUPPORT]))
        self.assertTrue(weak_citation("선정 기업은 해외 전시회 참가비도 별도로 지원받습니다 [N#support_details:0].", [SUPPORT]))

    def test_paraphrase_is_not_weak(self):
        self.assertFalse(weak_citation("신청은 IRIS에서 온라인으로 접수합니다 [N#apply_method:0].", [APPLY]))
        self.assertFalse(weak_citation("과제당 최대 1억 원을 지원합니다 [N#support_details:0].", [SUPPORT]))
        self.assertFalse(weak_citation("판정 결과 이 공고는 신청 가능으로 나왔습니다 [N#eligibility_api:0].", [SUPPORT]))

    def test_uncited_claim(self):
        texts = [SUPPORT, APPLY]
        self.assertTrue(unsupported_uncited("선정되면 다음 해에도 자동으로 연장 지원됩니다.", texts))
        self.assertFalse(unsupported_uncited("자세한 내용은 공고 원문에서 확인해 주세요.", texts))
        self.assertFalse(unsupported_uncited("신청 기간은 공고에 명시되어 있지는 않습니다.", texts))
        self.assertFalse(unsupported_uncited("온라인으로 접수합니다.", texts))

    def test_title_quotes_are_not_terms(self):
        self.assertEqual(content_terms("「해외 전시회 참가 지원」은 온라인 접수입니다."), ["온라인", "접수"])


def _run(qa, req):
    from agent.agents.notice_qa import run_qa

    async def go():
        return [e async for e in run_qa(qa, req)]

    return asyncio.run(go())


def _text(ev):
    return "".join(e.get("text", "") for e in ev if e["type"] == "token")


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestSingleModeIntegration(unittest.TestCase):
    def build(self, router, fail=False):
        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        return build_notice_qa(retriever(fail=fail), router, META.get, lambda: {"N1", "N2"}, crag="single")

    def test_miscited_and_uncited_sentences_dropped(self):
        pieces = ["사업화 자금은 최대 1억 원입니다 [N1#support_details:0]. ",
                  "신청은 IRIS 시스템에서 우편으로 받습니다 [N1#support_details:0]. ",
                  "선정되면 다음 해에도 자동으로 연장 지원됩니다. ",
                  "누리집에서 온라인으로 접수합니다 [N1#apply_method:0]."]
        ev = _run(self.build(StreamRouter(lambda u: pieces)), {"question": "지원 금액과 신청 방법 알려줘", "notice_ids": ["N1"]})
        text, done = _text(ev), ev[-1]
        self.assertIn("최대 1억 원", text)
        self.assertIn("온라인으로 접수", text)
        self.assertNotIn("IRIS", text)
        self.assertNotIn("자동으로 연장", text)
        self.assertEqual(done["failures"].get("answer_grounding"), "uncited_claim:1,weak_citation:1")

    def test_uncited_number_dropped(self):
        pieces = ["사업화 자금은 최대 1억 원입니다 [N1#support_details:0]. ", "보통 경쟁률은 15대 1 수준입니다."]
        ev = _run(self.build(StreamRouter(lambda u: pieces)), {"question": "지원 금액 알려줘", "notice_ids": ["N1"]})
        self.assertNotIn("15대", _text(ev))
        self.assertEqual(ev[-1]["failures"].get("answer_grounding"), "uncited_number:1")

    def test_verdict_conflict_dropped(self):
        pieces = ["아쉽지만 이 공고의 신청 대상이 아닙니다 [N1#apply_method:0]. ",
                  "누리집에서 온라인으로 접수합니다 [N1#apply_method:0]."]
        req = {"question": "이 공고 신청 가능해? 신청 방법은?", "notice_ids": ["N1"], "eligibility_verdicts": ELIG}
        ev = _run(self.build(StreamRouter(lambda u: pieces)), req)
        self.assertNotIn("대상이 아닙니다", _text(ev))
        self.assertIn("온라인으로 접수", _text(ev))
        self.assertEqual(ev[-1]["failures"].get("answer_grounding"), "verdict_conflict:1")

    def test_clean_answer_untouched(self):
        pieces = ["사업화 자금은 최대 1억 원입니다 [N1#support_details:0]. ", "누리집에서 온라인으로 접수합니다 [N1#apply_method:0]."]
        ev = _run(self.build(StreamRouter(lambda u: pieces)), {"question": "지원 금액과 신청 방법 알려줘", "notice_ids": ["N1"]})
        self.assertNotIn("answer_grounding", ev[-1]["failures"])
        self.assertEqual(ev[-1]["outcome"], "answered")

    def test_json_citation_sentence_is_kept(self):
        """9B가 [{"id": …}, {"id": …}] 꼴로 근거를 달면 근거 없는 문장으로 빠지던 것(2026-12-17 Q061)."""
        pieces = ['사업화 자금은 최대 1억 원입니다 [{"id": "N1#support_details:0"}, {"id": "N1#apply_method:0"}]. ',
                  "누리집에서 온라인으로 접수합니다 [N1#apply_method:0]."]
        ev = _run(self.build(StreamRouter(lambda u: pieces)), {"question": "지원 금액과 신청 방법 알려줘", "notice_ids": ["N1"]})
        text = _text(ev)
        self.assertIn("최대 1억 원입니다 [N1#support_details:0][N1#apply_method:0]", text)
        self.assertNotIn("answer_grounding", ev[-1]["failures"])

    def test_missing_part_filled_from_source(self):
        """물은 신청 방법을 빠뜨리면 그 구역 원문을 그대로 덧붙인다. 다 답했으면 붙이지 않는다."""
        pieces = ["사업화 자금은 최대 1억 원입니다 [N1#support_details:0]. ", "자세한 내용은 공고 원문에서 확인해 주세요."]
        ev = _run(self.build(StreamRouter(lambda u: pieces)), {"question": "지원 금액과 신청 방법 알려줘", "notice_ids": ["N1"]})
        text = _text(ev)
        self.assertIn("접수 방법 원문:", text)
        self.assertIn("[N1#apply_method:0]", text)
        self.assertIn("fill_missing:apply_method", ev[-1]["tools_used"])
        self.assertNotIn("answer_fill", ev[-1]["failures"])
        self.assertLess(text.index("접수 방법 원문"), text.index("자세한 내용은"))

    def test_not_found_claim_replaced_by_source(self):
        pieces = ["사업화 자금은 최대 1억 원입니다 [N1#support_details:0]. ", "신청 방법은 공고에서 확인되지 않습니다."]
        ev = _run(self.build(StreamRouter(lambda u: pieces)), {"question": "지원 금액과 신청 방법 알려줘", "notice_ids": ["N1"]})
        self.assertNotIn("확인되지 않습니다", _text(ev))
        self.assertIn("[N1#apply_method:0]", _text(ev))

    def test_fill_off_by_env(self):
        from unittest import mock

        pieces = ["사업화 자금은 최대 1억 원입니다 [N1#support_details:0]."]
        with mock.patch.dict("os.environ", {"NOTICE_QA_FILL_MISSING": "0"}):
            qa = self.build(StreamRouter(lambda u: pieces))
        ev = _run(qa, {"question": "지원 금액과 신청 방법 알려줘", "notice_ids": ["N1"]})
        self.assertNotIn("원문:", _text(ev))
        self.assertFalse(any(t.startswith("fill_missing") for t in ev[-1]["tools_used"]))

    ONE_OF_TWO = ["「청년 창업 지원」은 누리집에서 온라인으로 접수합니다 [N1#apply_method:0]. ", "자세한 내용은 공고 원문에서 확인해 주세요."]

    def ask_both(self, question, pieces=None):
        return _run(self.build(StreamRouter(lambda u: pieces or self.ONE_OF_TWO)), {"question": question, "notice_ids": ["N1", "N2"]})

    def test_skipped_notice_filled_from_source(self):
        """2026-12-24 운영: 공고 3건의 신청 방법을 물었는데 1건만 설명했다. 빠진 공고는 원문을 옮긴다."""
        ev = self.ask_both("내 조건으로 신청 가능한 공고 찾아주고 신청 방법도 알려줘")
        text = _text(ev)
        self.assertIn("「소상공인 지원」 접수 방법 원문: 우편 또는 방문 접수", text)
        self.assertIn("[N2#apply_method:0]", text)
        self.assertNotIn("「청년 창업 지원」 접수 방법 원문", text)  # 이미 답한 공고는 되풀이하지 않는다
        self.assertLess(text.index("「소상공인 지원」"), text.index("자세한 내용은"))
        self.assertIn("fill_notices", ev[-1]["tools_used"])
        self.assertIn("N2#apply_method:0", ev[-1]["cited"])
        self.assertEqual(ev[-1]["outcome"], "answered")

    def test_missing_source_is_said(self):
        """원문에서 그 항목을 찾지 못하면 지어내지 않고 원문 확인을 안내한다."""
        text = _text(self.ask_both("신청 방법과 문의처 알려줘"))
        self.assertIn("「소상공인 지원」 접수 방법 원문:", text)
        self.assertRegex(text, r"「소상공인 지원」 [^\n]*: 공고 원문에서 확인해 주세요")

    def test_all_notices_answered_or_pick_one_untouched(self):
        both = [self.ONE_OF_TWO[0], "「소상공인 지원」은 우편 또는 방문 접수입니다 [N2#apply_method:0]. "]
        for q, pieces in (("신청 방법 알려줘", both), ("어느 공고가 온라인 접수야?", None), ("지원 금액 알려줘", None)):
            ev = self.ask_both(q, pieces)
            self.assertNotIn("fill_notices", ev[-1]["tools_used"], q)

    def test_embedding_down_recorded_as_bm25_fallback(self):
        pieces = ["누리집에서 온라인으로 접수합니다 [N1#apply_method:0]."]
        ev = _run(self.build(StreamRouter(lambda u: pieces), fail=True), {"question": "신청 방법 알려줘", "notice_ids": ["N1"]})
        done = ev[-1]
        self.assertEqual([e["mode"] for e in ev if e["type"] == "retrieval"], ["bm25"])
        self.assertEqual(done["failures"].get("retrieval"), "dense_unavailable_bm25")
        self.assertIn("dense_search:failed", done["tools_used"])
        self.assertEqual(done["outcome"], "answered")

    def test_healthy_dense_not_recorded(self):
        pieces = ["누리집에서 온라인으로 접수합니다 [N1#apply_method:0]."]
        ev = _run(self.build(StreamRouter(lambda u: pieces)), {"question": "신청 방법 알려줘", "notice_ids": ["N1"]})
        self.assertEqual([e["mode"] for e in ev if e["type"] == "retrieval"], ["hybrid"])
        self.assertNotIn("retrieval", ev[-1]["failures"])
        self.assertNotIn("dense_search:failed", ev[-1]["tools_used"])


class TestDenseFellBack(unittest.TestCase):
    def test_rules(self):
        from agent.agents.notice_qa import dense_fell_back

        class R:
            dense_ready = True

        class NoDense:
            dense_ready = False

        self.assertTrue(dense_fell_back(R(), {"mode": "bm25"}, "신청", None))
        self.assertFalse(dense_fell_back(R(), {"mode": "hybrid"}, "신청", None))
        self.assertFalse(dense_fell_back(NoDense(), {"mode": "bm25"}, "신청", None))  # 밀집 색인이 없는 배포
        self.assertFalse(dense_fell_back(R(), {"mode": "bm25"}, "  ", None))         # 빈 질의
        self.assertFalse(dense_fell_back(R(), {"mode": "bm25"}, "신청", set()))      # 빈 범위


if __name__ == "__main__":
    unittest.main()


class TestParenthesisInSource(unittest.TestCase):
    def test_bracketed_syllable_matches(self):
        # 원문 '대학(원)생'을 답이 '대학원생'으로 쓴 경우는 근거 있는 문장이다(12-17 실제 답 Q021)
        src = ["제조·설계·메이커 분야에 관심 있는 (예비)창업자, 대학(원)생, 일반인"]
        self.assertFalse(weak_citation("네, 대학원생도 신청 대상에 포함됩니다[KSTARTUP:1#eligibility_api:0].", src))

    def test_list_intro_sentence_is_not_a_claim(self):
        # 목록 머리 문장은 내용 주장이 아니다(12-17 4차 실제 답 Q043·Q099)
        self.assertFalse(unsupported_uncited("네, 선정 절차는 다음과 같습니다.", ["서면평가 후 면접평가"]))
