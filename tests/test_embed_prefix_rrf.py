"""모델별 검색 접두어·RRF 설정(config/models.yaml embedding.models)과 색인 호환 검사."""
import json
from pathlib import Path

import numpy as np

from agent.rag import dense
from agent.rag.embedder import MAX_CHARS, EmbedConfig, Embedder, config_from_env
from tools import reindex_local_embed as r

FT = "blanden77/jiwongak-embeddinggemma-2-ft-nat"


def _cfg(tmp_path, **kw):
    return config_from_env({"EMBED_BASE_URL": "http://e/v1", "EMBED_DIM": "768", "RAG_INDEX_DIR": str(tmp_path), **kw})


def test_ft_model_preset(tmp_path):
    c = _cfg(tmp_path, EMBED_MODEL=FT)
    # 재색인 도구(GPU에서 만든 색인)와 같은 접두어여야 한다
    assert c.query_prefix == r.QUERY_PREFIX and c.doc_prefix == r.DOC_PREFIX
    assert (c.rrf_k, c.rrf_w_bm25, c.rrf_w_dense) == (30, 1.0, 8.0)


def test_other_model_keeps_defaults(tmp_path):
    c = _cfg(tmp_path, EMBED_MODEL="text-embedding-3-small")
    assert c.query_prefix == "" and c.doc_prefix == ""
    assert (c.rrf_k, c.rrf_w_bm25, c.rrf_w_dense) == (60, 1.0, 1.0)


def test_env_overrides_preset(tmp_path):
    c = _cfg(tmp_path, EMBED_MODEL=FT, RAG_RRF_K="45", RAG_RRF_W_DENSE="2", EMBED_QUERY_PREFIX="q: ")
    assert (c.rrf_k, c.rrf_w_dense, c.query_prefix) == (45, 2.0, "q: ")
    assert c.doc_prefix == r.DOC_PREFIX


class _Resp:
    def __init__(self, n, dim):
        self.data = [type("D", (), {"index": i, "embedding": [1.0] + [0.0] * (dim - 1)})() for i in range(n)]


def test_embedder_puts_prefix_after_truncation(tmp_path):
    e = Embedder(EmbedConfig(base_url="http://e/v1", model=FT, api_key=None, dim=4, index_dir=tmp_path))
    seen = {}

    def create(model, input, **kw):
        seen["input"] = input
        return _Resp(len(input), 4)

    e._client.embeddings.create = create
    long = "가" * (MAX_CHARS + 10)
    e.embed([long, "짧다"], prefix=r.DOC_PREFIX)
    # 재색인 도구와 같은 식: 접두어 + 본문[:MAX_CHARS]
    assert seen["input"] == [r.DOC_PREFIX + long[:MAX_CHARS], r.DOC_PREFIX + "짧다"]
    e.embed(["짧다"])
    assert seen["input"] == ["짧다"]


class _Fake:
    def __init__(self, cfg):
        self.cfg = cfg
        self.inputs = []

    def embed(self, texts, prefix=""):
        self.inputs += [prefix + t for t in texts]
        return [[float(len(t)), 1.0, 0.5] for t in texts]


def test_build_uses_doc_prefix_and_rebuilds_on_prefix_change(tmp_path):
    chunks = [{"chunk_id": "A#0", "text": "가나"}, {"chunk_id": "B#0", "text": "다라마"}]
    cfg = EmbedConfig(base_url="x", model="m", api_key=None, dim=3, index_dir=tmp_path, doc_prefix="d: ",
                      query_prefix="q: ")
    e = _Fake(cfg)
    meta = dense.build(chunks, e, tmp_path / "idx", log=lambda _: None)
    assert e.inputs == ["d: 가나", "d: 다라마"]
    assert meta["doc_prefix"] == "d: " and meta["query_prefix"] == "q: "
    # 같은 접두어면 모두 재사용
    e2 = _Fake(cfg)
    dense.build(chunks, e2, tmp_path / "idx", log=lambda _: None)
    assert e2.inputs == []
    # 접두어가 바뀌면 다시 임베딩
    cfg3 = EmbedConfig(base_url="x", model="m", api_key=None, dim=3, index_dir=tmp_path, doc_prefix="")
    e3 = _Fake(cfg3)
    dense.build(chunks, e3, tmp_path / "idx", log=lambda _: None)
    assert e3.inputs == ["가나", "다라마"]


def test_from_env_applies_rrf_and_query_prefix(tmp_path):
    from agent.rag import hybrid

    chunks = [{"chunk_id": "A#0", "notice_id": "A", "text": "청년 창업 자금"},
              {"chunk_id": "B#0", "notice_id": "B", "text": "소상공인 대출"}]
    root = Path(__file__).resolve().parents[1]
    src = tmp_path / "out"
    src.mkdir()
    v = np.eye(2, 768, dtype=np.float32)
    np.save(src / "vectors.npy", v.astype(np.float16))
    (src / "ids.json").write_text(json.dumps([c["chunk_id"] for c in chunks]), encoding="utf-8")
    (src / "sha.json").write_text(json.dumps([r.text_sha(c["text"]) for c in chunks]), encoding="utf-8")
    (src / "embed_meta.json").write_text(json.dumps({
        "model": FT, "source_model": FT, "dim": 768, "chunks": 2, "truncated": 0, "max_chars": MAX_CHARS,
        "doc_prefix": r.DOC_PREFIX, "query_prefix": r.QUERY_PREFIX, "dtype": "bf16", "max_seq": 2048,
        "device": "cpu", "embed_s": 0.1, "built_at": "2026-12-08T00:00:00+0000"}), encoding="utf-8")
    assert r.main(["install", "--src", str(src), "--index-dir", str(tmp_path), "--repo", str(root)]) == 0

    cfg = _cfg(tmp_path, EMBED_MODEL=FT)
    ret = hybrid.from_env(chunks, _BM25(), cfg)
    assert ret.dense_ready
    assert ret.status()["rrf"] == {"k": 30, "w_bm25": 1.0, "w_dense": 8.0}
    seen = []
    ret.embedder.embed = lambda texts, prefix="": seen.append(prefix + texts[0]) or [[1.0] + [0.0] * 767]
    ret._qvec("창업 자금")
    assert seen == [r.QUERY_PREFIX + "창업 자금"]

    # 문서 접두어가 색인과 다르면 Dense를 끈다
    bad = _cfg(tmp_path, EMBED_MODEL=FT, EMBED_DOC_PREFIX="other: ")
    ret2 = hybrid.from_env(chunks, _BM25(), bad)
    assert not ret2.dense_ready and ret2.last_error == "DENSE_INDEX_INCOMPATIBLE"


class _BM25:
    def search(self, *a, **k):
        return []


def test_missing_dense_runtime_config_is_reported():
    from unittest.mock import patch

    from agent.rag import hybrid

    with patch("agent.rag.embedder.config_from_env", return_value=None):
        ret = hybrid.from_env([], _BM25())

    assert not ret.dense_ready
    assert ret.status()["last_error"] == "DENSE_CONFIG_MISSING"


def test_graph_boost_stays_available_without_dense_config():
    from types import SimpleNamespace
    from unittest.mock import patch

    from agent.rag import hybrid

    graph_repo = object()
    graph = SimpleNamespace(weight=4.0, index=SimpleNamespace(source="neo4j"))
    with patch("agent.rag.embedder.config_from_env", return_value=None), \
            patch("agent.llm.router._env_map", return_value={
                "RAG_GRAPH_BOOST": "4", "RAG_GRAPH_SOURCE": "neo4j",
                "RAG_RRF_K": "30", "RAG_RRF_W_BM25": "2",
            }), \
            patch("agent.rag.graph_boost.load", return_value=graph) as load_graph:
        ret = hybrid.from_env([], _BM25(), graph_repo=graph_repo)

    load_graph.assert_called_once_with(4.0, 30, repo=graph_repo, source="neo4j")
    assert not ret.dense_ready
    assert ret.graph_boost is graph
    assert ret.status()["last_error"] == "DENSE_CONFIG_MISSING"
    assert ret.status()["rrf"] == {"k": 30, "w_bm25": 2.0, "w_dense": 1.0}
