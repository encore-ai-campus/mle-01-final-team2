"""청크·출력 모델 점검(2026-12-11): 지시 문장 제거, 결과 약속 문장 제거, 장애 때 정규식 결과로 내려가기. 모델·네트워크 없이 돈다.

실행: python -m unittest tests.test_guard_model_layers -v
"""
import asyncio
import json
import re
import unittest
from unittest.mock import AsyncMock

from agent.guard_check import ChunkVerdict, OutputVerdict, has_route_model, strip_flagged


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
                sources = json.loads(re.search(r"<sources>(.*)</sources>", messages[-1]["content"], re.S)[1])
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


if __name__ == "__main__":
    unittest.main()
