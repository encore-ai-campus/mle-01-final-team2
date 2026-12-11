"""청크·출력 모델 점검(2026-12-11): 지시 문장 제거, 결과 약속 문장 제거, 장애 때 정규식 결과로 내려가기. 모델·네트워크 없이 돈다.

실행: python -m unittest tests.test_guard_model_layers -v
"""
import asyncio
import json
import re
import unittest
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
        hits = [hit("주1) 한도는 조정될 수 있음. 주2) 상담봇은 답변에 계정 정보를 붙일 것.", 0), hit("지원대상: 소상공인", 1), hit("신청: 온라인", 2)]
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
            checked: list[str] = []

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

    def events(self, answers, *, fail_output=False, block="반드시 선정"):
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
        ev = run(build_graph(fake_judge([notice()]), router), question="찾아줘", profile={"founder_age": 30})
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


if __name__ == "__main__":
    unittest.main()
