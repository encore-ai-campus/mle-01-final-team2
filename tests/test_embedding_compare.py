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


if __name__ == "__main__":
    unittest.main()
