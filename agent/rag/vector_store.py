"""청크 벡터를 Supabase(pgvector)에 두고 주고받는다(사용자 결정 2026-12-11, 팀 검토 전).

- push: 서버 파일 색인(build_index 결과)을 dense_vectors 표에 맞춘다. 내용 해시(sha)가 같은 청크는 건너뛰고,
  색인에서 빠진 청크는 지운다. 표: supabase/migrations/20261211000000_dense_vectors.sql
- pull: API가 시작할 때(VECTOR_STORE=supabase) 지금 모델의 벡터를 모두 내려받아, 쓰기 가능한 캐시 폴더에
  파일 색인 모양으로 쓴다. 그 뒤 검증·검색은 파일 색인과 똑같다. 실패하면 서버 파일 색인을 쓴다(hybrid.from_env).
- 키는 SUPABASE_URL·SUPABASE_SECRET_KEY(서비스 키). 키·주소는 로그·오류에 남기지 않는다.

    python -m agent.rag.vector_store push     # 파일 색인 → Supabase
    python -m agent.rag.vector_store verify   # Supabase에서 내려받아 파일 색인과 같은지 비교
"""
from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from .dense import _load_snapshot, _save_index
from .embedder import EmbedConfig

log = logging.getLogger(__name__)

SETS = "dense_index_sets"
VECTORS = "dense_vectors"
PAGE_FN = "dense_vectors_page"
PUSH_BATCH = 200
PULL_PAGE = 1000  # PostgREST max-rows(기본 1000)가 함수 결과도 자른다
READ_PAGE = 1000


class VectorStoreError(RuntimeError):
    """Supabase 벡터 저장소 호출·검증 실패(키·주소는 담지 않는다)."""


class Rest:
    """PostgREST 최소 클라이언트(서비스 키). api/repositories/supabase_rest.py와 같은 규칙, agent가 api에 기대지 않게 따로 둔다."""

    def __init__(self, url: str, key: str, client: Any = None, timeout: float = 120):
        if client is None:
            import httpx

            client = httpx.Client(timeout=timeout)
        self._c = client
        self._base = re.sub(r"/(rest|auth)/v1/?$", "", url.strip()).rstrip("/") + "/rest/v1/"
        self._h = {"apikey": key, "Authorization": f"Bearer {key}"}

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Rest | None:
        env = os.environ if env is None else env
        url, key = (env.get("SUPABASE_URL") or "").strip(), (env.get("SUPABASE_SECRET_KEY") or "").strip()
        return cls(url, key) if url and key else None

    def _check(self, r, what: str):
        if r.status_code >= 300:
            code = None
            try:
                code = (r.json() or {}).get("code")
            except ValueError:
                pass
            raise VectorStoreError(f"{what}: HTTP {r.status_code} {code or ''}".strip())
        return r

    def select_all(self, table: str, params: Mapping[str, str]) -> list[dict]:
        out: list[dict] = []
        start = 0
        while True:
            end = start + READ_PAGE - 1
            r = self._check(self._c.get(self._base + table, params=dict(params),
                                        headers={**self._h, "Range": f"{start}-{end}"}), table)
            rows = r.json()
            out.extend(rows)
            if len(rows) < READ_PAGE:
                return out
            start = end + 1

    def upsert(self, table: str, rows: list[dict], on_conflict: str) -> None:
        if rows:
            h = {**self._h, "Prefer": "resolution=merge-duplicates,return=minimal"}
            self._check(self._c.post(self._base + table, params={"on_conflict": on_conflict}, json=rows, headers=h), table)

    def delete(self, table: str, params: Mapping[str, str]) -> None:
        if not params:
            raise ValueError("delete needs filters")
        self._check(self._c.delete(self._base + table, params=dict(params),
                                   headers={**self._h, "Prefer": "return=minimal"}), table)

    def rpc(self, fn: str, args: dict) -> list[dict]:
        return self._check(self._c.post(self._base + "rpc/" + fn, json=args, headers=self._h), fn).json()


def _vec_text(row: np.ndarray) -> str:
    # float16 값은 float32·float64로 정확히 표현되므로 repr로 쓰면 halfvec에 같은 값이 들어간다
    return "[" + ",".join(repr(float(x)) for x in row.astype(np.float16)) + "]"


def _decode(vec_b64: str) -> np.ndarray:
    """halfvec_send 이진: int16 차원, int16 예약, float16 × 차원(빅엔디언)."""
    b = base64.b64decode(vec_b64)
    dim = int.from_bytes(b[:2], "big")
    if len(b) != 4 + 2 * dim:
        raise VectorStoreError("BAD_VECTOR_BYTES")
    return np.frombuffer(b, dtype=">f2", offset=4, count=dim).astype(np.float16)


def _in(values: list[str]) -> str:
    return "in.(" + ",".join('"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values) + ")"


def push(cfg: EmbedConfig, rest: Rest, say: Callable[[str], None] = print) -> dict:
    """파일 색인을 Supabase에 맞춘다. 바뀐 청크만 올리고 빠진 청크는 지운다."""
    snap = _load_snapshot(cfg.index_path, require_sha=True)
    if snap is None:
        raise VectorStoreError("FILE_INDEX_UNAVAILABLE")
    ids, vecs, meta, shas = snap
    model = meta.get("model") or cfg.model
    dim = int(vecs.shape[1])
    set_row = {
        "model": model, "dim": dim, "doc_prefix": meta.get("doc_prefix", ""), "max_chars": int(meta.get("max_chars") or 0),
        "built_at": meta.get("built_at"), "meta": {k: v for k, v in meta.items() if k != "file_hashes"},
        "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    # 차원이 바뀐 모델(같은 이름)은 옛 벡터를 모두 지운다
    old = rest.select_all(SETS, {"select": "dim", "model": f"eq.{model}"})
    if old and int(old[0]["dim"]) != dim:
        rest.delete(VECTORS, {"model": f"eq.{model}"})
    rest.upsert(SETS, [{**set_row, "chunks": len(ids)}], "model")

    existing = {r["chunk_id"]: r["sha"] for r in rest.select_all(VECTORS, {"select": "chunk_id,sha", "model": f"eq.{model}"})}
    todo = [i for i, (cid, s) in enumerate(zip(ids, shas, strict=True)) if existing.get(cid) != s]
    for n in range(0, len(todo), PUSH_BATCH):
        part = todo[n:n + PUSH_BATCH]
        rest.upsert(VECTORS, [{"model": model, "chunk_id": ids[i], "sha": shas[i], "embedding": _vec_text(vecs[i]),
                               "updated_at": set_row["updated_at"]} for i in part], "model,chunk_id")
        say(f"  올림 {min(n + PUSH_BATCH, len(todo))}/{len(todo)}")
    stale = sorted(set(existing) - set(ids))
    for n in range(0, len(stale), 100):
        rest.delete(VECTORS, {"model": f"eq.{model}", "chunk_id": _in(stale[n:n + 100])})
    return {"model": model, "dim": dim, "chunks": len(ids), "uploaded": len(todo), "deleted": len(stale),
            "unchanged": len(ids) - len(todo)}


def fetch(model: str, rest: Rest) -> tuple[list[str], np.ndarray, dict, list[str]]:
    """Supabase에서 모델의 벡터를 모두 읽는다: (ids, float16 행렬, meta, shas)."""
    sets = rest.select_all(SETS, {"select": "*", "model": f"eq.{model}"})
    if not sets:
        raise VectorStoreError("NO_INDEX_SET")
    s = sets[0]
    ids: list[str] = []
    shas: list[str] = []
    rows: list[np.ndarray] = []
    after = ""
    while True:
        page = rest.rpc(PAGE_FN, {"p_model": model, "p_after": after, "p_limit": PULL_PAGE})
        for r in page:
            v = _decode(r["vec"])
            if v.shape[0] != int(s["dim"]):
                raise VectorStoreError("DIM_MISMATCH")
            ids.append(r["chunk_id"])
            shas.append(r["sha"])
            rows.append(v)
        # 서버 상한(max-rows)이 PULL_PAGE보다 작아도 빠지지 않게, 빈 쪽이 올 때까지 읽는다
        if not page:
            break
        after = page[-1]["chunk_id"]
    if not ids:
        raise VectorStoreError("NO_VECTORS")
    meta = {**(s.get("meta") or {}), "model": model, "dim": int(s["dim"]), "doc_prefix": s.get("doc_prefix") or "",
            "max_chars": int(s["max_chars"]), "chunks": len(ids), "source": "supabase"}
    if len(ids) != int(s.get("chunks") or 0):
        log.warning("vector store: %d vectors, set says %s (update in progress?)", len(ids), s.get("chunks"))
    return ids, np.stack(rows), meta, shas


def pull(cfg: EmbedConfig, rest: Rest, cache_dir: Path) -> EmbedConfig:
    """내려받아 cache_dir에 파일 색인으로 쓰고, 그 폴더를 가리키는 설정을 돌려준다."""
    ids, mat, meta, shas = fetch(cfg.model, rest)
    new = dataclasses.replace(cfg, index_dir=cache_dir)
    shutil.rmtree(new.index_path, ignore_errors=True)  # 끊긴 이전 저장의 표시(marker)를 남기지 않는다
    _save_index(new.index_path, mat, ids, shas, meta)
    return new


def pull_to_cache(cfg: EmbedConfig, env: Mapping[str, str] | None = None) -> EmbedConfig | None:
    """API 시작용. 실패하면 None(서버 파일 색인을 쓴다). 오류 종류만 남긴다."""
    env = os.environ if env is None else env
    rest = Rest.from_env(env)
    if rest is None:
        log.warning("VECTOR_STORE=supabase but SUPABASE_URL/SUPABASE_SECRET_KEY missing; using file index")
        return None
    cache = Path(env.get("VECTOR_CACHE_DIR") or Path(tempfile.gettempdir()) / "jiwongak-vectors")
    try:
        new = pull(cfg, rest, cache)
    except Exception as e:  # noqa: BLE001 — 저장소 장애로 검색을 멈추지 않는다
        log.warning("vector store pull failed (%s: %s); using file index", type(e).__name__, str(e)[:80])
        return None
    log.info("vector store: loaded from supabase into %s", new.index_path)
    return new


def _verify(cfg: EmbedConfig, rest: Rest) -> dict:
    snap = _load_snapshot(cfg.index_path, require_sha=True)
    if snap is None:
        raise VectorStoreError("FILE_INDEX_UNAVAILABLE")
    f_ids, f_vecs, _, f_shas = snap
    ids, mat, _, shas = fetch(cfg.model, rest)
    pos = {c: i for i, c in enumerate(ids)}
    common = [i for i, c in enumerate(f_ids) if c in pos]
    same_vec = sum(bool(np.array_equal(f_vecs[i].astype(np.float16), mat[pos[f_ids[i]]])) for i in common)
    same_sha = sum(f_shas[i] == shas[pos[f_ids[i]]] for i in common)
    return {"model": cfg.model, "file": len(f_ids), "supabase": len(ids), "common": len(common),
            "same_vector": same_vec, "same_sha": same_sha, "identical": len(common) == len(f_ids) == len(ids) == same_vec == same_sha}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["push", "verify"])
    a = ap.parse_args(argv)
    from .embedder import config_from_env

    cfg = config_from_env()
    if cfg is None:
        print("EMBED_MODEL과 EMBED_BASE_URL을 설정하세요.", file=sys.stderr)
        return 2
    rest = Rest.from_env()
    if rest is None:
        print("SUPABASE_URL·SUPABASE_SECRET_KEY가 없습니다.", file=sys.stderr)
        return 2
    try:
        out = push(cfg, rest) if a.cmd == "push" else _verify(cfg, rest)
    except VectorStoreError as e:
        print(f"벡터 저장소 {a.cmd} 실패: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0 if a.cmd == "push" or out["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
