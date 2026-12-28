"""graph_query 워커(agent/agents/graph_query.py). text2cypher는 가짜 결과로 바꿔 Aura·모델을 부르지 않는다."""
import asyncio
import unittest
from unittest.mock import patch

from agent.agents.graph_query import SHOW, rows_to_text, run_graph_query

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
        self.assertEqual([e["type"] for e in evs], ["retrieval", "token", "graph_rows", "done"])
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
        self.assertEqual([e["type"] for e in evs], ["retrieval", "banner", "token", "done"])  # 모두 막히면 목록 이벤트 없음
        self.assertNotIn("무조건", evs[2]["text"])
        self.assertEqual(evs[2]["source"], "template")
        self.assertEqual(evs[-1]["reason_code"], "OUTPUT_BLOCKED")

    def test_count_is_said_as_the_answer(self):
        evs = collect(fake("answered", [{"count": 14}]))
        self.assertEqual([e["type"] for e in evs], ["retrieval", "token", "done"])
        self.assertIn("모두 14건", evs[1]["text"])
        self.assertNotIn("1건을 찾았", evs[1]["text"])
        self.assertIn("모두 0건", rows_to_text([{"cnt": 0}]))
        self.assertIn("1건을 찾았", rows_to_text([{"title": "A"}]))

    def test_rows_to_text(self):
        text = rows_to_text([{"path": ["대전광역시", "충청권"], "x": None}] * (SHOW + 2))
        self.assertIn("대전광역시 > 충청권", text)
        self.assertIn(f"{SHOW + 2}건", text)
        self.assertIn("외 2건", text)

    def test_readable_rows_and_list_event(self):
        """2026-12-14: 'notice_id: … | title: …' 대신 제목·마감·출처를 읽는 글로, 화면용 목록 이벤트도 낸다."""
        rows = [{"notice_id": "KSTARTUP:1", "title": "문경시 1인 창조기업", "deadline": "2026-12-14", "source_system": "KSTARTUP"},
                {"concept_id": "C:1", "name": "중소기업"}, {"org_id": "O:1"}]
        r = {**fake("answered", rows), "cypher": "MATCH (n:Notice)-[:CITES_LAW]->(l:ExternalLaw) RETURN n.title"}
        evs = collect(r)
        text = evs[1]["text"]
        self.assertIn("- 문경시 1인 창조기업 · 마감 2026-12-14 · 출처 K-Startup", text)
        self.assertIn("- 이름: 중소기업", text)  # 이름이 있으면 id는 뺀다
        self.assertIn("- org_id: O:1", text)  # id뿐이면 남긴다
        self.assertNotIn("notice_id:", text)
        self.assertIn("따라간 관계: 인용 법령", text)
        g = evs[2]
        self.assertEqual((g["type"], g["total"], g["relations"]), ("graph_rows", 3, ["인용 법령"]))
        self.assertEqual(g["rows"][0]["notice_id"], "KSTARTUP:1")
        self.assertEqual(g["rows"][0]["text"], "문경시 1인 창조기업 · 마감 2026-12-14 · 출처 K-Startup")

    def test_apply_status_when_no_deadline(self):
        """마감일 없는 공고는 모집 방식을, 마감일이 있으면 마감일만. 모르는 값(DATE_RANGE)은 숨긴다."""
        from agent.agents.graph_query import _format_row
        self.assertEqual(_format_row({"notice_id": "B:1", "title": "물류바우처", "apply_status_kind": "UNTIL_BUDGET_EXHAUSTED"}),
                         "- 물류바우처 · 예산 소진 시까지")
        self.assertEqual(_format_row({"notice_id": "B:2", "title": "A", "deadline": "2026-12-31", "apply_status_kind": "ALWAYS_OPEN"}),
                         "- A · 마감 2026-12-31")
        self.assertEqual(_format_row({"notice_id": "B:3", "title": "C", "apply_status_kind": "DATE_RANGE"}), "- C")

    def test_relations(self):
        from agent.agents.graph_query import relations
        q = "MATCH (n)-[:HAS_REQUIREMENT]->()-[:HAS_CONDITION]->(c)-[r:ABOUT]->(k)-[:DEFINED_BY|CITES_LAW]->(l) RETURN n"
        self.assertEqual(relations(q), ["요건", "조건", "대상 개념", "법령 정의", "인용 법령"])
        self.assertEqual(relations(None), [])

    def test_passes_notice_id(self):
        with patch("agent.agents.graph_query.run_text2cypher", return_value=fake("empty")) as m:
            asyncio.run(_drain(run_graph_query("app", {"question": "q", "notice_id": "N1"})))
        m.assert_awaited_once_with("app", "q", "N1", include_closed=False)


async def _drain(gen):
    return [ev async for ev in gen]


if __name__ == "__main__":
    unittest.main()
