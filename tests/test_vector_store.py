"""Supabase(pgvector) 벡터 저장소: 올리기(바뀐 것만·빠진 것 지우기)·내려받기(이진 해독)·시작 시 대체 동작."""
import base64
import re
import struct

import numpy as np
import pytest

from agent.rag import dense, hybrid
from agent.rag import vector_store as vs
from agent.rag.embedder import MAX_CHARS, EmbedConfig


def _send(v: np.ndarray) -> str:
    """pgvector halfvec_send와 같은 이진을 만든다(실제 DB 출력 000300003c00c0003800 = [1,-2,0.5]로 확인)."""
    v = v.astype(np.float16)
    return base64.b64encode(struct.pack(">hh", len(v), 0) + v.astype(">f2").tobytes()).decode()


class FakeRest:
    """dense_index_sets·dense_vectors·dense_vectors_page만 흉내 낸다."""

    def __init__(self):
        self.sets, self.vecs, self.upserts, self.max_rows = {}, {}, 0, 10**9
        self.reads = []  # 벡터 표를 읽은 방식(listing·picked·page)

    def select_all(self, table, params):
        model = params["model"].removeprefix("eq.")
        if table == vs.SETS:
            return [dict(self.sets[model])] if model in self.sets else []
        assert params["order"] == "chunk_id.asc"  # 정렬 없이 나눠 읽으면 행이 빠진다
        rows = sorted((c, r) for (m, c), r in self.vecs.items() if m == model)
        if "chunk_id" not in params:
            self.reads.append("listing")
            return [{"chunk_id": c, "sha": r["sha"]} for c, r in rows]
        ids = set(re.findall(r'"([^"]*)"', params["chunk_id"]))
        self.reads.append(("picked", sorted(ids)))
        return [{"chunk_id": c, "sha": r["sha"], "embedding": vs._vec_text(r["vec"])} for c, r in rows if c in ids]

    def upsert(self, table, rows, on_conflict):
        if table == vs.SETS:
            for r in rows:
                self.sets[r["model"]] = r
            return
        for r in rows:
            assert r["model"] in self.sets  # 외래 키
            vals = np.array([float(x) for x in r["embedding"].strip("[]").split(",")], dtype=np.float16)
            self.vecs[(r["model"], r["chunk_id"])] = {"sha": r["sha"], "vec": vals}
            self.upserts += 1

    def delete(self, table, params):
        model = params["model"].removeprefix("eq.")
        ids = set(re.findall(r'"([^"]*)"', params["chunk_id"])) if "chunk_id" in params else None
        self.vecs = {k: v for k, v in self.vecs.items() if not (k[0] == model and (ids is None or k[1] in ids))}

    def rpc(self, fn, args):
        self.reads.append("page")
        rows = sorted((c, r) for (m, c), r in self.vecs.items() if m == args["p_model"] and c > args["p_after"])
        cap = min(args["p_limit"], self.max_rows)  # PostgREST max-rows가 함수 결과도 자른다
        return [{"chunk_id": c, "sha": r["sha"], "vec": _send(r["vec"])} for c, r in rows[:cap]]


def _cfg(tmp_path, model="m", dim=4):
    return EmbedConfig(base_url="http://e/v1", model=model, api_key=None, dim=dim, index_dir=tmp_path / "idx")


def _write(cfg, ids, texts, seed=0):
    rng = np.random.default_rng(seed)
    m = rng.normal(size=(len(ids), cfg.dim)).astype(np.float32)
    m /= np.linalg.norm(m, axis=1, keepdims=True)
    meta = {"model": cfg.model, "dim": cfg.dim, "chunks": len(ids), "max_chars": MAX_CHARS, "doc_prefix": "", "built_at": "t"}
    dense._save_index(cfg.index_path, m.astype(np.float16), ids, [dense.sha(t) for t in texts], meta)
    return m.astype(np.float16)


def test_decode_matches_pgvector_bytes():
    assert vs._decode(base64.b64encode(bytes.fromhex("000300003c00c0003800")).decode()).tolist() == [1.0, -2.0, 0.5]
    with pytest.raises(vs.VectorStoreError):
        vs._decode(base64.b64encode(bytes.fromhex("00030000")).decode())


def test_vec_text_round_trips_float16_exactly():
    v = np.random.default_rng(1).normal(size=768).astype(np.float16)
    back = np.array([float(x) for x in vs._vec_text(v).strip("[]").split(",")], dtype=np.float32).astype(np.float16)
    assert np.array_equal(back, v)


def test_push_uploads_only_changed_and_removes_stale(tmp_path):
    cfg, rest = _cfg(tmp_path), FakeRest()
    _write(cfg, ["a", "b", "c"], ["A", "B", "C"])
    assert vs.push(cfg, rest, say=lambda _: None) == {"model": "m", "dim": 4, "chunks": 3, "uploaded": 3, "deleted": 0, "unchanged": 0}
    # b 본문이 바뀌고 c가 빠지고 d가 들어왔다
    _write(cfg, ["a", "b", "d"], ["A", "B2", "D"], seed=0)
    out = vs.push(cfg, rest, say=lambda _: None)
    assert (out["uploaded"], out["deleted"], out["unchanged"]) == (2, 1, 1)
    assert sorted(c for _, c in rest.vecs) == ["a", "b", "d"]
    assert rest.sets["m"]["chunks"] == 3 and "file_hashes" not in rest.sets["m"]["meta"]


def test_push_drops_old_vectors_when_dim_changes(tmp_path):
    rest = FakeRest()
    _write(_cfg(tmp_path, dim=4), ["a", "b"], ["A", "B"])
    vs.push(_cfg(tmp_path, dim=4), rest, say=lambda _: None)
    cfg8 = _cfg(tmp_path / "x", dim=8)
    _write(cfg8, ["a"], ["A"])
    # 같은 모델 이름, 다른 차원 → 옛 벡터를 지우고 다시 올린다
    cfg8 = EmbedConfig(**{**cfg8.__dict__, "model": "m"})
    out = vs.push(cfg8, rest, say=lambda _: None)
    assert out["uploaded"] == 1 and len(rest.vecs) == 1 and rest.sets["m"]["dim"] == 8


def test_pull_rebuilds_identical_index_across_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(vs, "PULL_PAGE", 2)
    cfg, rest = _cfg(tmp_path), FakeRest()
    ids, texts = ["a", "b", "c", "d", "e"], list("ABCDE")
    mat = _write(cfg, ids, texts)
    vs.push(cfg, rest, say=lambda _: None)
    new = vs.pull(_cfg(tmp_path / "empty"), rest, tmp_path / "cache")  # 파일 색인이 없는 서버
    got = dense.DenseIndex.load(new.index_path)
    assert got is not None and got.ids == ids
    assert np.array_equal(got.vectors.astype(np.float16), mat)
    assert got.meta["source"] == "supabase" and got.meta["model"] == "m"
    assert vs._verify(cfg, rest)["identical"] is True


def test_pull_reads_all_when_server_caps_rows(tmp_path):
    cfg, rest = _cfg(tmp_path), FakeRest()
    rest.max_rows = 2  # 요청한 쪽 크기(PULL_PAGE)보다 서버 상한이 작다
    ids = [f"c{i}" for i in range(7)]
    _write(cfg, ids, ids)
    vs.push(cfg, rest, say=lambda _: None)
    assert vs._verify(cfg, rest)["identical"] is True


def test_pull_downloads_nothing_when_file_index_matches(tmp_path):
    cfg, rest = _cfg(tmp_path), FakeRest()
    _write(cfg, ["a", "b", "c"], ["A", "B", "C"])
    vs.push(cfg, rest, say=lambda _: None)
    rest.reads.clear()
    assert vs.pull(cfg, rest, tmp_path / "cache") is cfg
    assert rest.reads == [] and not (tmp_path / "cache").exists()
    # 바뀐 것이 없으면 올리기도 목록조차 읽지 않는다
    assert vs.push(cfg, rest, say=lambda _: None)["unchanged"] == 3 and rest.reads == [] and rest.upserts == 3


def test_pull_downloads_only_changed_vectors(tmp_path):
    ids = [f"c{i:02}" for i in range(20)]
    old, new, rest = _cfg(tmp_path / "old"), _cfg(tmp_path / "new"), FakeRest()
    _write(old, [*ids[:-1], "gone"], [*ids[:-1], "gone"])
    mat = _write(new, ids, ["changed", *ids[1:]])  # c00 본문이 바뀌고 c19가 새로 들어오고 gone은 빠졌다
    vs.push(new, rest, say=lambda _: None)
    rest.reads.clear()
    got = dense.DenseIndex.load(vs.pull(old, rest, tmp_path / "cache").index_path)
    assert rest.reads == ["listing", ("picked", ["c00", "c19"])]
    assert got.ids == ids and np.array_equal(got.vectors.astype(np.float16), mat)


def test_pull_downloads_all_when_most_changed(tmp_path):
    old, new, rest = _cfg(tmp_path / "old"), _cfg(tmp_path / "new"), FakeRest()
    _write(old, ["a", "b", "c"], ["A", "B", "C"])
    mat = _write(new, ["a", "b", "c"], ["A2", "B2", "C"], seed=1)
    vs.push(new, rest, say=lambda _: None)
    got = dense.DenseIndex.load(vs.pull(old, rest, tmp_path / "cache").index_path)
    assert "page" in rest.reads and np.array_equal(got.vectors.astype(np.float16), mat)


def test_interrupted_push_leaves_no_fingerprint(tmp_path, monkeypatch):
    cfg, rest = _cfg(tmp_path), FakeRest()
    _write(cfg, ["a", "b"], ["A", "B"])
    vs.push(cfg, rest, say=lambda _: None)
    _write(cfg, ["a", "b", "c"], ["A", "B", "C"])

    def boom(*a, **k):
        raise vs.VectorStoreError("down")

    with monkeypatch.context() as m:
        m.setattr(vs, "_shas", boom)
        with pytest.raises(vs.VectorStoreError):
            vs.push(cfg, rest, say=lambda _: None)
    assert "fingerprint" not in rest.sets["m"]["meta"]
    assert vs.push(cfg, rest, say=lambda _: None)["uploaded"] == 1  # 다시 돌리면 빠진 것만 올린다


def test_select_all_sends_order_on_every_page(monkeypatch):
    monkeypatch.setattr(vs, "READ_PAGE", 2)
    seen = []

    class Resp:
        status_code = 200

        def __init__(self, rows):
            self.rows = rows

        def json(self):
            return self.rows

    class Client:
        def get(self, url, params, headers):
            seen.append((params["order"], headers["Range"]))
            return Resp([{"chunk_id": "x", "sha": "s"}] * (2 if len(seen) == 1 else 1))

    vs._shas("m", vs.Rest("https://x.invalid", "k", client=Client()))
    assert seen == [("chunk_id.asc", "0-1"), ("chunk_id.asc", "2-3")]


def test_pull_missing_model_fails(tmp_path):
    with pytest.raises(vs.VectorStoreError):
        vs.pull(_cfg(tmp_path), FakeRest(), tmp_path / "cache")


def test_pull_to_cache_falls_back_without_keys(tmp_path):
    assert vs.pull_to_cache(_cfg(tmp_path), env={}) is None


def test_from_env_uses_supabase_then_falls_back_to_file(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    chunks = [{"chunk_id": c, "notice_id": "n", "text": t} for c, t in zip("ab", "AB", strict=True)]
    _write(cfg, ["a", "b"], ["A", "B"])
    monkeypatch.setattr(hybrid, "Embedder", lambda c: object())
    monkeypatch.setenv("VECTOR_STORE", "supabase")

    rest = FakeRest()
    vs.push(cfg, rest, say=lambda _: None)
    monkeypatch.setattr(vs.Rest, "from_env", classmethod(lambda cls, env=None: rest))
    r = hybrid.from_env(chunks, None, cfg)
    assert r.status()["source"] == "supabase" and r.status()["dense"] is True

    # 저장소 장애 → 서버 파일 색인
    def boom(*a, **k):
        raise vs.VectorStoreError("down")

    monkeypatch.setattr(rest, "select_all", boom)
    r = hybrid.from_env(chunks, None, cfg)
    assert r.status()["source"] == "file" and r.status()["dense"] is True
