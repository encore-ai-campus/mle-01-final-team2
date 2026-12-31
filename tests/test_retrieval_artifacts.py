"""재현 metadata 및 선택적 검색 후보 산출물 테스트."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import retrieval_eval as rv  # noqa: E402
from tools.retrieval_artifacts import candidate_rows, file_identity


class RetrievalArtifactTests(unittest.TestCase):
    def test_candidate_rows_keep_observed_scores_and_mark_missing_rerank(self):
        a = {"chunk_id": "A#1", "notice_id": "A"}
        b = {"chunk_id": "B#1", "notice_id": "B"}
        base = [(0.8, a), (0.5, b)]
        fused = [(0.7, b), (0.6, a)]
        reranked = [{"chunk": b, "score": 0.7, "rerank": 1.2}, {"chunk": a, "score": 0.6}]

        rows = candidate_rows(
            qid="Q1", graph_weight=2.0, base_hits=base, fused_hits=fused,
            final_hits=[(2.0, b), (1.0, a)], reranked_hits=reranked,
            rerank_status="fallback", evaluation_arm="2+rerank",
            search_mode="hybrid", fallback_status="none",
        )

        self.assertEqual(rows[0]["original_rank"], 1)
        self.assertEqual(rows[0]["rrf_score"], 0.8)
        self.assertEqual(rows[0]["graph_rank"], 2)
        self.assertEqual(rows[0]["graph_score"], 0.6)
        self.assertEqual(rows[0]["reranker_rank"], 2)
        self.assertIsNone(rows[0]["reranker_score"])
        self.assertEqual(rows[0]["final_rank"], 2)
        self.assertEqual(rows[0]["reranker_status"], "fallback")

    def test_missing_file_is_explicit_and_existing_file_is_hashed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = file_identity(root / "missing.jsonl", root)
            self.assertEqual(missing["status"], "missing")
            self.assertIsNone(missing["sha256"])

            target = root / "qrels.jsonl"
            target.write_text('{"qid":"Q1"}\n', encoding="utf-8")
            observed = file_identity(target, root)
            self.assertEqual(observed["status"], "observed")
            self.assertEqual(len(observed["sha256"]), 64)
            self.assertEqual(observed["path"], "qrels.jsonl")

    def test_existing_metrics_and_top_candidate_details_are_preserved(self):
        class Retriever:
            reranker = None

            def bm25(self, query):
                return [(3.0, {"notice_id": "N1"}), (1.0, {"notice_id": "N2"})]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eval_dir = root / "eval"
            qrels_dir = root / "qrels"
            eval_dir.mkdir()
            qrels_dir.mkdir()
            (eval_dir / "queries.jsonl").write_text(
                '{"qid":"Q1","query":"fixture","kind":"normal"}\n', encoding="utf-8"
            )
            (qrels_dir / "qrels.jsonl").write_text(
                '{"qid":"Q1","notice_id":"N1","rel":2}\n', encoding="utf-8"
            )
            with patch.object(rv, "ROOT", root), patch.object(rv, "OUT", eval_dir), \
                    patch.object(rv, "qrels_dir", return_value=qrels_dir), \
                    patch.object(rv, "index_dir", return_value=root / "missing-index"):
                report, cases = rv.evaluate(Retriever(), methods=["bm25"])

        self.assertEqual(report["methods"]["bm25"]["recall@5"], 1.0)
        self.assertEqual(report["methods"]["bm25"]["p@5"], 0.2)
        self.assertEqual(cases[0]["top10"], ["N1", "N2"])
        self.assertEqual(cases[0]["top10_candidates"][0],
                         {"notice_id": "N1", "rank": 1, "score": 3.0})
        self.assertEqual(report["run_metadata"]["qrels"]["status"], "observed")
        self.assertEqual(cases[0]["fallback_status"], "unobserved")


if __name__ == "__main__":
    unittest.main()
