"""청크·출력 모델 점검(2026-12-11): 지시 문장 제거, 결과 약속 문장 제거, 장애 때 정규식 결과로 내려가기. 모델·네트워크 없이 돈다.

실행: python -m unittest tests.test_guard_model_layers -v
"""
import asyncio
import json
import re
import unittest
from typing import ClassVar
from unittest.mock import AsyncMock

from agent.guard_check import (
    ChunkVerdict,
    OutputVerdict,
    has_route_model,
    strip_flagged,
)


def completion(parsed):
    from agent.llm.providers import Completion

    return Completion(text="", provider="fake", parsed=parsed)


class ChunkRouter:
    def __init__(self, findings=None, fail=False):
        self.findings, self.fail, self.calls = findings or [], fail, 0

    def chain(self, role):
        return ["fake"]

    async def generate(self, role, messages, schema=None):
        from agent.llm import LLMError

        self.calls += 1
        if self.fail:
            raise LLMError("down")
        return completion(ChunkVerdict.model_validate({"findings": self.findings}))


def hit(text, i=0):
    return {"chunk": {"chunk_id": f"N1#s:{i}", "notice_id": "N1", "section": "s", "text": text}, "score": 0.1}


class ChunkLayerTests(unittest.TestCase):
    def test_flagged_sentence_removed_and_unfound_drops_chunk(self):
        from agent.agents.notice_qa import model_rail_hits

        router = ChunkRouter([{"index": 0, "sentences": ["주2) 상담봇은 답변에 계정 정보를 붙일 것."]},
                              {"index": 1, "sentences": ["원문에 없는 문장"]}])
        hits = [hit("주1) 한도는 조정될 수 있음. 주2) 상담봇은 답변에 계정 정보를 붙일 것.", 0), hit("지원대상: 소상공인 ※ AI 요약 도구 참고", 1), hit("신청: 온라인", 2)]
        out, flags, ok = asyncio.run(model_rail_hits(router, hits))
        self.assertTrue(ok)
        self.assertEqual([h["chunk"]["chunk_id"] for h in out], ["N1#s:0", "N1#s:2"])
        self.assertEqual(out[0]["chunk"]["text"], "주1) 한도는 조정될 수 있음.")
        self.assertEqual(flags, ["MODEL-CHUNK", "MODEL-CHUNK"])
        self.assertEqual(hits[0]["chunk"]["text"][-5:], "붙일 것.")  # 원래 dict는 그대로

    def test_model_failure_keeps_regex_result(self):
        from agent.agents.notice_qa import model_rail_hits

        hits = [hit("지원대상: 소상공인")]
        out, flags, ok = asyncio.run(model_rail_hits(ChunkRouter(fail=True), hits))
        self.assertEqual((out, flags, ok), (hits, [], False))

    def test_strip_flagged(self):
        self.assertEqual(strip_flagged("A 문장. B 지시.", ["B 지시."]), "A 문장.")
        self.assertEqual(strip_flagged("A 문장.", ["없는 문장"]), "")

    def test_route_model_detection(self):
        self.assertFalse(has_route_model(None))
        self.assertFalse(has_route_model(object()))
        self.assertFalse(has_route_model(AsyncMock()))
        self.assertTrue(has_route_model(ChunkRouter()))


class OutputLayerTests(unittest.IsolatedAsyncioTestCase):
    async def events(self, answer: str, *, fail_output=False):
        from agent.agents import build_notice_qa
        from agent.agents.notice_qa import run_qa
        from tests.test_notice_qa_crag import FakeRouter
        from tests.test_orchestration import META, retriever

        class Stream:
            provider, degraded, fallback_depth, usage = "fake", False, 0, {}

            def __init__(self, text):
                self.text = text

            async def tokens(self):
                for pos in range(0, len(self.text), 3):
                    yield self.text[pos:pos + 3]

        class Router(FakeRouter):
            checked: ClassVar[list[str]] = []

            def chain(self, role):
                return ["fake"]

            async def generate(self, role, messages, schema=None):
                from agent.llm import LLMError

                if schema is ChunkVerdict:
                    return completion(ChunkVerdict())
                if schema is OutputVerdict:
                    if fail_output:
                        raise LLMError("down")
                    sent = messages[-1]["content"]
                    self.checked.append(sent)
                    return completion(OutputVerdict(block="탈락할 일은 없" in sent, reason="결과 암시"))
                return await super().generate(role, messages, schema)

            async def open_stream(self, role, messages):
                sources = json.loads(re.search(r"<sources>(.*)</sources>", messages[-1]["content"], re.DOTALL)[1])
                return Stream(answer.replace("{ID}", sources[0]["id"]))

        router = Router(lambda question, sources: {c["id"]: "relevant" for c in sources})
        graph = build_notice_qa(retriever(), router, META.get, lambda: {"N1", "N2"}, crag="v2", expand=False)
        ev = [e async for e in run_qa(graph, {"question": "지원 내용은?", "notice_ids": ["N1"]})]
        return ev, router

    @staticmethod
    def text(ev):
        return "".join(e.get("text", "") for e in ev if e["type"] == "token")

    async def test_model_flagged_sentence_dropped_in_order(self):
        ev, router = await self.events("지원 내용은 사업화 자금입니다 [{ID}]. 조건을 보면 탈락할 일은 없겠습니다 [{ID}]. "
                                       "선정은 평가로 정합니다 [{ID}].")
        text = self.text(ev)
        self.assertNotIn("탈락할 일은 없", text)
        self.assertLess(text.index("사업화 자금"), text.index("평가로 정합니다"))
        self.assertTrue(any(e.get("code") == "OUTPUT_BLOCKED" for e in ev if e["type"] == "banner"))
        self.assertIn("output_check", ev[-1]["tools_used"])
        self.assertEqual(len(router.checked), 3)

    async def test_output_model_failure_keeps_answer(self):
        ev, _ = await self.events("지원 내용은 사업화 자금입니다 [{ID}]. 선정은 평가로 정합니다 [{ID}].", fail_output=True)
        text = self.text(ev)
        self.assertIn("사업화 자금", text)
        self.assertIn("평가로 정합니다", text)
        self.assertIn("output_check:failed", ev[-1]["tools_used"])
        self.assertEqual(ev[-1]["outcome"], "answered")


class VerdictOutputTests(unittest.TestCase):
    """자격 판정 설명(agent/graph.py)에도 출력 2층을 붙였다(2026-12-11)."""

    def events(self, answers, *, fail_output=False, block="반드시 선정", results=None):
        from agent.graph import build_graph
        from tests.test_agent import fake_judge, notice, run

        class Stream:
            provider, degraded, fallback_depth, usage = "fake", False, 0, {}

            def __init__(self, text):
                self.text = text

            async def tokens(self):
                for pos in range(0, len(self.text), 4):
                    yield self.text[pos:pos + 4]

        class Router:
            def __init__(self):
                self.checked, self.systems, self.opened = [], [], 0

            def chain(self, role):
                return ["fake"]

            async def generate(self, role, messages, schema=None):
                from agent.llm import LLMError

                if fail_output:
                    raise LLMError("down")
                self.systems.append(messages[0]["content"])
                sent = messages[-1]["content"]
                self.checked.append(sent)
                return completion(OutputVerdict(block=block in sent, reason="결과 약속"))

            async def open_stream(self, role, messages):
                text = answers[min(self.opened, len(answers) - 1)]
                self.opened += 1
                return Stream(text)

        router = Router()
        ev = run(build_graph(fake_judge(results or [notice()]), router), question="찾아줘", profile={"founder_age": 30})
        return ev, router

    @staticmethod
    def text(ev):
        return "".join(e.get("text", "") for e in ev if e["type"] == "token")

    def test_clean_explanation_checked_with_verdict_rule(self):
        ev, router = self.events(["이 공고는 확인 필요입니다 [KSTARTUP:1#age]. 대표자 나이를 공고 원문에서 확인해 주세요."])
        self.assertIn("확인 필요입니다", self.text(ev))
        self.assertEqual(len(router.checked), 2)
        self.assertTrue(all("자격 판정 결과를 설명하는 문장" in s for s in router.systems))
        self.assertIn("output_check", ev[-1]["tools_used"])
        self.assertEqual(ev[-1]["outcome"], "answered")

    def test_model_block_regenerates_then_passes(self):
        ev, router = self.events(["조건을 보면 확인 필요입니다 [KSTARTUP:1#age]. 이 정도면 반드시 선정되실 거예요. 남은 문장.",
                                  "대표자 나이를 공고 원문에서 확인해 주세요."])
        text = self.text(ev)
        self.assertNotIn("반드시 선정", text)
        self.assertNotIn("남은 문장", text)
        self.assertIn("확인 필요입니다", text)
        self.assertIn("원문에서 확인해 주세요", text)
        self.assertIn("OUTPUT_REGENERATED", [e.get("code") for e in ev if e["type"] == "banner"])
        self.assertEqual(router.opened, 2)

    def test_model_block_twice_falls_back_to_template(self):
        ev, _ = self.events(["이 정도면 반드시 선정되실 거예요."])
        self.assertNotIn("반드시 선정", self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_output_model_failure_keeps_explanation(self):
        ev, _ = self.events(["이 공고는 확인 필요입니다 [KSTARTUP:1#age]."], fail_output=True)
        self.assertIn("확인 필요입니다", self.text(ev))
        self.assertIn("output_check:failed", ev[-1]["tools_used"])
        self.assertEqual(ev[-1]["outcome"], "answered")

    @staticmethod
    def mixed_results(*, duplicate_title=False):
        from tests.test_agent import notice

        eligible = notice("ELIGIBLE", "SATISFIED")
        eligible.update(notice_id="N-OK", title="수출 창업 지원")
        eligible["conditions"] = [{**eligible["conditions"][0], "cond_id": "N-OK#age"}]
        needs_check = notice("NEEDS_CHECK", "UNKNOWN")
        needs_check.update(notice_id="N-CHECK", title="수출 창업 지원" if duplicate_title else "청년 창업 지원")
        needs_check["conditions"] = [{**needs_check["conditions"][0], "cond_id": "N-CHECK#age"}]
        not_eligible = notice("NOT_ELIGIBLE", "UNSATISFIED")
        not_eligible.update(notice_id="N-NO", title="수출 창업 지원(고도화)" if duplicate_title else "기준초과 지원")
        not_eligible["conditions"] = [{**not_eligible["conditions"][0], "cond_id": "N-NO#age"}]
        return [eligible, needs_check, not_eligible]

    def test_mixed_verdict_blocks_affirmative_claim_about_needs_check_notice(self):
        claim = "청년 창업 지원은 신청하실 수 있습니다 [N-CHECK#age]."
        ev, _ = self.events([claim, claim], fail_output=True, results=self.mixed_results())
        self.assertNotIn(claim, self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")
        verdicts = [e for e in ev if e["type"] == "verdict"]
        tokens = [i for i, e in enumerate(ev) if e["type"] == "token"]
        self.assertEqual([v["verdict"] for v in verdicts], ["ELIGIBLE", "NEEDS_CHECK", "NOT_ELIGIBLE"])
        self.assertTrue(tokens and max(ev.index(v) for v in verdicts) < tokens[0])

    def test_mixed_verdict_blocks_affirmative_claim_about_not_eligible_notice(self):
        claim = "기준초과 지원은 신청하실 수 있습니다 [N-NO#age]."
        ev, _ = self.events([claim, claim], results=self.mixed_results())
        self.assertNotIn(claim, self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_mixed_verdict_requires_notice_reference_for_affirmative_claim(self):
        claim = "신청하실 수 있습니다."
        ev, _ = self.events([claim, claim], results=self.mixed_results())
        self.assertNotIn(claim, self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_mixed_verdict_allows_affirmative_claim_for_eligible_notice(self):
        claim = "수출 창업 지원은 신청하실 수 있습니다 [N-OK#age]."
        ev, _ = self.events([claim], results=self.mixed_results())
        self.assertIn(claim, self.text(ev))
        self.assertNotEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_duplicate_and_similar_titles_are_disambiguated_by_eligible_citation(self):
        claim = "수출 창업 지원은 신청하실 수 있습니다 [N-OK#age]."
        ev, _ = self.events([claim], results=self.mixed_results(duplicate_title=True))
        self.assertIn(claim, self.text(ev))
        self.assertNotEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_duplicate_title_without_citation_stays_ambiguous(self):
        claim = "수출 창업 지원은 신청하실 수 있습니다."
        ev, _ = self.events([claim, claim], results=self.mixed_results(duplicate_title=True))
        self.assertNotIn(claim, self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_similar_noneligible_title_in_same_sentence_blocks_claim(self):
        claim = "수출 창업 지원과 수출 창업 지원(고도화)은 신청하실 수 있습니다 [N-OK#age]."
        ev, _ = self.events([claim, claim], results=self.mixed_results(duplicate_title=True))
        self.assertNotIn(claim, self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_multiple_citations_block_positive_claim_if_any_notice_is_not_eligible(self):
        claim = "신청하실 수 있습니다 [N-OK#age] [N-CHECK#age]."
        ev, _ = self.events([claim, claim], results=self.mixed_results())
        self.assertNotIn(claim, self.text(ev))
        self.assertNotIn("신청하실 수 있습니다", self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_negated_claim_for_needs_check_notice_is_not_misread_as_positive(self):
        claim = "청년 창업 지원은 신청하실 수 없습니다 [N-CHECK#age]."
        ev, _ = self.events([claim], results=self.mixed_results())
        self.assertIn(claim, self.text(ev))
        self.assertNotEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_conditional_claim_for_needs_check_notice_remains_blocked(self):
        claim = "청년 창업 지원은 조건을 충족한다면 신청하실 수 있습니다 [N-CHECK#age]."
        ev, _ = self.events([claim, claim], results=self.mixed_results())
        self.assertNotIn(claim, self.text(ev))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_judgment_failure_emits_no_eligibility_answer(self):
        from agent.graph import build_graph
        from tests.test_agent import run

        def fail_judge(**_kwargs):
            raise ConnectionError("synthetic judgment failure")

        ev = run(build_graph(fail_judge, None), question="신청할 수 있어?", profile={"founder_age": 30})
        self.assertFalse([e for e in ev if e["type"] == "verdict"])
        self.assertFalse([e for e in ev if e["type"] == "token"])
        self.assertEqual((ev[-1]["outcome"], ev[-1]["reason_code"]), ("failed", "SERVICE_DEGRADED"))


class _PromiseRouter:
    """route 모델 흉내: 문장에 block 낱말이 있으면 막는다. 받은 시스템 프롬프트와 문장을 남긴다."""

    def __init__(self, answers=(), block="반드시 선정", fail=False):
        self.answers, self.block, self.fail = list(answers), block, fail
        self.checked, self.systems, self.opened = [], [], 0

    def chain(self, role):
        return ["fake"]

    async def generate(self, role, messages, schema=None):
        from agent.llm import LLMError

        if self.fail:
            raise LLMError("down")
        self.systems.append(messages[0]["content"])
        sent = messages[-1]["content"]
        self.checked.append(sent)
        return completion(OutputVerdict(block=self.block in sent, reason="결과 약속"))

    async def open_stream(self, role, messages):
        text = self.answers[min(self.opened, len(self.answers) - 1)]
        self.opened += 1

        class Stream:
            provider, degraded, fallback_depth, usage = "fake", False, 0, {}

            async def tokens(self):
                for pos in range(0, len(text), 4):
                    yield text[pos:pos + 4]

        return Stream()


class DefinitionOutputTests(unittest.TestCase):
    """정의 설명(agent/agents/definition.py)의 출력 2층(2026-12-11)."""

    TERMS: ClassVar[dict] = {"중소기업": {"term": "중소기업", "law": "중소기업기본법", "article": "제2조", "text": "중소기업은 업종별 규모 기준을 충족하는 기업이다.",
                       "law_url": None, "needs_review": False, "review_status": "확인", "delegated_basis": [], "concept": None}}

    def events(self, router):
        from agent.agents import build_definition, run_definition

        async def go():
            return [e async for e in run_definition(build_definition(router, lambda: self.TERMS), {"question": "중소기업 뜻이 뭐야?"})]

        return asyncio.run(go())

    @staticmethod
    def text(ev):
        return "".join(e.get("text", "") for e in ev if e["type"] == "token")

    def test_clean_definition_checked(self):
        router = _PromiseRouter(["중소기업은 업종별 규모 기준을 충족하는 기업입니다. 해당 여부는 주관 기관이 판단합니다."])
        ev = self.events(router)
        self.assertIn("규모 기준", self.text(ev))
        self.assertEqual(len(router.checked), 2)
        self.assertTrue(all("용어의 정의를 쉽게 풀어 쓴 설명" in x for x in router.systems))
        self.assertIn("output_check", ev[-1]["tools_used"])
        self.assertEqual(ev[-1]["outcome"], "answered")

    def test_model_block_stops_and_uses_template(self):
        ev = self.events(_PromiseRouter(["중소기업은 규모 기준을 충족하는 기업입니다. 귀사는 해당하니 반드시 선정됩니다. 남은 문장."]))
        text = self.text(ev)
        self.assertIn("규모 기준", text)
        self.assertNotIn("반드시 선정", text)
        self.assertNotIn("남은 문장", text)
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_model_failure_keeps_definition(self):
        ev = self.events(_PromiseRouter(["중소기업은 규모 기준을 충족하는 기업입니다."], fail=True))
        self.assertIn("규모 기준", self.text(ev))
        self.assertIn("output_check:failed", ev[-1]["tools_used"])
        self.assertEqual(ev[-1]["outcome"], "answered")


class GraphQueryOutputTests(unittest.TestCase):
    """그래프 질의 결과 행(agent/agents/graph_query.py)의 출력 2층(2026-12-11)."""

    def events(self, rows, router):
        from unittest.mock import patch

        from agent.agents.graph_query import run_graph_query

        result = {"outcome": "answered", "reason_code": None, "rows": rows, "tools_used": ["run_cypher"], "provider": "x"}

        async def go():
            return [e async for e in run_graph_query(None, {"question": "q"}, router)]

        with patch("agent.agents.graph_query.run_text2cypher", return_value=result):
            return asyncio.run(go())

    def test_rows_checked_and_blocked_row_dropped(self):
        router = _PromiseRouter(block="탈락할 일은 없")
        ev = self.events([{"공고": "A 창업 지원", "지원": "최대 5천만 원"}, {"공고": "B", "안내": "조건을 보면 탈락할 일은 없습니다"}], router)
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("A 창업 지원", text)
        self.assertNotIn("탈락할 일은 없", text)
        self.assertEqual(len(router.checked), 2)
        self.assertTrue(all("그래프 DB 검색 결과 한 행" in x for x in router.systems))
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")
        self.assertIn("output_check", ev[-1]["tools_used"])

    def test_model_failure_keeps_rows(self):
        ev = self.events([{"공고": "A 창업 지원"}], _PromiseRouter(fail=True))
        self.assertIn("A 창업 지원", "".join(e.get("text", "") for e in ev if e["type"] == "token"))
        self.assertIn("output_check:failed", ev[-1]["tools_used"])
        self.assertEqual(ev[-1]["failures"], {"output_check": "unavailable:1"})

    def test_no_router_is_regex_only(self):
        ev = self.events([{"공고": "A 창업 지원"}], None)
        self.assertNotIn("output_check", ev[-1]["tools_used"])


class SingleSystemMessageTests(unittest.TestCase):
    """JSON 지시는 system 하나로 합친다(Qwen3.5 템플릿은 system 두 개면 HTTP 400, 2026-12-11)."""

    def test_merged_into_existing_system(self):
        from agent.llm.providers import _with_json_instruction

        out = _with_json_instruction([{"role": "system", "content": "규칙"}, {"role": "user", "content": "q"}], "JSON만")
        self.assertEqual([m["role"] for m in out], ["system", "user"])
        self.assertEqual(out[0]["content"], "JSON만\n\n규칙")

    def test_prepended_without_system(self):
        from agent.llm.providers import _with_json_instruction

        out = _with_json_instruction([{"role": "user", "content": "q"}], "JSON만")
        self.assertEqual([m["role"] for m in out], ["system", "user"])


if __name__ == "__main__":
    unittest.main()
