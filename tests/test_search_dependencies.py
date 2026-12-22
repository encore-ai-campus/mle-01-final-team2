"""Purpose-specific offline search supply; no startup or external model setup."""
import unittest
from unittest.mock import Mock, patch

from api import dependencies as deps
from api.services.eligibility import EngineEligibilityService
from tests.test_search_eligibility import chunk, engine, metadata
from tools.graphrag.search import BM25


def service(chunks):
    result = EngineEligibilityService.__new__(EngineEligibilityService)
    result._engine = engine(chunks)
    result._engine.is_open = lambda n: n["notice_id"] == "N1"
    result.retriever = None
    result._chunks_by = {"N1": chunks}
    return result


class TestSearchDependencies(unittest.TestCase):
    def prepare(self, discovery=None, qa=None):
        self.good, self.other = chunk(), chunk(1)
        self.source = service([self.good, self.other])
        return deps.prepare_search_dependencies(
            self.source,
            discovery_metadata=[metadata(self.good)] if discovery is None else discovery,
            qa_metadata=[metadata(self.good)] if qa is None else qa,
        )

    def test_identical_data_initializes_bm25_once(self):
        with patch("tools.graphrag.engine.BM25", wraps=BM25) as constructor:
            # The source fixture initializes its original BM25 in a different module.
            prepared = self.prepare()
        self.assertEqual(constructor.call_count, 1)
        a, b = prepared["discovery_retriever"], prepared["notice_qa_retriever"]
        self.assertIs(a.bm25, b.bm25)
        self.assertIs(a.chunks, b.chunks)
        self.assertIsNot(a, b)

    def test_different_data_has_different_indexes(self):
        a, b = chunk(), chunk(1)
        with patch("tools.graphrag.engine.BM25", wraps=BM25) as constructor:
            prepared = self.prepare(qa=[metadata(a), metadata(b)])
        self.assertEqual(constructor.call_count, 2)
        discovery, qa = prepared["discovery_retriever"], prepared["notice_qa_retriever"]
        self.assertIsNot(discovery.bm25, qa.bm25)
        self.assertEqual(len(discovery.chunks), 1)
        self.assertEqual(len(qa.chunks), 2)

    def test_nondefault_bm25_cannot_be_reused_as_default(self):
        c = chunk()
        source = engine([c])
        reusable = source.with_search_eligibility([metadata(c)])
        reusable.bm25 = BM25(reusable.chunks, k1=2)
        other = source.with_search_eligibility([metadata(c)], reuse=reusable)
        self.assertIsNot(other.bm25, reusable.bm25)
        self.assertEqual(other.bm25.k1, 1.5)

    def test_service_receives_discovery_retriever_and_view(self):
        prepared = self.prepare()
        staged = prepared["service"]
        self.assertIs(staged.retriever, prepared["discovery_retriever"])
        self.assertIs(staged._engine, prepared["discovery_engine"])
        self.assertEqual([c["chunk_id"] for c in staged._notice_chunks("N1")], [self.good["chunk_id"]])
        self.assertIsNone(self.source.retriever)
        self.assertEqual(len(self.source._notice_chunks("N1")), 2)

    def test_missing_metadata_has_no_raw_fallback(self):
        prepared = self.prepare(discovery=[], qa=[])
        for purpose in ["discovery_retriever", "notice_qa_retriever"]:
            r = prepared[purpose]
            self.assertEqual(r.chunks, [])
            self.assertEqual(r.search("지원", {"N1"}, 8), [])
        self.assertEqual(prepared["service"]._notice_chunks("N1"), [])

    def test_unreviewed_attachment_never_enabled_for_qa(self):
        a, b = chunk(), chunk(2, origin="ATTACHMENT_OCR")
        source = service([a, b])
        prepared = deps.prepare_search_dependencies(source, discovery_metadata=[metadata(a)],
                                                    qa_metadata=[metadata(a), metadata(b)])
        self.assertEqual(set(prepared["notice_qa_retriever"].by_id), {a["chunk_id"]})

    def test_allowed_scope_remains_a_per_search_argument(self):
        r = self.prepare()["notice_qa_retriever"]
        self.assertTrue(r.search("지원", {"N1"}, 8))
        self.assertEqual(r.search("지원", {"N2"}, 8), [])
        self.assertEqual(r.search("지원", set(), 8), [])
        self.assertEqual(len(r.chunks), 1)

    def test_last_error_and_query_caches_do_not_cross_purposes(self):
        prepared = self.prepare()
        a, b = prepared["discovery_retriever"], prepared["notice_qa_retriever"]
        a._set_error("MOCK_FAILURE")
        a._qcache["query"] = [1.0]
        self.assertIsNone(b.last_error)
        self.assertEqual(b._qcache, {})
        self.assertIsNot(a._lock, b._lock)

    def test_context_refresh_does_not_mix_source_versions(self):
        prepared = self.prepare()
        old = metadata(self.good)
        self.good["text"] += " changed"
        fresh = deps.prepare_search_dependencies(self.source, discovery_metadata=[old], qa_metadata=[old])
        self.assertEqual(fresh["discovery_retriever"].chunks, [])
        self.assertEqual(len(prepared["discovery_retriever"].chunks), 1)
        self.assertIsNot(fresh["orchestrators"], prepared["orchestrators"])

    def test_preparation_does_not_read_dense_paths_or_global_retriever(self):
        with patch("agent.rag.from_env", side_effect=AssertionError("No operational index lookup")), \
                patch.object(deps, "get_retriever", side_effect=AssertionError("No legacy fallback")):
            prepared = self.prepare()
        self.assertFalse(prepared["notice_qa_retriever"].dense_ready)

    def test_preparation_failure_never_falls_back_to_legacy(self):
        source = service([chunk()])
        with patch.object(source._engine, "with_search_eligibility", side_effect=ValueError("invalid metadata")), \
                patch.object(deps, "get_retriever") as legacy, self.assertRaises(ValueError):
            deps.prepare_search_dependencies(source, discovery_metadata=[], qa_metadata=[])
        legacy.assert_not_called()
        self.assertIsNone(source.retriever)

    def test_staged_graph_is_cached_only_in_prepared_context(self):
        prepared = self.prepare()
        judge, eligibility_graph, orchestrator = object(), object(), object()
        with patch.object(deps, "judge_for_agent", return_value=judge) as judge_builder, \
                patch("agent.graph.build_graph", return_value=eligibility_graph) as build, \
                patch.object(deps, "_orchestrator_for_retriever", return_value=orchestrator) as orch:
            self.assertIs(deps.get_search_orchestrator(prepared), orchestrator)
            self.assertIs(deps.get_search_orchestrator(prepared), orchestrator)
        judge_builder.assert_called_once_with(prepared["service"])
        self.assertIs(build.call_args.args[0], judge)
        self.assertEqual(build.call_count, 1)
        orch.assert_called_once_with(eligibility_graph, None, prepared["service"], None,
                                     prepared["notice_qa_retriever"])

    def test_changed_router_builds_new_graph(self):
        prepared = self.prepare()
        first, second = Mock(), Mock()
        with patch("agent.graph.build_graph"), patch.object(deps, "_orchestrator_for_retriever") as build:
            deps.get_search_orchestrator(prepared, first)
            deps.get_search_orchestrator(prepared, second)
            deps.get_search_orchestrator(prepared, first)
        self.assertEqual(build.call_count, 2)

    def test_runner_construction_receives_qa_retriever_and_open_scope(self):
        prepared = self.prepare()
        with patch("agent.agents.build_notice_qa") as qa, patch("agent.agents.build_definition"), \
                patch("agent.orchestrator.make_runners") as runners, \
                patch("agent.orchestrator.build_orchestrator"):
            deps._orchestrator_for_retriever(object(), None, prepared["service"], None,
                                            prepared["notice_qa_retriever"])
        self.assertIs(qa.call_args.args[0], prepared["notice_qa_retriever"])
        self.assertEqual(qa.call_args.args[3](), {"N1"})
        self.assertIs(runners.call_args.args[1], qa.return_value)

    def test_legacy_get_retriever_remains_cached_and_attached(self):
        source = service([chunk()])
        deps.get_retriever.cache_clear()
        try:
            with patch.object(deps, "get_eligibility_service", return_value=source), \
                    patch("agent.llm.router._env_map", return_value={"RAG_GRAPH_BOOST": "4"}), \
                    patch.object(deps, "get_graph_repo", return_value="graph-repo"), \
                    patch("agent.rag.from_env") as factory:
                first = deps.get_retriever()
                self.assertIs(first, deps.get_retriever())
                factory.assert_called_once_with(source._engine.chunks, source._engine.bm25,
                                                graph_repo="graph-repo")
                self.assertIs(source.retriever, first)
        finally:
            deps.get_retriever.cache_clear()

    def test_legacy_orchestrator_uses_legacy_provider(self):
        source = service([chunk()])
        graph = object()
        try:
            with patch.object(deps, "get_retriever") as provider, \
                    patch.object(deps, "_orchestrator_for_retriever") as build:
                deps.get_orchestrator(graph, None, source, None)
                build.assert_called_once_with(graph, None, source, None, provider.return_value)
        finally:
            deps._ORCH.clear()
