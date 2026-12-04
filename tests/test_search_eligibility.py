"""Offline contract tests for the staged search-eligibility view."""
import asyncio
import hashlib
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from tools.graphrag.cleaned import select_search_chunks
from tools.graphrag.engine import Engine
from tools.graphrag.search import BM25


def chunk(i=0, origin="API"):
    text = "지원 금액 안내 신청 접수 " + str(i)
    return {"chunk_id": f"N1#support_details:{i}", "notice_id": "N1",
            "source_system": "BIZINFO", "source": "BIZINFO", "section": "support_details",
            "origin": origin, "text": text,
            "content_hash": hashlib.sha256(text.encode()).hexdigest()}


def metadata(c, **updates):
    return {"chunk_id": c["chunk_id"], "notice_id": c["notice_id"],
            "source_system": c["source_system"], "origin": c["origin"],
            "section_original": c["section"], "source_content_hash": c["content_hash"],
            "text": c["text"], "search_eligible": True, "privacy_status": "CLEARED",
            "content_review_status": "UNREVIEWED", **updates}


def engine(chunks):
    e = Engine.__new__(Engine)
    e.chunks = chunks
    e.bm25 = BM25(chunks)
    e.notices = [{"notice_id": "N1", "conditions": [{"attribute": "region"}]}]
    e.by_id = {"N1": e.notices[0]}
    return e


class TestSearchEligibility(unittest.TestCase):
    def test_unreviewed_api_allowed(self):
        c = chunk()
        selected, counts = select_search_chunks([c], [metadata(c)])
        self.assertEqual(len(selected), 1)
        self.assertEqual(counts, {"eligible": 1})

    def test_false_and_non_boolean_eligible_blocked(self):
        c = chunk()
        for value in [False, None, 1, "true"]:
            with self.subTest(value=value):
                self.assertEqual(select_search_chunks([c], [metadata(c, search_eligible=value)])[0], [])

    def test_privacy_must_be_cleared(self):
        c = chunk()
        for value in [None, "REVIEW_REQUIRED", "cleared"]:
            with self.subTest(value=value):
                self.assertEqual(select_search_chunks([c], [metadata(c, privacy_status=value)])[0], [])

    def test_missing_metadata_blocked(self):
        self.assertEqual(select_search_chunks([chunk()], [])[1], {"missing_metadata": 1})

    def test_missing_fields_blocked(self):
        c = chunk()
        for key in ["source_content_hash", "notice_id", "source_system", "origin", "section_original",
                    "search_eligible", "privacy_status", "content_review_status", "text"]:
            record = metadata(c)
            record.pop(key)
            with self.subTest(key=key):
                self.assertEqual(select_search_chunks([c], [record])[0], [])

    def test_changed_source_rejected_even_with_stale_content_hash(self):
        c = chunk()
        record = metadata(c)
        c["text"] += " changed"
        self.assertEqual(select_search_chunks([c], [record])[1], {"source_mismatch": 1})

    def test_reference_mismatches_blocked(self):
        c = chunk()
        for key in ["notice_id", "source_system", "origin", "section_original"]:
            with self.subTest(key=key):
                self.assertEqual(select_search_chunks([c], [metadata(c, **{key: "OTHER"})])[0], [])

    def test_duplicate_metadata_is_ambiguous(self):
        c = chunk()
        self.assertEqual(select_search_chunks([c], [metadata(c), metadata(c)])[1], {"duplicate_metadata": 1})

    def test_attachments_and_ocr_never_approved_implicitly(self):
        for origin in ["ATTACHMENT", "ATTACHMENT_OCR", "UNKNOWN"]:
            c = chunk(origin=origin)
            with self.subTest(origin=origin):
                self.assertEqual(select_search_chunks([c], [metadata(c)])[1], {"unsupported_origin": 1})

    def test_no_invented_review_state(self):
        c = chunk()
        self.assertEqual(select_search_chunks([c], [metadata(c, content_review_status="VERIFIED")])[0], [])

    def test_sanitized_text_used_without_mutating_inputs(self):
        c = chunk()
        record = metadata(c, text="지원 금액 [REDACTED]")
        before = deepcopy((c, record))
        selected, _ = select_search_chunks([c], [record])
        self.assertEqual(selected[0]["text"], record["text"])
        self.assertEqual(selected[0]["content_hash"], hashlib.sha256(record["text"].encode()).hexdigest())
        self.assertEqual((c, record), before)

    def test_blank_search_text_rejected(self):
        c = chunk()
        self.assertEqual(select_search_chunks([c], [metadata(c, text=" ")])[0], [])

    def test_view_rebuilds_bm25_and_preserves_structured_conditions(self):
        good, bad = chunk(), chunk(1)
        e = engine([good, bad])
        view = e.with_search_eligibility([metadata(good)])
        self.assertEqual(view.bm25.n, 1)
        self.assertIs(view.bm25.docs, view.chunks)
        self.assertEqual(view.bm25.avg, BM25(view.chunks).avg)
        self.assertIs(view.notices, e.notices)
        self.assertIs(view.by_id, e.by_id)
        self.assertEqual(len(e.chunks), 2)
        self.assertEqual(e.bm25.n, 2)

    def test_hybrid_dense_reranker_and_expansion_share_view(self):
        from agent.agents.notice_qa import context_ids, expand_hits, section_map
        from agent.rag.hybrid import HybridRetriever

        good, bad = chunk(), chunk(1)
        view = engine([good, bad]).with_search_eligibility([metadata(good)])
        r = HybridRetriever(view.chunks, view.bm25)
        self.assertIs(r.chunks, view.chunks)
        self.assertEqual(set(r.by_id), {good["chunk_id"]})
        self.assertFalse(r._allowed_dense(bad["chunk_id"], {"N1"}))
        hits = r.search_detailed("지원", {"N1"}, 8)["hits"]
        self.assertEqual({h["chunk"]["chunk_id"] for h in hits}, {good["chunk_id"]})
        self.assertEqual(context_ids(expand_hits(hits, section_map(r.chunks))), [good["chunk_id"]])

    def test_qa_supplement_and_final_citations_cannot_reintroduce_excluded(self):
        events = self.qa_events(include_good=True)
        done = next(e for e in events if e["type"] == "done")
        self.assertNotIn(chunk(1)["chunk_id"], done.get("context", []))
        self.assertNotIn(chunk(1)["chunk_id"], done.get("cited", []))
        self.assertTrue(done.get("context") or done.get("cited"))

    def test_dense_build_and_search_use_only_selected_chunks(self):
        from agent.rag.dense import DenseIndex, build
        from agent.rag.hybrid import HybridRetriever
        from tests.test_orchestration import FakeEmbedder

        good, bad = chunk(), chunk(1)
        view = engine([good, bad]).with_search_eligibility([metadata(good)])
        embedder = FakeEmbedder()
        with tempfile.TemporaryDirectory() as directory:
            build(view.chunks, embedder, Path(directory), log=lambda _: None)
            dense = DenseIndex.load(Path(directory))
            self.assertEqual(dense.ids, [good["chunk_id"]])
            r = HybridRetriever(view.chunks, view.bm25, dense, embedder)
            hits = r.search_detailed("지원", {"N1"}, 8)["hits"]
            self.assertEqual({h["chunk"]["chunk_id"] for h in hits}, {good["chunk_id"]})

    def test_build_cli_consumes_view_chunks(self):
        from agent.rag.build_index import main
        from tests.test_orchestration import FakeEmbedder

        c = chunk()
        view = engine([c, chunk(1)]).with_search_eligibility([metadata(c)])
        view.input_layer = "mock"
        with patch("tools.graphrag.engine.Engine", return_value=view), \
                patch("agent.rag.embedder.config_from_env", return_value=FakeEmbedder().cfg), \
                patch("agent.rag.embedder.Embedder"), \
                patch("agent.rag.dense.build", return_value={}) as build, patch("builtins.print"):
            self.assertEqual(main([]), 0)
        self.assertIs(build.call_args.args[0], view.chunks)

    def test_reranker_receives_only_eligible_candidates(self):
        from agent.rag.hybrid import HybridRetriever
        from agent.rag.rerank import rerank_hits

        c = chunk()
        view = engine([c, chunk(1)]).with_search_eligibility([metadata(c)])
        r = HybridRetriever(view.chunks, view.bm25)
        hits = r.search_detailed("지원", {"N1"}, 8)["hits"]
        from unittest.mock import Mock

        reranker = Mock()
        reranker.score.return_value = [1.0]
        out = rerank_hits(reranker, "지원", hits, 8)
        self.assertEqual(reranker.score.call_args.args[1], [view.chunks[0]["text"]])
        self.assertEqual(out[0]["chunk"]["chunk_id"], c["chunk_id"])

    def test_no_eligible_evidence_abstains(self):
        events = self.qa_events(include_good=False)
        done = next(e for e in events if e["type"] == "done")
        self.assertNotEqual(done["outcome"], "answered")
        self.assertEqual(done.get("context", []), [])
        self.assertEqual(done.get("cited", []), [])

    def qa_events(self, include_good):
        from agent.agents.notice_qa import build_notice_qa, run_qa
        from agent.rag.hybrid import HybridRetriever

        good, bad = chunk(), chunk(1)
        view = engine([good, bad]).with_search_eligibility([metadata(good)] if include_good else [])
        r = HybridRetriever(view.chunks, view.bm25)
        graph = build_notice_qa(r, None, lambda _: {"title": "Mock notice", "source": "BIZINFO"},
                               lambda: {"N1"}, crag="v1", expand=True, reranker=None)

        async def collect():
            with patch("socket.socket.connect", side_effect=AssertionError("Network prohibited")):
                return [e async for e in run_qa(graph, {"question": "지원 금액", "notice_ids": ["N1"]})]

        return asyncio.run(collect())
