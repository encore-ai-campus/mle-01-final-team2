"""tools/reindex_local_embed.py가 운영 색인(agent/rag)과 같은 해시·폴더 이름·파일 형식을 쓰는지."""
import json
from pathlib import Path

import numpy as np

from agent.rag import dense
from agent.rag.embedder import MAX_CHARS, EmbedConfig
from tools import reindex_local_embed as r


def test_constants_match_runtime():
    assert r.MAX_CHARS == MAX_CHARS


def test_sha_matches_dense():
    for t in ["짧은 본문", "가" * (MAX_CHARS + 50), "줄 구분자 포함"]:
        assert r.text_sha(t) == dense.sha(t)


def test_index_name_matches_embed_config(tmp_path):
    cfg = EmbedConfig(base_url="http://x", model=r.DEFAULT_MODEL, api_key=None, dim=768, index_dir=tmp_path)
    assert r.index_name(r.DEFAULT_MODEL, 768) == cfg.index_name


def test_install_builds_loadable_index(tmp_path: Path):
    src = tmp_path / "out"
    src.mkdir()
    rng = np.random.default_rng(0)
    v = rng.normal(size=(3, 8)).astype(np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    np.save(src / "vectors.npy", v.astype(np.float16))
    ids = ["N1#a:0", "N1#b:0", "N2#a:0"]
    (src / "ids.json").write_text(json.dumps(ids), encoding="utf-8")
    (src / "sha.json").write_text(json.dumps([r.text_sha(i) for i in ids]), encoding="utf-8")
    meta = {"model": "org/m", "source_model": "org/m", "dim": 8, "chunks": 3, "truncated": 0, "max_chars": MAX_CHARS,
            "doc_prefix": r.DOC_PREFIX, "query_prefix": r.QUERY_PREFIX, "dtype": "bf16", "max_seq": 2048,
            "device": "cpu", "embed_s": 0.1, "built_at": "2026-12-08T00:00:00+0000"}
    (src / "embed_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    assert r.main(["install", "--src", str(src), "--index-dir", str(tmp_path / "index"), "--repo", str(root)]) == 0
    idx = dense.DenseIndex.load(tmp_path / "index" / "dense_org_m_8")
    assert idx is not None and len(idx) == 3
    # 같은 폴더에 다시 설치하면 덮어쓰지 않는다
    assert r.main(["install", "--src", str(src), "--index-dir", str(tmp_path / "index"), "--repo", str(root)]) == 2
