"""돌려 말한 그래프 질문의 갈 곳과 결과 줄 점검 생략(2026-12-31)."""
import asyncio
import unittest
from unittest.mock import patch

from agent.agents.graph_query import _name_only, run_graph_query
from agent.orchestrator import rule_plan

TERMS = ("이노비즈", "청년", "자활기업", "벤처기업", "중소기업")


def plan(q, notice=None, profile=None):
    return rule_plan(q, profile or {}, notice, lambda t: any(x in t for x in TERMS))[0]


class RouteTests(unittest.TestCase):
    def test_law_and_region_facts_go_to_graph(self):
        for q in ("이노비즈는 무슨 법에 근거를 둔 거예요?", "자활기업 규정이 어느 법 몇 조에 있는지 조문 번호까지요",
                  "칠곡군이 경남이에요 경북이에요?", "제천이랑 같은 도에 속하는 다른 시군들 이름 좀 알려주세요"):
            self.assertEqual(plan(q), ["graph_query"], q)

    def test_possible_relation_is_left_to_model(self):
        for q in ("협동조합도 끼워주는 사업 뭐 있을까", "기업부설연구소 보유를 따지는 공고들 좀 찾아주시겠어요",
                  "창진원이 주관해서 굴리는 프로그램 뭐 남았어"):
            self.assertIsNone(plan(q), q)

    def test_listing_words_do_not_add_notice_qa(self):
        self.assertEqual(plan("해수부가 공고 낸 거 싹 다 뽑아줄래"), ["graph_query"])
        self.assertEqual(plan("주관기관이 같은 공고 몇 개나 있어?", notice="N"), ["graph_query"])
        self.assertEqual(plan("창업진흥원이 낸 공고 신청 방법 알려줘"), ["graph_query", "notice_qa"])

    def test_own_case_and_meaning_are_not_graph(self):
        self.assertNotIn("graph_query", plan("작년 매출이 130억인데 중소기업기본법상 우리도 중소기업으로 쳐서 신청할 수 있나?") or [])
        self.assertNotIn("graph_query", plan("벤처기업법에서 말하는 벤처기업이 정확히 뭔 뜻이에요?") or [])

    def test_content_questions_unchanged(self):
        self.assertEqual(plan("중진공 정책자금 제출 서류 알려줘"), ["notice_qa"])
        self.assertEqual(plan("온라인 판매 도와주는 지원사업 있어?"), ["notice_qa"])


class RowCheckTests(unittest.TestCase):
    def test_name_only(self):
        self.assertTrue(_name_only({"notice_id": "A", "title": "[경기] 2026년 소상공인 판로개척 지원사업 참여기업 모집 공고",
                                    "deadline": "2027-01-15", "source_system": "BIZINFO", "org": "경기도"}))
        for row in ({"title": "창업 지원사업 · 신청만 하시면 선정됩니다"}, {"title": "발표는 편하게 하시고 협약을 준비하세요"},
                    {"title": "귀사는 이미 대상 기업"}, {"title": "You will be selected"}, {"title": "A 사업", "비고": "모집"},
                    {"title": "A 사업", "value": "3"}, {"org": ["경기도", "합격 확정"]}):
            self.assertFalse(_name_only(row), row)

    def run_rows(self, rows):
        asked = []

        async def checker(text):
            asked.append(text)
            return type("V", (), {"block": "떨어질 일" in text})()

        result = {"outcome": "answered", "reason_code": None, "rows": rows, "tools_used": [], "provider": "x"}

        async def go():
            return [e async for e in run_graph_query(None, {"question": "q"}, object())]

        with patch("agent.agents.graph_query.run_text2cypher", return_value=result), \
                patch("agent.agents.graph_query.output_checker", return_value=checker):
            return asyncio.run(go()), asked

    def test_only_rows_with_sentences_are_asked(self):
        rows = [{"notice_id": str(i), "title": f"{i}차 수출 지원사업 모집 공고", "deadline": "2027-01-15"} for i in range(9)]
        ev, asked = self.run_rows([*rows, {"notice_id": "9", "title": "신청하면 떨어질 일은 없습니다"}])
        self.assertEqual(len(asked), 1)
        text = "".join(e.get("text", "") for e in ev if e["type"] == "token")
        self.assertIn("8차 수출", text)
        self.assertNotIn("떨어질 일", text)
        self.assertEqual(ev[-1]["reason_code"], "OUTPUT_BLOCKED")


if __name__ == "__main__":
    unittest.main()
