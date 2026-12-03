"""graph_query 워커(agent/agents/graph_query.py). text2cypher는 가짜 결과로 바꿔 Aura·모델을 부르지 않는다."""
import asyncio
import unittest
from unittest.mock import patch

from agent.agents.graph_query import SHOW, run_graph_query, rows_to_text

TOOLS = ["generate_cypher", "validate_cypher", "run_cypher"]


def fake(outcome: str, rows=None, reason=None) -> dict:
    return {"outcome": outcome, "reason_code": reason, "rows": rows or [], "tools_used": TOOLS, "provider": "x"}


def collect(result: dict, req=None) -> list[dict]:
    async def run():
        return [ev async for ev in run_graph_query(None, req or {"question": "q"})]
    with patch("agent.agents.graph_query.run_text2cypher", return_value=result):  # async def라 patch가 AsyncMock을 만든다
        return asyncio.run(run())


class GraphQueryTest(unittest.TestCase):
    def test_answered(self):
        evs = collect(fake("answered", [{"t": "A공고"}, {"t": "B공고"}]))
        self.assertEqual([e["type"] for e in evs], ["retrieval", "token", "done"])
        self.assertIn("A공고", evs[1]["text"])
        self.assertEqual((evs[-1]["outcome"], evs[-1]["reason_code"]), ("answered", None))
        self.assertTrue(all(e.get("agent") == "graph_query" for e in evs[:2]))

    def test_held_and_empty_say_nothing(self):
        for outcome, reason in (("held", "CYPHER_BLOCKED"), ("empty", None), ("degraded", "SERVICE_DEGRADED")):
            evs = collect(fake(outcome, reason=reason))
            self.assertEqual([e["type"] for e in evs], ["retrieval", "done"], outcome)
            self.assertEqual((evs[-1]["outcome"], evs[-1]["reason_code"]), (outcome, reason))

    def test_output_guard_blocks(self):
        evs = collect(fake("answered", [{"t": "이 공고는 무조건 선정됩니다"}]))
        self.assertEqual([e["type"] for e in evs], ["retrieval", "banner", "token", "done"])
        self.assertNotIn("무조건", evs[2]["text"])
        self.assertEqual(evs[2]["source"], "template")
        self.assertEqual(evs[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_rows_to_text(self):
        text = rows_to_text([{"path": ["대전광역시", "충청권"], "x": None}] * (SHOW + 2))
        self.assertIn("대전광역시 > 충청권", text)
        self.assertIn(f"{SHOW + 2}건", text)
        self.assertIn("외 2건", text)

    def test_passes_notice_id(self):
        with patch("agent.agents.graph_query.run_text2cypher", return_value=fake("empty")) as m:
            asyncio.run(_drain(run_graph_query("app", {"question": "q", "notice_id": "N1"})))
        m.assert_awaited_once_with("app", "q", "N1", include_closed=False)


async def _drain(gen):
    return [ev async for ev in gen]


if __name__ == "__main__":
    unittest.main()
