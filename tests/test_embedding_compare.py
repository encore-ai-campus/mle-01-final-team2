"""임베딩 비교 도구(tools/embedding_compare.py) 배선 시험. 실제 모델·API 없이 가짜 임베더만 쓴다.

실행: python -m unittest tests.test_embedding_compare -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import embedding_compare as ec  # noqa: E402


class FakeEmbedder:
    """글자에 따라 정해지는 벡터. 받은 입력(접두어 포함)을 기록한다."""

    def __init__(self, key="e5-small", dim=8):
        self.key, self.spec, self.dim = key, ec.MODELS[key], dim
        self.seen: list[tuple[str, str]] = []
        self.usage_tokens = 0

    def _vec(self, t: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for ch in t:
            v[ord(ch) % self.dim] += 1.0
        return v / (np.linalg.norm(v) or 1.0)

    def encode(self, texts, kind, batch=32):
        pre = self.spec["query_prefix"] if kind == "query" else self.spec["doc_prefix"]
        out = ec.with_prefix(texts, pre)
        self.seen += [(kind, t) for t in out]
        self.usage_tokens += sum(len(t) for t in out)
        return np.vstack([self._vec(t) for t in out])

    def token_lengths(self, texts, kind):
        pre = self.spec["query_prefix"] if kind == "query" else self.spec["doc_prefix"]
        return [len(t) for t in ec.with_prefix(texts, pre)]


class PrefixTest(unittest.TestCase):
    def test_e5_prefixes(self):
        self.assertEqual(ec.MODELS["e5-large"]["query_prefix"], "query: ")
        self.assertEqual(ec.MODELS["e5-large"]["doc_prefix"], "passage: ")
        self.assertEqual(ec.with_prefix(["가", "나"], "query: "), ["query: 가", "query: 나"])

    def test_embeddinggemma2_spec(self):
        """모델 카드의 검색용 접두어, 텍스트 탑만 올리기, fp16 금지(bf16)."""
        g = ec.MODELS["embeddinggemma-2"]
        self.assertEqual((g["query_prefix"], g["doc_prefix"]), ("task: search result | query: ", "title: none | text: "))
        self.assertEqual(g["config_kwargs"], {"vision_config": None, "audio_config": None})
        self.assertEqual(g["gpu_dtype"], "bfloat16")
        self.assertEqual(g["license"], "Apache-2.0")

    def test_finetuned_gemma_is_local_folder_with_same_prefixes(self):
        g, f = ec.MODELS["embeddinggemma-2"], ec.MODELS["embeddinggemma-2-ft"]
        self.assertTrue(f["local"])
        self.assertEqual((f["query_prefix"], f["doc_prefix"], f["gpu_dtype"]), (g["query_prefix"], g["doc_prefix"], g["gpu_dtype"]))
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(ec.model_dir({"local": True, "model_id": d}))
            (Path(d) / "modules.json").write_text("[]")
            self.assertEqual(ec.model_dir({"local": True, "model_id": d}), Path(d))

    def test_no_prefix_for_others(self):
        for k in ("kure-v1", "bge-m3", "openai-3-small"):
            self.assertEqual(ec.MODELS[k]["query_prefix"] + ec.MODELS[k]["doc_prefix"], "")
        self.assertEqual(ec.with_prefix(["가"], ""), ["가"])

    def test_embed_model_applies_doc_and_query_prefix(self):
        corpus = [{"chunk_id": "n1#a:0", "notice_id": "n1", "text": "창업 지원"}, {"chunk_id": "n2#a:0", "notice_id": "n2", "text": "수출"}]
        queries = [{"qid": "Q01", "query": "창업", "kind": "normal"}]
        emb = FakeEmbedder("e5-small")
        with tempfile.TemporaryDirectory() as d:
            meta = ec.embed_model("e5-small", emb, corpus, queries, Path(d))
            self.assertTrue(all(t.startswith("passage: ") for k, t in emb.seen if k == "doc"))
            self.assertTrue(all(t.startswith("query: ") for k, t in emb.seen if k == "query"))
            vecs = np.load(Path(d) / "e5-small" / "vectors.npy")
            self.assertEqual(vecs.shape, (2, 8))
            self.assertEqual(json.loads((Path(d) / "e5-small" / "qids.json").read_text()), ["Q01"])
            self.assertEqual(meta["chunks"], 2)
            self.assertEqual(meta["doc_tokens"]["max_tokens"], 512)
            self.assertEqual(meta["query_latency"]["default"]["n"], 1)


class MetricTest(unittest.TestCase):
    def test_mrr_skips_unjudged(self):
        qrel = {"a": 0, "b": 2, "c": None}
        self.assertEqual(ec.mrr(["x", "a", "c", "b"], qrel), 0.5)  # x·c는 판정 없음 → a, b 순
        self.assertEqual(ec.mrr(["a"], qrel), 0.0)
        self.assertIsNone(ec.mrr(["a"], {"a": 0}))

    def test_paired_diff(self):
        r = ec.paired_diff({"q1": 1.0, "q2": 0.5, "q3": None}, {"q1": 0.5, "q2": 0.5, "q3": 1.0})
        self.assertEqual((r["n"], r["wins"], r["ties"], r["losses"]), (2, 1, 1, 0))
        self.assertEqual(r["mean"], 0.25)
        self.assertLessEqual(r["ci95"][0], r["ci95"][1])
        self.assertIsNone(ec.paired_diff({}, {}))

    def test_token_stats_truncation(self):
        s = ec.token_stats([10, 600, 520, 100], 512)
        self.assertEqual(s["truncated"], 2)
        self.assertEqual(s["max"], 600)
        self.assertIsNone(ec.token_stats(None, 512))

    def test_text_sha_matches_dense(self):
        from agent.rag.dense import sha
        t = "가" * 2500
        self.assertEqual(ec.text_sha(t), sha(t))


class HeadSubsetTest(unittest.TestCase):
    def test_one_head_chunk_per_notice(self):
        corpus = [{"chunk_id": "n1#eligibility_api:0", "notice_id": "n1", "text": "a"},
                  {"chunk_id": "n1#title_summary:0", "notice_id": "n1", "text": "b"},
                  {"chunk_id": "n2#apply_method:1", "notice_id": "n2", "text": "c"},
                  {"chunk_id": "n2#apply_method:0", "notice_id": "n2", "text": "d"},
                  {"chunk_id": "n3#title_body:0", "notice_id": "n3", "text": "e"}]
        got = {c["notice_id"]: c["chunk_id"] for c in ec.head_chunks(corpus)}
        self.assertEqual(got, {"n1": "n1#title_summary:0", "n2": "n2#apply_method:0", "n3": "n3#title_body:0"})


class CacheTest(unittest.TestCase):
    def test_hf_snapshot_needs_modules_and_weights(self):
        with tempfile.TemporaryDirectory() as d:
            hub = Path(d)
            self.assertIsNone(ec.hf_snapshot("org/m", hub))
            snap = hub / "models--org--m" / "snapshots" / "abc"
            snap.mkdir(parents=True)
            (snap / "modules.json").write_text("[]")
            self.assertIsNone(ec.hf_snapshot("org/m", hub))  # 가중치 없음
            (snap / "model.safetensors").write_bytes(b"0" * 10)
            self.assertEqual(ec.hf_snapshot("org/m", hub), snap)

    def test_unavailable_model_says_download_needed(self):
        with tempfile.TemporaryDirectory() as d:
            av = ec.availability("e5-large", Path(d))
            self.assertFalse(av["available"])
            self.assertIn("다운로드 승인 필요", av["note"])
            self.assertTrue(ec.availability("openai-3-small", Path(d))["available"])

    def test_reuse_openai_vectors_by_id_and_sha(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            np.save(p / "vectors.npy", np.eye(2, dtype=np.float16))
            (p / "ids.json").write_text(json.dumps(["c1", "c2"]))
            (p / "sha.json").write_text(json.dumps([ec.text_sha("가"), ec.text_sha("old")]))
            got = ec.reuse_openai_vectors(p, ["c1", "c2", "c3"], [ec.text_sha("가"), ec.text_sha("new"), ec.text_sha("x")])
            self.assertEqual(list(got), [0])  # c2는 내용이 바뀌어 다시 임베딩, c3는 없음


class AugmentPoolTest(unittest.TestCase):
    def test_unjudged_pairs_merge_models_and_skip_known(self):
        rankings = {"kure-v1": {"dense": {"Q01": ["n1", "n2", "n3"]}, "hybrid_rrf": {"Q01": ["n4", "n1"]}},
                    "bge-m3": {"dense": {"Q01": ["n2", "n9"]}, "hybrid_rrf": {}}}
        rows = ec.unjudged_pairs(rankings, {("Q01", "n1")}, k_dense=2, k_hybrid=1)
        got = {r["notice_id"]: r["found_by"] for r in rows}
        self.assertEqual(got, {"n2": ["kure-v1", "bge-m3"], "n4": ["kure-v1"], "n9": ["bge-m3"]})  # n1은 이미 판정, n3은 상위 2 밖
        n2 = next(r for r in rows if r["notice_id"] == "n2")
        self.assertEqual((n2["rank_kure-v1_dense"], n2["rank_bge-m3_dense"]), (2, 1))


class MlflowRunsTest(unittest.TestCase):
    def test_runs_per_model_and_method(self):
        m = {"dense": {"normal_queries": 40, "ndcg@10": 0.6, "recall@5": 0.2, "mrr": 0.9, "recall@5_strict": 0.3, "unjudged@10": 0.09,
                       "ndcg@10_diff_vs_openai": {"mean": 0.1, "ci95": [0.05, 0.15], "wins": 30, "losses": 8}}}
        m["hybrid_rrf"] = dict(m["dense"])
        res = {"measured_at": "2026-12-06", "qrels": "data/eval/retrieval/v1_2_embed/qrels.jsonl",
               "models": {"kure-v1": {"model_id": "nlpai-lab/KURE-v1", "license": "MIT", "retrieval": m,
                                      "meta": {"dim": 1024, "device": "cuda", "query_latency": {"default": {"median_ms": 15.0, "p95_ms": 21.4}}}},
                          "e5-large": {"model_id": "x", "license": "MIT", "retrieval": None, "meta": None}}}
        runs = ec.mlflow_runs(res)
        self.assertEqual([r["name"] for r in runs], ["kure-v1-dense", "kure-v1-hybrid_rrf"])
        self.assertEqual(runs[0]["metrics"]["ndcg_at_10"], 0.6)
        self.assertEqual(runs[0]["metrics"]["ndcg_diff_ci_low"], 0.05)
        self.assertEqual(runs[0]["params"]["qrels"], "v1_2_embed")
        self.assertEqual(runs[0]["tags"]["baseline_role"], "candidate")


class QueryVecsTest(unittest.TestCase):
    def test_hybrid_uses_precomputed_query_vectors(self):
        from agent.rag.dense import DenseIndex
        from agent.rag.hybrid import HybridRetriever

        chunks = [{"chunk_id": "n1#a:0", "notice_id": "n1", "text": "창업"}, {"chunk_id": "n2#a:0", "notice_id": "n2", "text": "수출"}]

        class NoBM25:
            def search(self, q, allowed, top=50):
                return []

        dense = DenseIndex(["n1#a:0", "n2#a:0"], np.eye(2, dtype=np.float16))
        hy = HybridRetriever(chunks, NoBM25(), dense, ec.QueryVecs(["질의"], np.array([[0.0, 1.0]], dtype=np.float32)))
        hits = hy.search("질의", {"n1", "n2"}, top=2)
        self.assertEqual(hits[0][1]["notice_id"], "n2")


class SentenceQueriesTest(unittest.TestCase):
    def test_sentence_queries_are_unique_normal_rows(self):
        from retrieval_queries_sentence import as_rows
        rows = as_rows()
        self.assertEqual(len(rows), 60)
        self.assertEqual(len({r["qid"] for r in rows}), 60)
        self.assertTrue(all(r["qid"].startswith("S") and r["kind"] == "normal" and r["query"] for r in rows))

    def test_embed_queries_needs_doc_vectors_and_writes_qvecs(self):
        emb = FakeEmbedder()
        qs = [{"qid": "q1", "query": "가"}, {"qid": "S01", "query": "나다"}]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            with self.assertRaises(FileNotFoundError):
                ec.embed_queries("e5-small", emb, qs, out)
            (out / "e5-small").mkdir()
            np.save(out / "e5-small" / "vectors.npy", np.zeros((1, 8), dtype=np.float32))
            r = ec.embed_queries("e5-small", emb, qs, out)
            self.assertEqual(r["queries"], 2)
            self.assertEqual(np.load(out / "e5-small" / "qvecs.npy").shape, (2, 8))
            self.assertEqual(json.loads((out / "e5-small" / "qids.json").read_text(encoding="utf-8")), ["q1", "S01"])


class RrfCvTest(unittest.TestCase):
    def _rows(self):
        c = lambda i: {"chunk_id": f"c{i}", "notice_id": f"n{i}"}  # noqa: E731
        # c1: BM25 1위만, c2: dense 1위만, c3: 둘 다 2위
        return [{"chunk": c(1), "rank_bm25": 1, "rank_dense": None}, {"chunk": c(3), "rank_bm25": 2, "rank_dense": 2},
                {"chunk": c(2), "rank_bm25": None, "rank_dense": 1}]

    def test_rrf_rerank_matches_service_formula_and_weights(self):
        order = [ch["chunk_id"] for _, ch in ec.rrf_rerank(self._rows(), 60, 1.0, 1.0)]
        self.assertEqual(order, ["c3", "c1", "c2"])  # 둘 다 잡힌 청크가 1위, 동점(c1·c2)은 BM25 쪽이 먼저
        order = [ch["chunk_id"] for _, ch in ec.rrf_rerank(self._rows(), 60, 0.0, 1.0)]
        self.assertEqual(order[0], "c2")  # dense만
        self.assertEqual([ch["chunk_id"] for _, ch in ec.rrf_rerank(self._rows(), 60, 1.0, 8.0)][:2], ["c3", "c2"])

    def test_configs_include_baseline_and_dense_only_once(self):
        names = [c["name"] for c in ec.rrf_configs()]
        self.assertIn("k60_d1", names)
        self.assertEqual(names.count("dense_only"), 1)
        self.assertEqual(len(names), len(set(names)))

    def test_cv_select_picks_config_better_on_train_and_scores_every_query(self):
        groups = {f"Q{i}": "keyword" for i in range(10)} | {f"S{i}": "sentence" for i in range(10)}
        scores = {"a": {q: 0.5 for q in groups}, "b": {q: 0.7 for q in groups}}
        r = ec.cv_select(scores, groups, folds=5, repeats=3)
        self.assertEqual(r["queries"], 20)
        self.assertEqual(r["picks"], {"b": 15})
        self.assertAlmostEqual(r["cv_ndcg@10"], 0.7)


if __name__ == "__main__":
    unittest.main()
