"""모델·DB 없이 실행 범위와 연결 흐름을 검증한다."""
import asyncio
import unittest
from unittest.mock import patch

from agent.rag.cypher_scope import scope_current_notices
from agent.rag.text2cypher import build_text2cypher, run_text2cypher, validate_cypher
from tests.test_text2cypher import FakeGraph, FakeRouter, GOOD


class ScopeTest(unittest.TestCase):
    def test_missing_predicate(self):
        q, scoped = scope_current_notices('MATCH (offer:Notice) RETURN offer.title LIMIT 5')
        self.assertTrue(scoped)
        self.assertIn('offer.deadline >= $today', q)
        self.assertLess(q.index('WHERE'), q.index('RETURN'))
        self.assertTrue(validate_cypher(q, {'today'})[0])

    def test_or_is_wrapped(self):
        q, _ = scope_current_notices('MATCH (n:Notice) WHERE n.is_open = true OR true RETURN n.title')
        self.assertIn('WHERE (n.is_open = true OR true) AND (n.is_open = true', q)

    def test_reference_exempts_only_reference(self):
        q, _ = scope_current_notices('MATCH (n:Notice {notice_id: $notice_id})-[:ANNOUNCED_BY]->(o)<-[:ANNOUNCED_BY]-(m:Notice) RETURN m.title', has_reference=True)
        self.assertIn('m.deadline >= $today', q)
        self.assertNotIn('n.deadline', q)
        self.assertEqual(scope_current_notices(GOOD, has_reference=True), (GOOD, False))

    def test_model_literal_id_not_exempt(self):
        q, scoped = scope_current_notices("MATCH (n:Notice {notice_id: 'arbitrary'}) RETURN n.title", has_reference=True)
        self.assertTrue(scoped)
        self.assertIn('n.deadline', q)

    def test_reference_identity_kept_across_match(self):
        original = 'MATCH (n:Notice {notice_id: $notice_id}) MATCH (n)-[:ANNOUNCED_BY]->(o:Organization) RETURN o.name'
        self.assertEqual(scope_current_notices(original, has_reference=True), (original, False))

    def test_with_rebinding_does_not_inherit_reference_exemption(self):
        original = 'MATCH (n:Notice {notice_id: $notice_id}) WITH n.title AS title MATCH (n:Notice) RETURN n.title'
        q, scoped = scope_current_notices(original, has_reference=True)
        self.assertTrue(scoped)
        self.assertIn('n.deadline >= $today', q)

    def test_reference_alias_preserves_identity(self):
        original = 'MATCH (n:Notice {notice_id: $notice_id}) WITH n AS ref MATCH (ref)-[:ANNOUNCED_BY]->(o:Organization) RETURN o.name'
        self.assertEqual(scope_current_notices(original, has_reference=True), (original, False))

    def test_anonymous_and_collision(self):
        q, _ = scope_current_notices('MATCH (__scope_notice_0:Organization)<-[:ANNOUNCED_BY]-(:Notice) RETURN count(*)')
        self.assertIn('(__scope_notice_1:Notice)', q)
        self.assertIn('__scope_notice_1.deadline', q)

    def test_reverse_edge_infers_notice(self):
        q, _ = scope_current_notices('MATCH (org:Organization)<-[:ANNOUNCED_BY]-(offer) RETURN offer.title')
        self.assertIn('offer.deadline', q)
        self.assertNotIn('org.deadline', q)

    def test_literal_clause_names_untouched(self):
        original = "MATCH (n:Notice) WHERE n.title = 'MATCH Notice RETURN' RETURN n.title"
        q, _ = scope_current_notices(original)
        self.assertIn("n.title = 'MATCH Notice RETURN'", q)
        self.assertEqual(q.count('n.deadline >= $today'), 1)

    def test_with_scope(self):
        q, _ = scope_current_notices('MATCH (n:Notice) WITH n LIMIT 5 MATCH (n)-[:ANNOUNCED_BY]->(o) RETURN o.name')
        self.assertLess(q.index('WHERE'), q.index('WITH'))
        self.assertEqual(q.count('n.deadline >= $today'), 2)

    def test_include_closed_explicit(self):
        original = 'MATCH (n:Notice) RETURN n.title'
        self.assertEqual(scope_current_notices(original, include_closed=True), (original, False))

    def test_unsupported_nested_query_rejected(self):
        with self.assertRaisesRegex(ValueError, 'NESTED_MATCH_SCOPE'):
            scope_current_notices('MATCH (n:Notice) WHERE EXISTS { MATCH (n)-->(m) RETURN m } RETURN n')

    def test_non_notice_title_not_filtered(self):
        original = 'MATCH (a:LawArticle) RETURN a.title'
        self.assertEqual(scope_current_notices(original), (original, False))

    def test_unidentified_node_rejected(self):
        for original in ['MATCH (n) RETURN n', 'MATCH (o:Organization)<--(n) RETURN n.title']:
            with self.assertRaisesRegex(ValueError, 'UNCLASSIFIED_NODE_SCOPE'):
                scope_current_notices(original)

    def test_prompt_examples_still_validate_after_scope(self):
        import re
        from agent.rag.text2cypher import CYPHER_SYSTEM
        for original in re.findall(r'```cypher\n(.*?)```', CYPHER_SYSTEM, re.S):
            q, _ = scope_current_notices(original, has_reference=True)
            self.assertTrue(validate_cypher(q, {'today', 'notice_id'})[0], q)


class FlowScopeTest(unittest.TestCase):
    def execute(self, query, rows, include_closed=False):
        graph = FakeGraph(rows)
        router = FakeRouter([query])
        with patch('agent.rag.text2cypher.today_kst', return_value='2036-07-09'):
            result = asyncio.run(run_text2cypher(build_text2cypher(router, graph), '공고 검색', include_closed=include_closed))
        return result, graph

    def test_execution_receives_inclusive_today_predicate(self):
        result, graph = self.execute('MATCH (n:Notice) RETURN n.title, n.deadline AS deadline',
                                     [{'deadline': '2036-07-09'}, {'deadline': None}])
        self.assertEqual(result['rows'], [{'deadline': '2036-07-09'}, {'deadline': None}])
        self.assertIn('n.deadline >= $today', graph.ran[0][0])
        self.assertEqual(graph.ran[0][1]['today'], '2036-07-09')

    def test_closed_option_keeps_expired(self):
        rows = [{'deadline': '2036-07-08'}]
        result, graph = self.execute('MATCH (n:Notice) RETURN n.deadline AS deadline', rows, True)
        self.assertEqual(result['rows'], rows)
        self.assertNotIn('n.deadline >= $today', graph.ran[0][0])

    def test_closed_option_does_not_allow_writes(self):
        router = FakeRouter(['MATCH (n) DELETE n RETURN n'] * 2)
        graph = FakeGraph()
        result = asyncio.run(run_text2cypher(build_text2cypher(router, graph), '삭제', include_closed=True))
        self.assertEqual(result['outcome'], 'held')
        self.assertEqual(graph.ran, [])

    def test_worker_forwards_closed_option(self):
        from agent.agents.graph_query import run_graph_query
        async def collect():
            return [e async for e in run_graph_query(None, {'include_closed': True, 'question': '검색'})]
        with patch('agent.agents.graph_query.run_text2cypher', return_value={
            'rows': [], 'reason_code': None, 'outcome': 'empty', 'tools_used': [], 'provider': 'fake'
        }) as mocked:
            asyncio.run(collect())
            mocked.assert_awaited_once_with(None, '검색', None, include_closed=True)
