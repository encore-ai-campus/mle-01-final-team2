"""Mock-only tests for the isolated Dense evaluation runner."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import eval_dense_api as runner

from agent.rag.dense import DenseIndex, _save_index
from agent.rag.embedder import EmbedConfig, Embedder, EmbeddingError


def _chunk(cid: str, text: str, notice: str = "N1") -> dict:
    return {
        "chunk_id": cid, "notice_id": notice, "source_system": "BIZINFO",
        "origin": "API", "section": "title_summary", "text": text,
    }


def _metadata(chunk: dict, **overrides) -> dict:
    row = {
        "chunk_id": chunk["chunk_id"], "notice_id": chunk["notice_id"],
        "source_system": chunk["source_system"], "origin": "API",
        "section_original": chunk["section"], "source_content_hash": hashlib.sha256(chunk["text"].encode()).hexdigest(),
        "search_eligible": True, "privacy_status": "CLEARED", "content_review_status": "UNREVIEWED",
        "text": chunk["text"],
    }
    row.update(overrides)
    return row


def _dataset(chunks=None, questions=None):
    chunks = chunks or [_chunk("N1#api:0", "지원사업 신청 방법 안내")]
    questions = questions or [{"qid": "Q1", "notice_id": "N1", "kind": "answerable", "question": "신청 방법은?", "chunk_ids": [chunks[0]["chunk_id"]]}]
    return {
        "chunks": chunks, "questions": questions,
        "candidate_sha256": runner._candidate_data_hash(chunks),
        "screen": {"chunk_flagged_ids": {}},
    }


class SelectionAndSafetyTests(unittest.TestCase):
    def test_shared_filter_requires_exact_metadata_and_cleared_state(self):
        from tools.graphrag.cleaned import select_search_chunks

        source = [_chunk("N1#api:0", "공개 안내"), _chunk("N1#api:1", "미승인")]
        metadata = [_metadata(source[0]), _metadata(source[1], search_eligible=False)]
        selected, counts = select_search_chunks(source, metadata)
        self.assertEqual([x["chunk_id"] for x in selected], [source[0]["chunk_id"]])
        self.assertEqual(counts["eligible"], 1)
        self.assertEqual(counts["search_not_eligible"], 1)

    def test_hash_mismatch_is_excluded(self):
        from tools.graphrag.cleaned import select_search_chunks

        source = [_chunk("N1#api:0", "current")]
        selected, counts = select_search_chunks(source, [_metadata(source[0], source_content_hash="old")])
        self.assertEqual(selected, [])
        self.assertEqual(counts["source_mismatch"], 1)

    def test_safety_scan_reports_types_without_values(self):
        text = "문의: staff@example.org 02-1234-5678 and 900101-1234567"
        flags, domains = runner._pattern_types(text)
        self.assertIn("email_candidate", flags)
        self.assertIn("phone_candidate", flags)
        self.assertIn("national_id_pattern", flags)
        self.assertEqual(domains["unclassified_domain"], 1)
        self.assertNotIn(text, repr((flags, domains)))

    def test_pending_safety_decision_excludes_flagged_chunk(self):
        chunks = [_chunk("N1#safe", "plain text"), _chunk("N1#flag", "contact x@sample.invalid")]
        with tempfile.TemporaryDirectory() as temp:
            review = Path(temp) / "review.csv"
            review.write_text("chunk_id,candidate_types,review_decision,reviewer\n", encoding="utf-8")
            selected, excluded = runner.apply_review_decisions(chunks, review, {"N1#flag"})
        self.assertEqual([c["chunk_id"] for c in selected], ["N1#safe"])
        self.assertEqual(excluded["privacy_review_pending"], ["N1#flag"])

    def test_review_include_requires_named_reviewer(self):
        chunk = _chunk("N1#flag", "x@sample.invalid")
        with tempfile.TemporaryDirectory() as temp:
            review = Path(temp) / "review.csv"
            review.write_text("chunk_id,candidate_types,review_decision,reviewer\nN1#flag,email,INCLUDE,\n", encoding="utf-8")
            with self.assertRaises(runner.EvaluationBlocked):
                runner.apply_review_decisions([chunk], review, {"N1#flag"})

    def test_execution_blocks_incomplete_privacy_review_before_approval_or_network(self):
        chunk = _chunk("N1#flag", "contact x@sample.invalid")
        dataset = _dataset([chunk])
        dataset["screen"] = {"chunk_flagged_ids": {chunk["chunk_id"]: ["email_candidate"]}}
        with tempfile.TemporaryDirectory() as temp:
            review = Path(temp) / "review.csv"
            review.write_text("chunk_id,candidate_types,review_decision,reviewer\n", encoding="utf-8")
            with self.assertRaisesRegex(runner.EvaluationBlocked, "explicit INCLUDE or EXCLUDE"):
                runner.evaluate_dense(
                    dataset, index_dir=Path(temp), output_dir=Path(temp) / "out",
                    approval_path=Path(temp) / "missing-approval.json", review_path=review,
                    execute=True, max_cost_usd=0.20,
                )

    def test_dry_run_does_not_construct_embedder(self):
        dataset = _dataset()
        with tempfile.TemporaryDirectory() as temp:
            result = runner.evaluate_dense(
                dataset, index_dir=Path(temp) / "index", output_dir=Path(temp) / "out",
                execute=False,
            )
        self.assertEqual(result["status"], "DRY_RUN")
        self.assertEqual(result["external_requests"], 0)

    def test_index_path_must_be_os_temp(self):
        with self.assertRaises(runner.EvaluationBlocked):
            runner._assert_temp_path(ROOT / "data" / "index")

    def test_model_or_dataset_change_uses_a_distinct_index_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            one = runner._dataset_index_dir(root, "a" * 64, "text-embedding-3-small", 512)
            other_data = runner._dataset_index_dir(root, "b" * 64, "text-embedding-3-small", 512)
            other_model = runner._dataset_index_dir(root, "a" * 64, "other-model", 512)
        self.assertNotEqual(one, other_data)
        self.assertNotEqual(one, other_model)

    def test_explicit_execution_without_approval_is_blocked_before_network(self):
        dataset = _dataset()
        class NeverEmbed:
            def __init__(self, *_args, **_kwargs):
                raise AssertionError("embedder must not be created")
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(runner.EvaluationBlocked):
            runner.evaluate_dense(
                dataset, index_dir=Path(temp), output_dir=Path(temp) / "out",
                execute=True, max_cost_usd=0.20, embedder_factory=NeverEmbed,
            )

    def test_manifest_and_queue_contain_ids_but_never_text(self):
        chunk = _chunk("N1#api:0", "staff@agency.example")
        dataset = {
            "chunks": [chunk], "api_chunks": [chunk], "raw_chunk_count": 1, "api_chunk_count": 1,
            "excluded_ids_by_reason": {}, "metadata_path": runner.DEFAULT_METADATA,
            "snapshot_sha256": "snapshot", "metadata_sha256": "metadata", "questions_sha256": "questions",
            "candidate_sha256": "candidate", "candidate_ids_sha256": "ids",
            "screen": {
                "chunk_flagged_ids": {chunk["chunk_id"]: ["email_candidate"]},
                "chunk_pattern_chunk_counts": {"email_candidate": 1},
                "email_domain_candidate_counts": {"unclassified_domain": 1},
                "questions_with_any_pattern": 0, "question_pattern_counts": {}, "expanded_query_pattern_counts": {},
            },
            "questions": [], "gold": {}, "selection_counts": {"eligible": 1},
        }
        with tempfile.TemporaryDirectory() as temp:
            manifest_path, queue_path = runner.write_candidate_manifest(dataset, Path(temp) / "candidate")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            queue = queue_path.read_text(encoding="utf-8-sig")
        self.assertEqual(manifest["status"], "PENDING_PRIVACY_REVIEW_AND_PROJECT_APPROVAL")
        self.assertFalse(manifest["external_transmission_approved"])
        self.assertEqual(manifest["included_chunk_ids"], [chunk["chunk_id"]])
        self.assertIn(chunk["chunk_id"], queue)
        self.assertNotIn(chunk["text"], json.dumps(manifest) + queue)

    def test_approval_binds_dataset_review_model_dimension_and_price(self):
        approval = {
            "status": "APPROVED", "external_transmission_approved": True,
            "dataset_sha256": "data", "privacy_review_sha256": "review",
            "model": "text-embedding-3-small", "dimensions": 512,
            "price_per_million_tokens_usd": 0.02, "max_cost_usd": 0.20,
            "data_reviewer": "reviewer", "project_approver": "approver",
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "approval.json"
            path.write_text(json.dumps(approval), encoding="utf-8")
            runner._approval_check(path, "data", "review", "text-embedding-3-small", 512, 0.20, 0.02)
            with self.assertRaises(runner.EvaluationBlocked):
                runner._approval_check(path, "data", "review", "text-embedding-3-small", 512, 0.20, 0.03)


class CheckpointTests(unittest.TestCase):
    def test_checkpoint_reuses_embedding_after_partial_failure(self):
        class FakeBase:
            cfg = SimpleNamespace(model="test", dim=2)
            def __init__(self):
                self.calls = []
                self._client = SimpleNamespace(embeddings=SimpleNamespace(create=lambda **_kw: None))
            def embed(self, texts):
                self.calls.append(list(texts))
                if "fail" in texts:
                    raise EmbeddingError("MockFailure")
                return [[1.0, 0.0] for _ in texts]

        with tempfile.TemporaryDirectory() as temp:
            cache = runner.VectorCheckpoint(Path(temp) / "vectors.sqlite3", "data-sha", "test", 2)
            base = FakeBase()
            wrapped = runner.CheckpointEmbedder(base, cache)
            self.assertEqual(wrapped.embed(["saved"]), [[1.0, 0.0]])
            with self.assertRaises(EmbeddingError):
                wrapped.embed(["fail"])
            self.assertEqual(wrapped.embed(["saved"]), [[1.0, 0.0]])
            self.assertEqual(base.calls, [["saved"], ["fail"]])
            cache.close()

    def test_checkpoint_metadata_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "vectors.sqlite3"
            first = runner.VectorCheckpoint(path, "data-one", "test", 2)
            first.close()
            with self.assertRaises(runner.EvaluationBlocked):
                runner.VectorCheckpoint(path, "data-two", "test", 2)

    def test_embedder_request_contains_only_model_input_and_dimensions(self):
        import httpx

        calls = []
        def handler(request):
            body = json.loads(request.content)
            calls.append(body)
            return httpx.Response(200, json={
                "object": "list", "model": "text-embedding-3-small",
                "data": [{"object": "embedding", "index": 0, "embedding": [1.0, 0.0]}],
                "usage": {"prompt_tokens": 3, "total_tokens": 3},
            })
        client = httpx.Client(transport=httpx.MockTransport(handler))
        cfg = EmbedConfig("https://unit.test/v1", "text-embedding-3-small", "mock-key", 2, Path("unused"))
        base = Embedder(cfg, http_client=client)
        observed_usage = []
        with tempfile.TemporaryDirectory() as temp:
            checkpoint = runner.VectorCheckpoint(Path(temp) / "v.sqlite3", "data", cfg.model, 2)
            wrapped = runner.CheckpointEmbedder(base, checkpoint, lambda count, tokens: observed_usage.append((count, tokens)))
            vector = wrapped.embed(["safe mock text"])[0]
            checkpoint.close()
        self.assertEqual(vector, [1.0, 0.0])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["model"], cfg.model)
        self.assertEqual(calls[0]["dimensions"], 2)
        self.assertEqual(calls[0]["input"], ["safe mock text"])
        self.assertNotIn("chunk_id", calls[0])
        self.assertNotIn("notice_id", calls[0])
        self.assertEqual(observed_usage, [(1, 3)])
        client.close()

    def test_mock_response_dimension_mismatch_is_rejected(self):
        import httpx

        def handler(_request):
            return httpx.Response(200, json={
                "object": "list", "model": "test",
                "data": [{"object": "embedding", "index": 0, "embedding": [1.0]}],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            })
        client = httpx.Client(transport=httpx.MockTransport(handler))
        base = Embedder(EmbedConfig("https://unit.test/v1", "test", "mock-key", 2, Path("unused")), http_client=client)
        with self.assertRaises(EmbeddingError):
            base.embed(["short"])
        client.close()

    def test_provider_error_message_is_not_exposed(self):
        import httpx

        marker = "sk-test-synthetic-private-marker-123456"
        def handler(_request):
            return httpx.Response(500, json={"error": {"message": marker, "type": "mock_error"}})
        client = httpx.Client(transport=httpx.MockTransport(handler))
        cfg = EmbedConfig("https://unit.test/v1", "test", "mock-key", 2, Path("unused"))
        base = Embedder(cfg, http_client=client)
        with tempfile.TemporaryDirectory() as temp:
            checkpoint = runner.VectorCheckpoint(Path(temp) / "v.sqlite3", "data", cfg.model, 2)
            wrapped = runner.CheckpointEmbedder(base, checkpoint)
            with self.assertRaises(RuntimeError) as raised:
                wrapped.embed(["synthetic input"])
            checkpoint.close()
        self.assertNotIn(marker, str(raised.exception))
        client.close()

    def test_dense_index_integrity_load_and_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "dense"
            ids = ["c1", "c2"]
            mat = np.asarray([[1, 0], [0, 1]], dtype=np.float16)
            shas = [hashlib.sha256(x.encode()).hexdigest() for x in ids]
            _save_index(path, mat, ids, shas, {"model": "test", "dim": 2, "max_chars": 2000})
            loaded = DenseIndex.load(path)
            self.assertIsNotNone(loaded)
            self.assertEqual(len(loaded), 2)
            (path / "sha.json").write_text("[]", encoding="utf-8")
            self.assertIsNone(DenseIndex.load(path))


class MetricsTests(unittest.TestCase):
    def test_unanswerable_metrics_are_na_and_qrels_denominator_is_preserved(self):
        chunks = [_chunk("N1#api:0", "신청 방법 접수 기간 안내")]
        qs = [
            {"qid": "Q1", "notice_id": "N1", "kind": "answerable", "question": "신청 방법?", "chunk_ids": ["N1#api:0"]},
            {"qid": "Q2", "notice_id": "N1", "kind": "unanswerable", "question": "없는 지원 정보?", "chunk_ids": []},
        ]
        result = runner.evaluate_bm25(chunks, qs)
        self.assertEqual(result["methods"]["D0"]["answerable_questions"], 1)
        self.assertIsNone(result["per_question"]["Q2"]["D0"]["retrieval_metrics"])
        self.assertTrue(result["qrels_retention"]["original_qrels_denominator_preserved"])


if __name__ == "__main__":
    unittest.main()
