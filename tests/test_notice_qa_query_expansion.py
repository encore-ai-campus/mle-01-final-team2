"""Explicit BM25 E1 integration, with no external providers."""
import asyncio
import unittest
from unittest.mock import patch

from agent.agents.notice_qa import build_notice_qa, expand_search_query
from agent.rag.hybrid import HybridRetriever
from tests.test_search_eligibility import chunk, engine, metadata


class TestQueryExpansion(unittest.TestCase):
    def test_preserves_conditions_and_negation(self):
        q = "서울 거주 만 39세 창업 3년 이하, 500만원 넘으면 안 되는데 신청은 어디서 해?"
        expanded = expand_search_query(q)
        self.assertTrue(expanded.startswith(q))
        self.assertIn("접수처", expanded)
        self.assertEqual(expand_search_query(expanded), expanded)

    def test_deduplicates_added_words(self):
        q = "신청 접수 신청 절차 알려줘"
        expanded = expand_search_query(q)
        self.assertEqual(expanded.count("접수처"), 1)
        self.assertEqual(expanded.count("절차"), 1)
        self.assertEqual(expand_search_query(expanded), expanded)

    def test_empty_and_unrecognized_queries(self):
        for q in ["", " ", "안녕하세요"]:
            self.assertEqual(expand_search_query(q), q)

    def test_channel_opposites_not_added(self):
        q = "온라인으로 신청 가능해?"
        self.assertNotIn("방문", expand_search_query(q))
        self.assertNotIn("온라인", expand_search_query("방문 접수는 어디서 하나요?"))

    def run_graph(self, q, texts, *, enabled=True, dense=False, router=None):
        from agent.agents import notice_qa

        docs = [{**chunk(i), "text": text, "section": "apply_method"} for i, text in enumerate(texts)]
        # Recompute provenance for mock metadata; no real source data is approved.
        import hashlib

        for c in docs:
            c["content_hash"] = hashlib.sha256(c["text"].encode()).hexdigest()
        view = engine(docs).with_search_eligibility([metadata(c) for c in docs])
        r = HybridRetriever(view.chunks, view.bm25)
        calls = []
        original = r.search_detailed
        emitted = []
        original_emit = notice_qa._emit

        def emit(kind, **data):
            emitted.append({"type": kind, **data})
            return original_emit(kind, **data)

        def search(query, allowed, top):
            calls.append((query, allowed, top))
            return original(query, allowed, top)

        graph = build_notice_qa(r, router, lambda _: {"title": "Mock", "source": "BIZINFO"},
                                lambda: {"N1"}, crag="v1", reranker=None, intent_expansion=enabled)
        state = {"question": q, "notice_ids": ["N1"], "rewrites": 0, "tools_used": [], "failures": {}}
        with patch.object(r, "search_detailed", side_effect=search), \
                patch.object(HybridRetriever, "dense_ready", new_callable=lambda: property(lambda _: dense)), \
                patch.object(notice_qa, "_emit", side_effect=emit):
            result = asyncio.run(graph.ainvoke(state))
        result["_emitted_text"] = "".join(e.get("text", "") for e in emitted if e["type"] == "token")
        return result, calls

    def test_original_and_search_query_are_separate(self):
        q = "어떻게 신청하나요?"
        state, calls = self.run_graph(q, ["이메일 접수"])
        self.assertEqual(state["question"], q)
        self.assertEqual(state["query"], q)
        self.assertEqual(state["search_query"], expand_search_query(q))
        self.assertEqual(calls, [(expand_search_query(q), {"N1"}, 8)])

    def test_default_disabled(self):
        q = "신청 방법 알려줘"
        _, calls = self.run_graph(q, ["신청 방법 접수 안내"], enabled=False)
        self.assertEqual(calls[0][0], q)

    def test_dense_receives_unexpanded_query(self):
        q = "신청 방법 알려줘"
        _, calls = self.run_graph(q, ["신청 방법 접수 안내"], dense=True)
        self.assertEqual(calls[0][0], q)
        self.assertTrue(all("접수처" not in query for query, _, _ in calls))

    def test_dense_vague_prep_query_gets_document_words(self):
        q = "뭘 준비해야 돼?"
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                _, calls = self.run_graph(q, ["제출 서류 사업계획서"], enabled=enabled, dense=True)
                self.assertEqual(calls[0][0], f"{q} 제출 구비서류 증빙서류")

    def test_rewrite_does_not_accumulate_expansion(self):
        from agent.llm.providers import Completion

        class Router:
            async def generate(self, *args, **kwargs):
                return Completion(text="제출 서류", provider="mock")

        q = "신청은 어디서 해?"
        state, calls = self.run_graph(q, [], router=Router())
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], expand_search_query(q))
        self.assertEqual(calls[1][0], expand_search_query("제출 서류"))
        self.assertNotIn("접수처", calls[1][0])
        self.assertEqual(state["question"], q)
        self.assertEqual(state["rewrites"], 1)
        self.assertNotEqual(state["outcome"], "answered")

    def test_empty_evidence_stays_held(self):
        state, calls = self.run_graph("참가비와 신청 방법은?", [])
        self.assertEqual(state["outcome"], "held")
        self.assertEqual(state.get("cited", []), [])
        self.assertLessEqual(len(calls), 2)

    def test_partial_method_does_not_invent_fee(self):
        state, _ = self.run_graph("참가비와 신청 방법은?", ["방문 접수만 가능합니다."])
        answer = state["_emitted_text"]
        self.assertIn("방문", answer)
        self.assertIn("확인", answer)
        self.assertNotIn("무료", answer)
        self.assertNotIn("0원", answer)
        self.assertNotIn("참가비 없음", answer)

    def test_online_question_does_not_turn_visit_into_online(self):
        state, _ = self.run_graph("온라인으로 신청 가능해? 어디로 가야 돼?", ["방문 접수만 가능합니다."])
        self.assertTrue(state["outcome"] == "held" or "방문" in state["_emitted_text"])
        self.assertNotIn("온라인 신청 가능", state["_emitted_text"])
        self.assertNotIn("온라인 접수 가능", state["_emitted_text"])

    def test_answer_provider_receives_original_question(self):
        from agent.llm import LLMError

        class Router:
            messages = None

            async def open_stream(self, role, messages):
                self.messages = messages
                raise LLMError("mock failure")

        router = Router()
        q = "어떻게 신청하나요?"
        self.run_graph(q, ["이메일 접수"], router=router)
        self.assertTrue(router.messages[-1]["content"].endswith("질문: " + q))

    def test_invalid_citation_still_blocks_and_closes_stream(self):
        class Stream:
            degraded = False
            usage = None
            provider = "mock"
            fallback_depth = 0
            closed = False

            async def tokens(self):
                try:
                    yield "이메일로 접수합니다 [N9#support_details:0]. "
                    yield "SHOULD_NOT_STREAM"
                finally:
                    self.closed = True

        stream = Stream()

        class Router:
            async def open_stream(self, role, messages):
                return stream

        state, _ = self.run_graph("어떻게 신청하나요?", ["이메일 접수"], router=Router())
        self.assertEqual(state["reason_code"], "OUTPUT_BLOCKED")
        self.assertTrue(stream.closed)
        self.assertNotIn("SHOULD_NOT_STREAM", state["_emitted_text"])
        self.assertNotIn("N9#support_details:0", state["_emitted_text"])

    def test_expansion_cannot_reintroduce_ineligible_neighbors(self):
        from agent.agents.notice_qa import run_qa

        good, excluded = chunk(), chunk(1)
        view = engine([good, excluded]).with_search_eligibility([metadata(good)])
        r = HybridRetriever(view.chunks, view.bm25)
        graph = build_notice_qa(r, None, lambda _: {"title": "Mock"}, lambda: {"N1"},
                                crag="v1", reranker=None, expand=True, intent_expansion=True)

        async def collect():
            return [e async for e in run_qa(graph, {"question": "지원 금액", "notice_ids": ["N1"]})]

        done = next(e for e in asyncio.run(collect()) if e["type"] == "done")
        self.assertNotIn(excluded["chunk_id"], done["context"])
        self.assertNotIn(excluded["chunk_id"], done["cited"])
