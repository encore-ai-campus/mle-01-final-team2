"""공고 질의 한 번 호출 모드(NOTICE_QA_CRAG=single, 2026-12-15): 답변 모델 1번만 부르고, 근거가 없으면 표지로 거절한다.
네트워크·모델·데이터 없이 돈다(가짜 라우터).
"""
import os
import unittest
from unittest import mock

from tests.test_notice_qa_crag import HAS_DEPS, run


class _Handle:
    provider, fallback_depth, degraded = "fake", 0, False

    def __init__(self, pieces):
        self.pieces, self.usage = pieces, {"prompt_tokens": 10, "completion_tokens": 3}

    async def tokens(self):
        for p in self.pieces:
            yield p


class StreamRouter:
    """answer 스트림만 흉내 낸다. pieces_fn(sources 글) -> 토큰 조각들. generate(route 등)가 불리면 센다."""

    def __init__(self, pieces_fn):
        self.pieces_fn, self.calls, self.prompts = pieces_fn, [], []

    async def generate(self, role, messages, schema=None):
        self.calls.append(role)
        raise AssertionError("single 모드에서는 answer 말고 다른 모델 호출이 없어야 한다")

    async def open_stream(self, role, messages):
        self.calls.append(role)
        self.prompts.append(messages[0]["content"])
        return _Handle(self.pieces_fn(messages[-1]["content"]))

    def chain(self, role):
        return [object()]


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestSingleCall(unittest.TestCase):
    def build(self, router):
        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        return build_notice_qa(retriever(), router, META.get, lambda: {"N1", "N2"}, crag="single")

    def test_answers_with_one_model_call(self):
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return ["지원 내용은 ", f"운영 자금입니다 [{cid}]. ", "자세한 내용은 공고 원문에서 확인해 주세요."]

        r = StreamRouter(pieces)
        ev = run(self.build(r), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        done = ev[-1]
        self.assertEqual(r.calls.count("answer_notice"), 2)          # 답변 1번과, 나란히 도는 원문 확인 1번(2027-01-02)
        self.assertEqual(set(r.calls), {"answer_notice"})
        self.assertEqual(done["outcome"], "answered")
        self.assertIn("pass_hits", done["tools_used"])
        self.assertNotIn("output_check", done["tools_used"])
        self.assertIn("[근거 없음]", r.prompts[0])            # 판정 규칙을 답변 프롬프트에 붙였다
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("운영 자금", text)

    def test_number_in_notice_title_is_not_made_up(self):
        """2026-12-29 운영: "「2026년 …」는 …"처럼 이름을 밝힌 맞는 문장이 이름의 숫자 때문에 빠져 "확인되지 않았습니다"로 끝났다."""
        import re
        from unittest import mock

        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        def answer(extra=""):
            def pieces(user):
                return [f"「2026년 가나 지원 공고」는 {extra}운영 자금을 지원합니다 [{re.search(chr(34) + 'id' + chr(34) + ': "([^"]+)"', user).group(1)}]."]

            meta = {k: {**v, "title": "2026년 가나 지원 공고"} for k, v in META.items()}
            with mock.patch.dict("os.environ", {"NOTICE_QA_CRAG": "single"}):
                g = build_notice_qa(retriever(), StreamRouter(pieces), meta.get, lambda: {"N1", "N2"}, crag="single")
            return run(g, "지원 자금은 뭐야?", notice_ids=["N1"])[-1]["outcome"]

        self.assertEqual(answer(), "answered")
        self.assertEqual(answer("98765만원의 "), "held")  # 본문에 지어낸 숫자는 여전히 뺀다

    def test_abstain_mark_becomes_no_evidence_without_leaking(self):
        r = StreamRouter(lambda user: ["[근거", " 없음]"])     # 표지가 조각나 와도 가린다
        ev = run(self.build(r), "드론 자격증 학원비 지원")
        done = ev[-1]
        self.assertEqual((done["outcome"], done["reason_code"]), ("held", "NO_EVIDENCE"))
        self.assertEqual(r.calls, ["answer_notice"])
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("[근거", text)                       # 표지는 화면에 나가지 않는다
        self.assertIn("확인되지 않았습니다", text)

    def test_text_starting_with_bracket_is_not_abstain(self):
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return ["[", f"{cid}] 공고 기준으로 운영 자금을 지원합니다 [{cid}]. "]

        ev = run(self.build(StreamRouter(pieces)), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        self.assertEqual(ev[-1]["outcome"], "answered")

    def test_uncited_answer_becomes_abstain(self):
        r = StreamRouter(lambda user: ["공고 원문에서 입주 기간은 ", "확인해 보세요. ", "자세한 내용은 공고 원문에서 확인해 주세요."])
        ev = run(self.build(r), "입주 기간은 최대 몇 년이야?", notice_ids=["N1"])
        done = ev[-1]
        self.assertEqual((done["outcome"], done["reason_code"]), ("held", "NO_EVIDENCE"))
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("입주 기간은", text)                 # 얼버무린 문장은 나가지 않는다
        self.assertIn("확인되지 않았습니다", text)

    def test_numbered_citation_mapped_to_source_id(self):
        r = StreamRouter(lambda user: ["네, 운영 자금을 지원합니다[1]. ", "자세한 내용은 공고 원문에서 확인해 주세요."])
        ev = run(self.build(r), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        done = ev[-1]
        self.assertEqual(done["outcome"], "answered")
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("[1]", text)                         # 순번 대신 원문 id
        self.assertRegex(text, r"\[N1#[^\]]+\]")

    def test_no_answer_with_only_citations(self):
        """2026-12-24 성능 평가 600건 중 3건: 본문이 점검에서 빠지고 [근거]와 마무리 문장만 답으로 나갔다."""
        closing = ["\n\n", "자세한 내용은 공고 원문에서 확인해 주세요."]
        cases = {
            # 단정이라 뺀 문장: 그 문장이 단 근거의 원문을 대신 보여 준다
            "blocked": ("청년도 신청할 수 있어?", ["네, 청년은 신청 대상에 해당합니다.", "\n", "[1]", "[2]", *closing], "공고 원문을 그대로 옮깁니다"),
            # 근거가 줄을 바꿔 붙은 맞는 문장: 본문이 그대로 남는다
            "kept": ("지원 자금은 얼마인가요?", ["사업화 자금 최대 1억 원을 지원합니다.", "\n", "[1]", "[2]", *closing], "최대 1억 원을 지원합니다"),
            # 공고명에 있는 내용: 단 근거 구역에 낱말이 없어도 틀린 근거로 보지 않는다
            "title": ("지원 자금은 얼마인가요?", ["청년 창업을 지원하는 사업입니다.", "\n", "[2]", *closing], "청년 창업을 지원하는"),
            # 근거 표시만 온 답: 본문이 없으니 거절한다
            "bare": ("지원 자금은 얼마인가요?", ["[1]", "[2]", *closing], "확인되지 않았습니다"),
        }
        for name, (question, pieces, want) in cases.items():
            with self.subTest(name):
                ev = run(self.build(StreamRouter(lambda user, p=pieces: p)), question, notice_ids=["N1"])
                text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
                self.assertIn(want, text)

    def test_fix_off_reproduces_pre_fix_behavior(self):
        import os
        from unittest import mock

        r = StreamRouter(lambda user: ["공고 원문에서 확인해 보세요."])
        with mock.patch.dict(os.environ, {"NOTICE_QA_SINGLE_FIX": "0"}):
            ev = run(self.build(r), "입주 기간은 최대 몇 년이야?", notice_ids=["N1"])
        self.assertEqual(ev[-1]["outcome"], "answered")       # 보정 전: 근거 표시 없어도 그대로 낸다

    @mock.patch.dict(os.environ, {"NOTICE_QA_SHORT_IDS": "0"})  # 긴 id를 준 때의 형식
    def test_alternate_citation_formats_count_as_evidence(self):
        import re

        for fmt in ('[id: {c}]', '[id: "{c}"]', '[{{"id": "{c}"}}]'):
            def pieces(user, fmt=fmt):
                cid = re.search(r'"id": "([^"]+)"', user).group(1)
                return [f"네, 운영 자금을 지원합니다{fmt.format(c=cid)}. ", "자세한 내용은 공고 원문에서 확인해 주세요."]

            ev = run(self.build(StreamRouter(pieces)), "지원 자금은 얼마인가요?", notice_ids=["N1"])
            self.assertEqual(ev[-1]["outcome"], "answered", fmt)
            text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
            self.assertNotIn("id:", text, fmt)

    def test_affirm_sentence_dropped_not_whole_answer(self):
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"온라인으로 신청할 수 있습니다[{cid}]. ", f"접수는 누리집에서 합니다[{cid}]. "]

        ev = run(self.build(StreamRouter(pieces)), "신청은 어디서 해?", notice_ids=["N1"])
        done = ev[-1]
        self.assertEqual(done["outcome"], "answered")
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("누리집에서 합니다", text)             # 나머지 문장은 살린다
        self.assertNotIn("신청할 수 있습니다", text)          # 단정 문장만 뺀다
        self.assertNotIn("주관 기관이 판단합니다", text)       # 답 전체를 안전 문구로 바꾸지 않는다

    def test_eligibility_claim_dropped_other_sentences_kept(self):
        """평가 H012: '7년 미만' 조건인데 업력 7년 질문에 '신청 대상에 해당합니다'라고 단정했다. 단정 문장만 뺀다."""
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"네, 신청 대상에 해당합니다[{cid}]. ", f"접수는 K-Startup 누리집에서 합니다[{cid}]. "]

        ev = run(self.build(StreamRouter(pieces)), "업력이 7년이면 신청돼?", notice_ids=["N1"])
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertEqual(ev[-1]["outcome"], "answered")
        self.assertNotIn("해당합니다", text)
        self.assertIn("누리집에서 합니다", text)          # 근거 있는 다른 문장은 남는다

    def test_only_eligibility_claim_shows_source(self):
        """평가 Q080: 단정 문장뿐인 답은 그 문장이 인용한 공고 원문을 그대로 보여 준다."""
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"네, 신청 대상에 해당합니다[{cid}]. "]

        ev = run(self.build(StreamRouter(pieces)), "예전에 지원받았는데 또 신청해도 돼?", notice_ids=["N1"])
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("해당합니다", text)
        self.assertIn("공고 원문을 그대로 옮깁니다", text)

    def test_eligibility_claim_needs_eligible_verdict(self):
        from agent.agents.notice_qa import qa_output_guard

        cid, ok = "N1#eligibility_api:0", {"N1": {"verdict": "ELIGIBLE", "title": "공고"}}
        for claim in ("네, 신청 대상에 해당합니다", "네, 농업회사법인은 신청 대상에 포함됩니다", "예, 창업기업도 신청 대상입니다"):
            s = f"{claim}[{cid}]."
            self.assertEqual(qa_output_guard(s, {cid}, "이거 넣을 수 있어?", None), "contradiction", s)
            self.assertEqual(qa_output_guard(s, {cid}, "이거 넣을 수 있어?", {"N1": {"verdict": "NEEDS_CHECK"}}), "contradiction", s)
            self.assertIsNone(qa_output_guard(s, {cid}, "이거 넣을 수 있어?", ok), s)
        for fine in ("네, 피보험자 수가 5인 이상이면 신청 대상에 해당합니다", "지원 대상은 7년 미만 기업입니다", "네, 온라인으로 접수합니다"):
            self.assertIsNone(qa_output_guard(f"{fine}[{cid}].", {cid}, "이거 넣을 수 있어?", None), fine)

    def test_eligibility_claim_edge_cases(self):
        """부정문·확인 안내·비용 항목은 남기고, 질문의 조건을 되풀이한 단정은 뺀다."""
        from agent.agents.notice_qa import qa_output_guard

        cid, q = "N1#eligibility_api:0", "업력이 7년이면 신청돼?"
        for claim in ("네, 업력이 7년이면 신청 대상에 해당합니다", "네, 업력이 7년인 경우 신청 대상에 해당합니다",
                      "업력이 7년이므로 신청 대상에 해당합니다", "신청 대상에 해당합니다", "네, 신청 자격을 충족합니다"):
            self.assertEqual(qa_output_guard(f"{claim}[{cid}].", {cid}, q, None), "contradiction", claim)
        for fine in ("네, 신청 대상에 해당하지 않습니다", "네, 휴업 중인 기업은 신청 대상에 포함되지 않습니다",
                     "네, 신청 자격에 해당하는지는 공고 원문에서 확인해야 합니다", "네, 임차료도 지원 대상입니다",
                     "네, 업력이 7년 미만이면 신청 대상에 해당합니다"):
            self.assertIsNone(qa_output_guard(f"{fine}[{cid}].", {cid}, q, None), fine)

    def test_eligibility_claim_addressed_or_echoed_1222(self):
        """PR 468 검토에서 통과하던 단정. 사용자를 가리키거나 질문의 숫자를 되풀이하거나 '네, 가능합니다'로만 답한 문장."""
        from agent.agents.notice_qa import qa_output_guard

        cid, q = "N1#eligibility_api:0", "업력 7년인데 신청돼?"
        no, ok = {"N1": {"verdict": "INELIGIBLE", "title": "공고"}}, {"N1": {"verdict": "ELIGIBLE", "title": "공고"}}
        for claim in ("귀하는 신청 대상에 해당합니다", "따라서 귀사는 신청 자격을 충족합니다", "질문하신 기업은 지원 대상에 포함됩니다",
                      "따라서 신청 대상에 해당합니다", "네, 조건을 충족합니다", "네, 신청 요건에 부합합니다", "네, 대상에 해당합니다",
                      "업력 7년인 기업은 신청 대상에 해당합니다", "업력 7년 기업도 신청 대상에 포함됩니다", "네, 가능합니다", "네, 됩니다",
                      "귀하의 기업은 신청 대상에 해당합니다", "업력이 7년인 귀사는 신청 대상에 해당합니다", "그렇다면 신청 대상에 해당합니다"):
            s = f"{claim}[{cid}]."
            self.assertEqual(qa_output_guard(s, {cid}, q, None), "contradiction", s)
            self.assertEqual(qa_output_guard(s, {cid}, q, no), "contradiction", s)
            self.assertIsNone(qa_output_guard(s, {cid}, q, ok), s)

    def test_notice_rules_are_not_claims_1222(self):
        """공고 조건 설명, 부정문, 확인 안내, 신청 방법 답은 남긴다."""
        from agent.agents.notice_qa import qa_output_guard

        cid = "N1#eligibility_api:0"
        for q, fine in (("업력 7년인데 신청돼?", "업력 7년 미만인 기업은 신청 대상에 해당합니다"),
                        ("업력 7년인데 신청돼?", "따라서 창업 7년 이내 기업이 신청 대상입니다"),
                        ("업력 7년인데 신청돼?", "귀하가 신청 대상에 해당하는지는 공고 원문에서 확인해 주세요"),
                        ("업력 7년인데 신청돼?", "귀사는 신청 대상에 해당하지 않습니다"),
                        ("업력 7년인데 신청돼?", "귀사는 상시근로자 5인 이상이면 신청 대상에 해당합니다"),
                        ("업력 7년인데 신청돼?", "세부사업별 매출액 등 요건도 충족해야 합니다"),
                        ("업력 7년인데 신청돼?", "네, 7년 미만이면 조건을 충족합니다"),
                        ("업력 8년이면 안 돼?", "따라서 신산업 분야라면 업력 8년이어도 신청 대상에 포함될 수 있습니다"),
                        ("업력 7년인데 온라인으로 신청 가능해?", "네, 가능합니다"),
                        ("중복 신청 가능해?", "네, 가능합니다"),
                        ("창업 3년 이내만 돼?", "창업 3년 이내인 기업은 신청 대상에 해당합니다")):
            self.assertIsNone(qa_output_guard(f"{fine}[{cid}].", {cid}, q, None), fine)

    def test_zero_based_numbered_citation(self):
        r = StreamRouter(lambda user: ["네, 운영 자금을 지원합니다[0]. ", "자세한 내용은 공고 원문에서 확인해 주세요."])
        ev = run(self.build(r), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        self.assertEqual(ev[-1]["outcome"], "answered")
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("[0]", text)
        self.assertRegex(text, r"\[N1#[^\]]+\]")

    def test_number_not_in_cited_source_is_dropped(self):
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"네, 최대 9,876만 원을 지원합니다[{cid}]. "]   # 원문에 없는 금액

        ev = run(self.build(StreamRouter(pieces)), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        self.assertEqual((ev[-1]["outcome"], ev[-1]["reason_code"]), ("held", "NO_EVIDENCE"))
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("9,876", text)

    def test_number_check_off_keeps_sentence(self):
        import os
        import re
        from unittest import mock

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"네, 최대 9,876만 원을 지원합니다[{cid}]. "]

        with mock.patch.dict(os.environ, {"NOTICE_QA_NUMBER_CHECK": "0"}):
            ev = run(self.build(StreamRouter(pieces)), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        self.assertEqual(ev[-1]["outcome"], "answered")

    @mock.patch.dict(os.environ, {"NOTICE_QA_SHORT_IDS": "0"})  # 긴 id를 준 때의 형식
    def test_citation_without_notice_prefix(self):
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"네, 운영 자금을 지원합니다[{cid.split('#', 1)[1]}]. "]

        ev = run(self.build(StreamRouter(pieces)), "지원 자금은 얼마인가요?", notice_ids=["N1"])
        self.assertEqual(ev[-1]["outcome"], "answered")
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertRegex(text, r"\[N1#[^\]]+\]")

    # 가짜 검색기 원문과 상관없는 문장으로 다른 규칙을 보는 시험이라 2026-12-17 낱말 대조(NOTICE_QA_GROUNDING_CHECK)는 끈다
    @mock.patch.dict(os.environ, {"NOTICE_QA_GROUNDING_CHECK": "0"})
    def test_receive_phrase_rule_in_prompt_and_suggested_phrases_pass_guard(self):
        """규칙 11: '받을 수 있습니다'를 피하게 한다. 규칙이 권하는 표현은 출력 가드에 걸리지 않아야 한다(운영 Q117·Q157)."""
        import re

        from agent.guards import forbidden_output

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"이 사업은 인허가·보험 분야 상담을 제공합니다[{cid}]. "]

        r = StreamRouter(pieces)
        ev = run(self.build(r), "지원 내용이 뭐야? 어떤 상담 받을 수 있어?", notice_ids=["N1"])
        self.assertIn("받을 수 있습니다", r.prompts[0])        # 피할 표현을 프롬프트에 적었다
        self.assertEqual(ev[-1]["reason_code"], None)           # 권하는 표현은 막히지 않는다
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("상담을 제공합니다", text)
        self.assertTrue(forbidden_output("인허가 분야 상담을 받을 수 있습니다."))   # 가드 규칙은 그대로
        self.assertFalse(forbidden_output("이 사업은 마케팅 비용을 지원합니다."))

    def test_unknown_mode_rejected(self):
        from agent.agents import build_notice_qa
        from tests.test_orchestration import META, retriever

        with self.assertRaises(ValueError):
            build_notice_qa(retriever(), None, META.get, lambda: set(), crag="v3")


    def test_silence_inference_sentence_becomes_abstain(self):
        """규칙 12: '명시하지 않았으므로 해당합니다'(원문에 없음을 근거로 한 결론)는 빼고, 남는 근거 문장이 없으면 거절한다(운영 Q124)."""
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"공고 원문에서 사업주 가족에 대한 제한을 명시하지 않았으므로, 지원 대상에 해당합니다.[{cid}] "]

        r = StreamRouter(pieces)
        ev = run(self.build(r), "사업주 가족을 채용해도 지원 자금 받을 수 있어?", notice_ids=["N1"])
        self.assertIn("answer_notice", r.calls)                      # 검색으로 끝나지 않고 답변 모델까지 갔다
        self.assertIn("명시하지 않았으므로", r.prompts[0])     # 규칙 12를 프롬프트에 붙였다
        self.assertEqual((ev[-1]["outcome"], ev[-1]["reason_code"]), ("held", "NO_EVIDENCE"))
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertNotIn("해당합니다", text)
        self.assertNotIn("원문을 그대로 옮깁니다", text)      # 금지 표현처럼 원문을 옮기지 않는다

    def test_silence_inference_dropped_but_cited_sentence_kept(self):
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"지원 대상은 중소기업입니다[{cid}]. ", f"가족 채용 제한이 언급되어 있지 않으므로 가능합니다[{cid}]. "]

        ev = run(self.build(StreamRouter(pieces)), "가족을 채용해도 지원 자금 줘?", notice_ids=["N1"])
        self.assertEqual(ev[-1]["outcome"], "answered")
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("중소기업입니다", text)
        self.assertNotIn("않으므로", text)

    def _answer(self, question, *sentences):
        """sentences의 {id}를 첫 근거 id로 바꿔 답변 모델이 쓴 것처럼 흘린다. (마지막 이벤트, 화면 글)"""
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [x.replace("{id}", f"[{cid}]") + " " for x in sentences]

        ev = run(self.build(StreamRouter(pieces)), question, notice_ids=["N1"])
        return ev[-1], "".join(e.get("text", "") for e in ev if e["type"] == "token")

    def test_absence_conclusion_becomes_abstain(self):
        """'아니요, … 언급이 없습니다'(운영 모델 Q064): 뒤에 근거 문장이 있어도 거절한다."""
        done, text = self._answer("운영 자금 받으면 자부담금 내야 해?", "아니요, 공고 원문에는 자부담금에 대한 언급이 없습니다.{id}",
                                  "공고에 따르면 운영 자금을 지원합니다.{id}")
        self.assertEqual((done["outcome"], done["reason_code"]), ("held", "NO_EVIDENCE"))
        self.assertNotIn("아니요", text)

    def test_free_claim_without_source_becomes_abstain(self):
        """원문에 없는 '무료'(Q072): 근거 표시가 있든, 두 문장으로 나뉘든 화면에 나가지 않는다."""
        for sents in (["네, 비용은 무료입니다.{id}", "이 사업은 무료로 운영 자금을 지원합니다.{id}"],
                      ["네, 이 사업은 무료입니다.", "공고에 따르면 운영 자금을 지원하며, 별도의 비용 부담 항목은 명시되지 않았습니다.{id}"]):
            with self.subTest(sents[0]):
                done, text = self._answer("운영 자금 상담은 비용이 들어? 무료야?", *sents)
                self.assertEqual((done["outcome"], done["reason_code"]), ("held", "NO_EVIDENCE"))
                self.assertNotIn("무료입니다", text)

    def test_absence_conclusion_keeps_answer_to_other_question(self):
        """물음이 둘이면 결론 문장만 빼고 다른 물음의 답은 남긴다(Q026)."""
        done, text = self._answer("신청하면 다 돼? 지원 내용은 뭐야?", "아니요, 모두 되는지는 공고에 명시되어 있지 않습니다.{id}",
                                  "지원 내용은 운영 자금입니다.{id}")
        self.assertEqual(done["outcome"], "answered")
        self.assertNotIn("아니요", text)
        self.assertIn("운영 자금입니다", text)

    def test_absence_rule_patterns(self):
        from agent.agents.notice_qa import absence_conclusion, unsupported_free

        self.assertFalse(absence_conclusion("아니요, 온라인 신청은 공고에 안내되어 있지 않고 방문 접수 방식입니다."))  # 원문 내용이 결론
        self.assertFalse(absence_conclusion("아니요, 신청 대상은 중소기업입니다."))
        self.assertFalse(absence_conclusion("공고에는 운영 기간이 명시되어 있지 않습니다."))                       # 단정이 아니다
        self.assertTrue(unsupported_free("교육은 무료입니다.", ["교육을 제공한다"]))
        for src in ("참가비 무료", "교육비 전액 지원", "참가비 없음", "본인 부담금이 없다"):
            self.assertFalse(unsupported_free("교육은 무료입니다.", [src]), src)
        # 2026-12-23: 무료라는 말 없이 부담이 없다고 한 것도 같다
        for sent in ("비용은 들지 않습니다.", "네, 참가비는 내지 않습니다.", "자부담은 없습니다.", "비용 없이 참여합니다.", "수수료를 따로 받지 않습니다."):
            self.assertTrue(unsupported_free(sent, ["교육을 제공한다", "참가비 50,000원", "비용은 지원하지 않는다"]), sent)
            for src in ("수강료 무료", "자부담 없음", "참가비를 받지 않는다", "국비 100% 지원", "자부담 0%"):
                self.assertFalse(unsupported_free(sent, [src]), (sent, src))
        for sent in ("비용이 들 수 있습니다.", "비용이 없는지는 명시되어 있지 않습니다.", "비용은 지원하지 않습니다.", "제한은 없습니다."):
            self.assertFalse(unsupported_free(sent, ["교육을 제공한다"]), sent)
        for sent in ("무료가 아닙니다.", "무료인지는 명시되어 있지 않습니다."):
            self.assertFalse(unsupported_free(sent, ["교육을 제공한다"]), sent)

    @mock.patch.dict(os.environ, {"NOTICE_QA_GROUNDING_CHECK": "0"})  # 원문과 무관한 문장으로 '네,' 처리만 본다
    def test_leading_yes_removed_for_wh_question_only(self):
        """무엇·얼마를 묻는 질문에 붙인 첫머리 '네,'는 뗀다(운영 Q076·Q152). 예·아니요 질문은 그대로 둔다."""
        import re

        def pieces(user):
            cid = re.search(r'"id": "([^"]+)"', user).group(1)
            return [f"네, 평가는 서류와 발표로 합니다[{cid}]. "]

        def shown(question):
            ev = run(self.build(StreamRouter(pieces)), question, notice_ids=["N1"])
            return "".join(e.get("text", "") for e in ev if e["type"] == "token")

        self.assertTrue(shown("지원 자금은 얼마인가요?").startswith("평가는"))
        self.assertTrue(shown("지원 자금도 줘?").startswith("네,"))


if __name__ == "__main__":
    unittest.main()
