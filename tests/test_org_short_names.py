"""기관 줄임말·표기 맞추기와 그래프 질의 후처리(2026-12-28)."""
import unittest

from agent.orchestrator import rule_plan
from agent.rag.org_names import OrgNames, expand, find_orgs, org_spans
from agent.rag.text2cypher import (CYPHER_SYSTEM, _messages, authorize_public_cypher, count_distinct_notices, drop_invalid_order,
                                   fix_category_path, fix_org_names, fix_region_names)

NAMES = ["대한무역투자진흥공사", "한국무역협회", "(재)광주테크노파크", "경기테크노파크", "경상남도", "(재)대전창조경제혁신센터",
         "(재)하나재단", "(사)하나재단", "한국발명진흥회", "경상북도경제진흥원"]


class Graph:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def read_cypher(self, query, params=None, max_rows=50):
        self.calls.append(max_rows)
        if self.fail:
            raise RuntimeError("down")
        return [{"name": n} for n in NAMES]


class OrgNamesTest(unittest.TestCase):
    def test_find_orgs(self):
        self.assertEqual(find_orgs("코트라가 맡은 사업"), {"코트라": "대한무역투자진흥공사"})
        self.assertEqual(find_orgs("경기TP에서 하는 거"), {"경기TP": "경기테크노파크"})
        self.assertEqual(find_orgs("강원도가 낸 공고"), {"강원도": "강원특별자치도"})
        # 지역 조건, 다른 낱말의 일부, 뜻이 여럿인 말은 바꾸지 않는다
        for q in ("강원도 업체 대상 공고", "산업부문 기보유 특허", "신보 대출 알려줘", "대한무역투자진흥공사 공고"):
            self.assertEqual(find_orgs(q), {}, q)

    def test_resolve(self):
        g = Graph()
        r = OrgNames(g).resolve
        self.assertEqual(r("코트라"), "대한무역투자진흥공사")
        self.assertEqual(r("광주TP"), "(재)광주테크노파크")
        self.assertEqual(r("대전창경센터"), "(재)대전창조경제혁신센터")
        self.assertEqual(r("경남도청"), "경상남도")
        self.assertEqual(r("발명진흥회"), "한국발명진흥회")
        self.assertEqual(r("경북경제진흥원"), "경상북도경제진흥원")
        self.assertEqual(r("하나재단"), "하나재단")  # 후보가 둘이면 고르지 않는다
        self.assertEqual(r("없는기관"), "없는기관")  # 비슷한 이름을 추측하지 않는다
        self.assertEqual(len(g.calls), 1)  # 목록은 한 번만 읽는다
        self.assertGreater(g.calls[0], 1500)  # 기본값 50줄로는 목록이 잘린다

    def test_graph_failure_keeps_short_name_table(self):
        with self.assertLogs("jiwongak.org_names", "WARNING"):
            self.assertEqual(OrgNames(Graph(fail=True)).resolve("코트라"), "대한무역투자진흥공사")

    def test_message_carries_formal_name(self):
        self.assertIn("대한무역투자진흥공사", _messages({"question": "코트라가 맡은 사업"})[1]["content"])


class NormalizeTest(unittest.TestCase):
    def test_region_full_name(self):
        self.assertEqual(fix_region_names("(r:Region {name: '대구광역시 동구'})"), "(r:Region {full_name: '대구광역시 동구'})")
        self.assertEqual(fix_region_names("(r:Region {name: '동구'})"), "(r:Region {name: '동구'})")

    def test_merged_region_name(self):
        cond = "(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->"
        self.assertIn("'전남광주통합특별시 북구'", fix_region_names(cond + "(r:Region {name: '광주광역시 북구'})"))
        self.assertIn("'광주광역시'", fix_region_names(cond + "(r:Region {name: '광주광역시'})"))
        self.assertIn("'광주광역시 북구'", fix_region_names("(r:Region {name: '광주광역시 북구'})-[:WITHIN]->(p:Region)"))

    def test_org_literal(self):
        self.assertEqual(fix_org_names("(o:Organization {name: '코트라'})", expand), "(o:Organization {name: '대한무역투자진흥공사'})")
        q = "(k:Concept {name: '코트라'})"
        self.assertEqual(fix_org_names(q, expand), q)

    def test_order_by_not_returned_is_dropped(self):
        self.assertNotIn("ORDER BY", drop_invalid_order("MATCH (n:Notice) RETURN DISTINCT n.title AS t ORDER BY n.deadline LIMIT 5"))
        q = "MATCH (n:Notice) RETURN DISTINCT n.title AS t, n.deadline AS d ORDER BY d DESC LIMIT 5"
        self.assertEqual(drop_invalid_order(q), q)

    def test_count_distinct(self):
        self.assertIn("count(DISTINCT n)", count_distinct_notices("MATCH (n:Notice) RETURN COUNT(n) AS c"))
        q = "MATCH (o:Organization) RETURN count(o) AS c"
        self.assertEqual(count_distinct_notices(q), q)

    def test_prompt_leaves_room_for_answer(self):
        # 운영 9B 서버는 입력과 출력을 합쳐 4,096토큰까지다. 2026-12-28에 10,134자(4,050토큰)로 늘렸더니 답이 모두 잘렸다.
        self.assertLessEqual(len(CYPHER_SYSTEM), 9200)
        self.assertLess(len(_messages({"question": "가" * 1000})[1]["content"]), 420)


class SafetyTest(unittest.TestCase):
    HEAD = "MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(k:Concept) WHERE "

    def test_literal_list_and_node_count_allowed(self):
        for q in (self.HEAD + "k.name IN ['가', '나'] RETURN n.title AS t LIMIT 5", self.HEAD + "k.name = '가' RETURN count(DISTINCT n) AS c"):
            self.assertTrue(authorize_public_cypher(q)[0], q)

    def test_boolean_property_is_not_a_label(self):
        # '{is_open: true}'의 true를 라벨로 읽어 맞는 조회를 막던 것(2026-12-29)
        for v in ("true", "false", "TRUE"):
            q = "MATCH (n:Notice {is_open: %s})-[:EXECUTED_BY]->(o:Organization {name: '한국환경공단'}) RETURN DISTINCT n.title AS title LIMIT 50" % v
            self.assertTrue(authorize_public_cypher(q)[0], q)
        for q in ("MATCH (n:Notice {secret: true}) RETURN n.title AS t LIMIT 5",
                  "MATCH (n:Notice {is_open: true}) WHERE n:Secret RETURN n.title AS t LIMIT 5",
                  "MATCH (n:User {is_open: true}) RETURN n.title AS t LIMIT 5"):
            self.assertFalse(authorize_public_cypher(q)[0], q)

    def test_category_written_as_condition(self):
        path = "-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->"
        self.assertEqual(fix_category_path("MATCH (n)" + path + "(s:SupportCategory {name: '인력'})"),
                         "MATCH (n)-[:IN_SUPPORT_CATEGORY]->(s:SupportCategory {name: '인력'})")
        q = "MATCH (n)" + path + "(r:Region {name: '보은군'})"
        self.assertEqual(fix_category_path(q), q)

    def test_dynamic_access_still_denied(self):
        for w in ("n['secret'] = 'x'", "k.name IN ['a', n['secret']]", "k.name IN [k.source_id]", "k.name IN [x IN [1] | x]"):
            self.assertFalse(authorize_public_cypher(self.HEAD + w + " RETURN n.title AS t LIMIT 5")[0], w)
        for r in ("n", "collect(n)", "count(n.secret)", "count(zz)"):
            self.assertFalse(authorize_public_cypher(self.HEAD + "k.name = 'a' RETURN " + r + " AS c")[0], r)


class RouteTest(unittest.TestCase):
    def plan(self, q, profile=None, notice=None):
        return rule_plan(q, profile or {}, notice, lambda _q: False)[0]

    def test_relations_go_to_graph(self):
        for q in ("한국관광공사가 운영하는 사업 뭐 있어?", "전북TP에서 맡은 공고 보여줘", "충청북도가 공고한 것 중에 청주 업체 대상",
                  "단양은 어느 도 소속이야?", "목포가 지역 조건으로 찍혀 있는 공고 줘", "호남권은 어떤 시도가 들어가?", "K-Startup에 올라온 예비창업자 공고가 몇 건이야?"):
            self.assertEqual(self.plan(q), ["graph_query"], q)

    def test_content_and_personal_questions_do_not(self):
        for q in ("창업진흥원 예비창업패키지 신청 방법 알려줘", "소진공 정책자금 금리가 얼마야?", "저희 회사는 청주에 있는데 중진공 자금 받을 수 있나요?",
                  "선정되면 멘토링은 몇 개까지 신청돼?", "신청 방법이 뭐야?"):
            self.assertNotIn("graph_query", self.plan(q) or [], q)

    def test_org_spans_ignores_other_words(self):
        self.assertEqual(org_spans("산업부문 연구"), [])


if __name__ == "__main__":
    unittest.main()
