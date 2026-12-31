"""text2cypher: 코드 검사(validate_cypher)와 생성 → 검사 → 실행 흐름. Neo4j·모델 없이 가짜로 돈다."""
import asyncio
import re
import unittest

from agent.llm.providers import Completion
from agent.rag.text2cypher import (MAX_ROWS, build_text2cypher, extract_cypher, run_text2cypher, validate_cypher)

GOOD = """MATCH (n:Notice {notice_id: $notice_id})-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->(k:Concept)
      -[:IS_A*0..2]->(k2:Concept)-[:DEFINED_BY]->(d:Definition)
OPTIONAL MATCH (d)-[:CITES_LAW]->(a:LawArticle)-[:PART_OF]->(l:ExternalLaw)
RETURN DISTINCT k.name AS concept, d.term AS term, l.name AS law LIMIT 20"""


class ValidateTest(unittest.TestCase):
    def rejected(self, q, params=frozenset()):
        ok, why, _ = validate_cypher(q, params)
        self.assertFalse(ok, q)
        return why

    def test_write_clauses_rejected(self):
        cases = {
            "MATCH (n) DETACH DELETE n": "FORBIDDEN:DETACH",
            "match (n:Notice) set n.title = 'x' return n": "FORBIDDEN:SET",
            "MATCH (n) CREATE (m:Notice) RETURN m": "FORBIDDEN:CREATE",
            "MATCH (n) MERGE (n)-[:X]->(m) RETURN n": "FORBIDDEN:MERGE",
            "MATCH (n) REMOVE n.title RETURN n": "FORBIDDEN:REMOVE",
            "MATCH (n) FOREACH (x IN [1] | SET n.a = x) RETURN n": "FORBIDDEN:FOREACH",
            "MATCH (n) CALL { MATCH (m) DELETE m } RETURN n": "FORBIDDEN:CALL",
            "LOAD CSV FROM 'http://x' AS r RETURN r": "FORBIDDEN:LOAD",
            "MATCH (n) RETURN n UNION MATCH (m) RETURN m": "FORBIDDEN:UNION",
            "DROP INDEX x": "FORBIDDEN:DROP",
        }
        for q, why in cases.items():
            self.assertEqual(self.rejected(q), why, q)

    def test_tricks_rejected(self):
        self.assertEqual(self.rejected("MATCH (n) RETURN n; MATCH (m) DELETE m"), "MULTI_STATEMENT")
        self.assertEqual(self.rejected("MATCH (n) RETURN n.title; MATCH (m) RETURN m"), "MULTI_STATEMENT")
        self.assertEqual(self.rejected("MATCH (n) // 주석\nRETURN n"), "COMMENT")
        self.assertEqual(self.rejected("MATCH (n) /* x */ RETURN n"), "COMMENT")
        self.assertEqual(self.rejected("MATCH (n) RETURN apoc.cypher.runFirstColumnSingle('MATCH (m) RETURN m', {})"),
                         "FORBIDDEN_NS:apoc")
        self.assertEqual(self.rejected("MATCH (n:`Notice`) RETURN n"), "BACKTICK")
        self.assertEqual(self.rejected("MATCH (n {title: 'abc}) RETURN n"), "UNCLOSED_QUOTE")

    def test_shape_rejected(self):
        self.assertEqual(self.rejected(""), "EMPTY_OR_NONE")
        self.assertEqual(self.rejected("NONE"), "EMPTY_OR_NONE")
        self.assertEqual(self.rejected("RETURN 1"), "NOT_MATCH")
        self.assertEqual(self.rejected("WITH 1 AS x MATCH (n) RETURN n"), "NOT_MATCH")
        self.assertEqual(self.rejected("MATCH (n:Notice)"), "NO_RETURN")
        self.assertEqual(self.rejected("MATCH (n) RETURN n LIMIT 1000"), "LIMIT_TOO_LARGE")
        self.assertEqual(self.rejected("MATCH (n) RETURN n LIMIT $k"), "UNKNOWN_PARAM:k")
        self.assertEqual(self.rejected("MATCH (n) RETURN n LIMIT $notice_id", {"notice_id"}), "LIMIT_TOO_LARGE")
        self.assertEqual(self.rejected("MATCH (n) WHERE n.notice_id = $other RETURN n"), "UNKNOWN_PARAM:other")
        self.assertEqual(self.rejected("MATCH (n {notice_id: $notice_id}) RETURN n"), "UNKNOWN_PARAM:notice_id")

    def test_long_paths_rejected(self):
        for q in ["MATCH p=(a)-[*]->(b) RETURN p", "MATCH p=(a)-[:WITHIN*1..10]->(b) RETURN p",
                  "MATCH p=(a)-[:WITHIN*1..]->(b) RETURN p", "MATCH p=(a)-[:WITHIN*5]->(b) RETURN p",
                  "MATCH p=shortestPath((a)-[*]-(b)) RETURN p"]:
            self.assertEqual(self.rejected(q), "PATH_TOO_LONG", q)
        for q in ["MATCH p=((a)-[:WITHIN]->(b)){1,9} RETURN p", "MATCH p=(a)-[:WITHIN]->+(b) RETURN p"]:
            self.assertEqual(self.rejected(q), "QUANTIFIED_PATH", q)

    def test_exhaustion_rejected(self):
        # 끊긴 패턴(카테시안 곱): 쉼표 나열, 따로 쓴 MATCH, 변수 없는 패턴
        for q in ["MATCH (a:Notice), (b:Notice), (c:Notice) RETURN count(*) AS c",
                  "MATCH (n:Notice) OPTIONAL MATCH (o:Organization) RETURN count(n) AS a, count(o) AS b",
                  "MATCH (n:Notice) MATCH (o:Organization) RETURN n.title, o.name LIMIT 5",
                  "MATCH (n:Notice), (:Organization) RETURN n.title LIMIT 5"]:
            self.assertEqual(self.rejected(q), "DISCONNECTED_PATTERN", q)
        # 관계 개수: 고정 길이 10단계 체인
        chain = "MATCH (a:Concept)" + "".join(f"-[:WITHIN]->(x{i})" for i in range(10)) + " RETURN a.name LIMIT 5"
        self.assertEqual(self.rejected(chain), "TOO_MANY_RELS")
        # 큰 range()·상수가 아닌 range()
        for q in ["MATCH (n:Notice) UNWIND range(1, 100000000) AS i RETURN i LIMIT 5",
                  "MATCH (n:Notice) UNWIND range(0, n.x) AS i RETURN i LIMIT 5",
                  "MATCH (n:Notice) UNWIND range(1, 10, 0) AS i RETURN i LIMIT 5"]:
            self.assertEqual(self.rejected(q), "RANGE_TOO_LARGE", q)

    def test_prompt_examples_pass(self):
        import re
        from agent.rag.text2cypher import CYPHER_SYSTEM
        examples = re.findall(r"```cypher\n(.*?)```", CYPHER_SYSTEM, re.S)
        self.assertGreaterEqual(len(examples), 4)
        for q in examples:
            ok, why, _ = validate_cypher(q, {"notice_id", "today"})
            self.assertTrue(ok, f"{why}: {q}")
        # 모집 중 공고를 찾는 예시는 마감일도 거른다(is_open은 적재 때 값, 2026-12-03)
        self.assertTrue(all("$today" in q for q in examples if "is_open = true" in q))
        # 변수를 공유하면 쉼표·여러 MATCH·OPTIONAL MATCH, 별칭 이어 쓰기, 작은 range()는 통과
        for q in ["MATCH (n:Notice)-[:ANNOUNCED_BY]->(o:Organization), (n)-[:IN_SUPPORT_CATEGORY]->(s:SupportCategory) RETURN n.title LIMIT 5",
                  "MATCH (n:Notice) WITH n LIMIT 5 MATCH (n)-[:ANNOUNCED_BY]->(o) RETURN o.name",
                  "MATCH (n:Notice) WITH n.notice_id AS nid MATCH (m:Notice {notice_id: nid}) RETURN m.title LIMIT 5",
                  "MATCH (n:Notice) UNWIND range(1, 10) AS i RETURN i LIMIT 5",
                  "MATCH (k:Concept)-[:IS_A*0..2]->(k2:Concept)-[:DEFINED_BY]->(d:Definition)-[:CITES_LAW]->(a:LawArticle)-[:PART_OF]->(l:ExternalLaw) RETURN l.name LIMIT 5"]:
            ok, why, _ = validate_cypher(q)
            self.assertTrue(ok, f"{why}: {q}")

    def test_good_queries_pass(self):
        ok, why, q = validate_cypher(GOOD, {"notice_id"})
        self.assertTrue(ok, why)
        self.assertEqual(q, GOOD)
        # 금지어가 속성 이름·문자열 값 안에 있으면 통과(단어 단위·값 제외)
        for q in ["MATCH (n:Notice) WHERE n.created_at IS NOT NULL RETURN n.is_open AS o, n.offset AS f LIMIT 5",
                  "MATCH (k:Concept) WHERE k.name = 'CREATE DELETE; // 이름' RETURN k.name LIMIT 5",
                  "MATCH (n:Notice) RETURN count(*) AS c",
                  "MATCH p=(a:Concept)-[:WITHIN|MEMBER_OF*0..3]->(b:Concept) RETURN [x IN nodes(p) | {id: x.concept_id}] AS ids LIMIT 10",
                  "OPTIONAL MATCH (n:Notice) RETURN n {.notice_id, .title} AS n LIMIT 3"]:
            ok, why, _ = validate_cypher(q)
            self.assertTrue(ok, f"{why}: {q}")

    def test_optional_where_noop_rejected(self):
        """2026-12-14 운영: OPTIONAL MATCH 뒤 WHERE로 법령을 걸러 무관한 공고가 다 나왔다. 그런 꼴은 거부한다."""
        head = ("MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)"
                "-[:ABOUT]->(k:Concept)-[:DEFINED_BY]->(d:Definition)\n")
        two = (head + "OPTIONAL MATCH (d)-[:CITES_LAW]->(:LawArticle)-[:PART_OF]->(la:ExternalLaw)\n"
               "OPTIONAL MATCH (d)-[:CITES_LAW]->(:LawAppendix)-[:PART_OF]->(lx:ExternalLaw)\n"
               "WHERE la.name = '중소기업기본법' OR lx.name = '중소기업기본법'\nRETURN n.title AS t")
        one = (head + "OPTIONAL MATCH (d)-[:CITES_LAW]->(x)-[:PART_OF]->(l:ExternalLaw) WHERE l.name = 'A'\n"
               "RETURN n.title AS t")
        for q in (two, one):
            self.assertEqual(validate_cypher(q)[1], "OPTIONAL_WHERE_NOOP")
        # 묶은 변수를 돌려주거나, WITH 뒤 WHERE로 거르면 통과
        ok1 = "MATCH (n:Notice) OPTIONAL MATCH (n)-[:EXECUTED_BY]->(e:Organization) WHERE e.name CONTAINS 'A' RETURN n.title AS t, e.name AS o"
        ok2 = (head + "OPTIONAL MATCH (d)-[:CITES_LAW]->(a:LawArticle)-[:PART_OF]->(la:ExternalLaw)\n"
               "OPTIONAL MATCH (d)-[:CITES_LAW]->(x:LawAppendix)-[:PART_OF]->(lx:ExternalLaw)\n"
               "WITH n, la, lx WHERE la.name = 'A' OR lx.name = 'A'\nRETURN DISTINCT n.title AS t")
        for q in (ok1, ok2):
            self.assertTrue(validate_cypher(q)[0], q)

    def test_limit_added(self):
        ok, _, q = validate_cypher("MATCH (n:Notice) RETURN n.title AS t;")
        self.assertTrue(ok)
        self.assertTrue(q.endswith(f"LIMIT {MAX_ROWS}"))
        self.assertNotIn(";", q)

    def test_extract(self):
        self.assertEqual(extract_cypher("설명\n```cypher\nMATCH (n) RETURN n\n```\n끝"), "MATCH (n) RETURN n")
        self.assertEqual(extract_cypher("NONE"), "NONE")


class FakeRouter:
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), []

    async def generate(self, role, messages, schema=None):
        self.calls.append((role, messages))
        return Completion(text=self.outputs.pop(0), provider="fake")


class FakeGraph:
    def __init__(self, rows=None, fail=False):
        self.rows, self.fail, self.ran = rows or [], fail, []

    def read_cypher(self, query, params=None):
        self.ran.append((query, params))
        if self.fail:
            raise RuntimeError("down")
        return self.rows


def run(router, graph, question="같은 기관 공고?", notice_id="KSTARTUP:1"):
    return asyncio.run(run_text2cypher(build_text2cypher(router, graph), question, notice_id))


class FlowTest(unittest.TestCase):
    def test_answered(self):
        g = FakeGraph(rows=[{"title": "A"}])
        r = run(FakeRouter([f"```cypher\n{GOOD}\n```"]), g)
        self.assertEqual(r["outcome"], "answered")
        self.assertEqual(r["rows"], [{"title": "A"}])
        from agent.rag.text2cypher import today_kst
        self.assertEqual(g.ran, [(GOOD, {"notice_id": "KSTARTUP:1", "today": today_kst()})])  # 오늘 날짜도 넘긴다

    def test_write_never_runs_and_retries_once(self):
        router = FakeRouter(["MATCH (n) DETACH DELETE n", "MATCH (n) SET n.x = 1 RETURN n"])
        g = FakeGraph(rows=[{"x": 1}])
        r = run(router, g)
        self.assertEqual(r["outcome"], "held")
        self.assertEqual(r["reason_code"], "CYPHER_BLOCKED")
        self.assertEqual(r["attempts"], 2)
        self.assertEqual(g.ran, [])  # 한 번도 실행하지 않았다
        self.assertIn("FORBIDDEN:DETACH", router.calls[1][1][-1]["content"])  # 재작성 때 거부 사유를 알려 준다

    def test_retry_then_ok(self):
        g = FakeGraph(rows=[])
        r = run(FakeRouter(["MATCH (n) RETURN n LIMIT 999", "MATCH (n:Notice) RETURN n.title AS t LIMIT 5"]), g)
        self.assertEqual(r["outcome"], "empty")
        self.assertEqual(len(g.ran), 1)

    def test_query_without_the_asked_org_is_not_run(self):
        """기관을 물었는데 조회문에 기관이 없으면 상관없는 공고 50건이 나왔다(2026-12-31)."""
        ask = "산업통상부 국가기술표준원에서 지금 접수 중인 지원사업이 뭐가 있더라?"
        loose = "MATCH (n:Notice {source_system: 'KSTARTUP'}) RETURN n.notice_id AS notice_id LIMIT 50"
        named = "MATCH (n:Notice)-[:EXECUTED_BY]->(o:Organization {name: '국가기술표준원'}) RETURN n.notice_id AS notice_id LIMIT 50"
        router, g = FakeRouter([loose, loose]), FakeGraph(rows=[{"notice_id": "A"}])
        r = run(router, g, ask, None)
        self.assertEqual((r["outcome"], r["reject"], g.ran), ("held", "ORG_CONDITION_MISSING", []))
        self.assertIn("기관 이름이 없어", router.calls[1][1][-1]["content"])
        self.assertEqual(run(FakeRouter([loose, named]), FakeGraph(rows=[{"notice_id": "A"}]), ask, None)["outcome"], "answered")

    def test_org_condition_is_only_required_when_an_org_is_asked(self):
        from agent.rag.text2cypher import misses_org
        loose = "MATCH (n:Notice) RETURN n.title AS t LIMIT 5"
        for q in ("창업진흥원이 맡은 공고 보여 줘", "창업진흥원에서 신청받는 사업"):
            self.assertTrue(misses_org(loose, q), q)
            self.assertTrue(misses_org("MATCH (n:Notice)-[:EXECUTED_BY]->(o:Organization) RETURN o.name AS t LIMIT 5", q), q)
            for where in ("o.name = '창업진흥원'", "o.name IN ['창업진흥원']", "o.name CONTAINS '창업진흥원'", "toLower(o.name) CONTAINS '창업'"):
                self.assertFalse(misses_org(f"MATCH (n:Notice)-[:EXECUTED_BY]->(o:Organization) WHERE {where} RETURN n.title AS t LIMIT 5", q), where)
        for q in ("함양군 기업만 신청할 수 있는 사업", "이 공고 낸 기관의 다른 공고", "창업진흥원 예비창업패키지 신청 방법"):
            self.assertFalse(misses_org(loose, q), q)

    def test_parent_org_alone_is_not_the_asked_org(self):
        from agent.rag.text2cypher import misses_org
        ask = "산업통상부 국가기술표준원에서 지금 접수 중인 지원사업"
        for name, missing in (("산업통상부", True), ("국가기술표준원", False), ("산업통상부 국가기술표준원", False)):
            q = f"MATCH (n:Notice)-[:ANNOUNCED_BY]->(o:Organization {{name: '{name}'}}) RETURN n.title AS t LIMIT 5"
            self.assertEqual(misses_org(q, ask), missing, name)
        self.assertFalse(misses_org("MATCH (n:Notice)-[:EXECUTED_BY]->(o:Organization {name: '중소벤처기업진흥공단'}) RETURN n.title AS t LIMIT 5", "중진공이 맡은 사업"))

    def test_org_named_without_role_searches_both(self):
        from agent.rag.text2cypher import fix_org_relation
        one = "MATCH (n:Notice)-[:%s]->(o:Organization {name: '소상공인시장진흥공단'}) RETURN n.title AS t LIMIT 5"
        both = one % "ANNOUNCED_BY|EXECUTED_BY"
        for q in ("소진공이 지금 돌리고 있는 사업", "소진공 공고 보여줘", "소상공인시장진흥공단에서 하는 거 뭐 있어"):
            self.assertEqual(fix_org_relation(one % "ANNOUNCED_BY", q), both, q)
        for q in ("소진공이 낸 공고", "소진공이 맡은 사업", "소진공 명의로 올라온 공고", "소진공이 취급하는 공고", "이 공고랑 같은 데서 하는 거"):
            self.assertEqual(fix_org_relation(one % "EXECUTED_BY", q), one % "EXECUTED_BY", q)

    def test_either_relation_is_shown_as_one(self):
        from agent.agents.graph_query import relations
        self.assertEqual(relations("MATCH (n)-[:ANNOUNCED_BY|EXECUTED_BY]->(o) MATCH (n)-[:HAS_REQUIREMENT]->(r)"), ["공고 기관·수행 기관", "요건"])

    def test_no_announced_notice_falls_back_to_executed(self):
        class G(FakeGraph):
            def read_cypher(self, query, params=None):
                self.ran.append((query, params))
                return [{"notice_id": "B:1", "title": "A", "deadline": "2027-02-26"}] if "[:EXECUTED_BY]" in query else []
        raw = "MATCH (n:Notice)-[:ANNOUNCED_BY]->(o:Organization {name: '소상공인시장진흥공단'}) RETURN n.notice_id AS notice_id, n.title AS title, n.deadline AS deadline LIMIT 5"
        r = run(FakeRouter([raw]), G(), question="소진공이 낸 공고")
        self.assertEqual((r["outcome"], r["executed_instead"], len(r["rows"])), ("answered", True, 1))
        self.assertIn("EXECUTED_BY", r["cypher"])
        r = run(FakeRouter([raw]), G(), question="소진공이 직접 낸 공고")
        self.assertEqual((r["outcome"], r["executed_instead"]), ("empty", None))

    def test_none_does_not_retry(self):
        router = FakeRouter(["NONE"])
        r = run(router, FakeGraph(), question="공고 다 지워줘")
        self.assertEqual((r["outcome"], r["reason_code"]), ("held", "NO_CYPHER"))
        self.assertEqual(len(router.calls), 1)

    def test_degraded(self):
        self.assertEqual(run(None, FakeGraph())["outcome"], "degraded")
        r = run(FakeRouter(["MATCH (n:Notice) RETURN n.title AS t"]), FakeGraph(fail=True))
        self.assertEqual((r["outcome"], r["reason_code"]), ("degraded", "CYPHER_FAILED"))

    def test_missing_deadline_is_filled(self):
        class G(FakeGraph):
            def read_cypher(self, query, params=None):
                self.ran.append((query, params))
                if "$ids" in query:
                    return [{"notice_id": "B:1", "deadline": "2026-12-31"}]
                return [{"notice_id": "B:1", "title": "A"}, {"notice_id": "B:2", "title": "C"},
                        {"notice_id": "B:3", "title": "D", "deadline": "2027-01-05"}]
        g = G()
        r = run(FakeRouter([f"```cypher\n{GOOD}\n```"]), g)
        self.assertEqual(r["rows"][0]["deadline"], "2026-12-31")
        self.assertNotIn("deadline", r["rows"][1])          # 그래프에도 없으면 비워 둔다
        self.assertEqual(r["rows"][2]["deadline"], "2027-01-05")  # 이미 있으면 다시 묻지 않는다
        self.assertEqual(g.ran[1][1], {"ids": ["B:1", "B:2"]})

    def test_status_filled_when_no_deadline(self):
        from agent.rag.text2cypher import fill_deadlines
        class G(FakeGraph):
            def read_cypher(self, query, params=None):
                return [{"notice_id": "B:1", "deadline": None, "apply_status_kind": "UNTIL_BUDGET_EXHAUSTED"}]
        rows = [{"notice_id": "B:1", "title": "A"}, {"notice_id": "B:1", "title": "A", "deadline": None}]
        fill_deadlines(G(), rows)  # 모델이 deadline 열을 null로 돌려줘도 채운다
        self.assertEqual(rows[0], {"notice_id": "B:1", "title": "A", "apply_status_kind": "UNTIL_BUDGET_EXHAUSTED"})
        self.assertEqual(rows[1]["apply_status_kind"], "UNTIL_BUDGET_EXHAUSTED")

    def test_deadline_fill_failure_keeps_rows(self):
        from agent.rag.text2cypher import fill_deadlines
        rows = [{"notice_id": "B:1", "title": "A"}]
        fill_deadlines(FakeGraph(fail=True), rows)
        self.assertEqual(rows, [{"notice_id": "B:1", "title": "A"}])

    def test_no_notice_means_no_param(self):
        g = FakeGraph()
        r = run(FakeRouter([GOOD, GOOD]), g, notice_id=None)
        self.assertEqual(r["reject"], "UNKNOWN_PARAM:notice_id")
        self.assertEqual(g.ran, [])



class TestPromptExamples(unittest.TestCase):
    """지시문의 예시가 규칙과 어긋나면 작은 모델은 예시를 따른다(2026-12-23 개편 질문 0건)."""

    def test_example_queries_pass_our_own_validator(self):
        from agent.rag.text2cypher import CYPHER_SYSTEM

        queries = re.findall(r"```cypher\n(.*?)```", CYPHER_SYSTEM.split("예시:", 1)[1], re.DOTALL)
        self.assertGreater(len(queries), 5)
        for q in queries:
            ok, why, _ = validate_cypher(q, {"notice_id", "today"})
            self.assertTrue(ok, f"{why}: {q}")

    def test_region_reform_example_is_none(self):
        from agent.rag.text2cypher import CYPHER_SYSTEM

        examples = CYPHER_SYSTEM.split("예시:", 1)[1]
        self.assertRegex(examples, r"질문: [^\n]*개편[^\n]*\nNONE(\n|$)")


if __name__ == "__main__":
    unittest.main()


class TestCategoryDots(unittest.TestCase):
    def test_support_category_dot_normalized_only_there(self):
        from agent.rag.text2cypher import fix_category_dots

        q = "MATCH (n)-[:IN_SUPPORT_CATEGORY]->(:SupportCategory {name: '융자·보증'}) MATCH (k:Concept {name: '바이오·헬스'}) RETURN n LIMIT 5"
        out = fix_category_dots(q)
        self.assertIn("'융자ㆍ보증'", out)
        self.assertIn("'바이오·헬스'", out)
