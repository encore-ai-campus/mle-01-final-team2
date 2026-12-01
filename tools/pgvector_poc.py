#!/usr/bin/env python3
"""VectorDB(pgvector) 연계 PoC — 실데이터(2026-12-01 강사 피드백 ③, 계획 docs/plan/PLAN_벡터색인_pgvector이전_v0.1.md).

지금 서비스의 파일 색인(data/index/dense_*/vectors.npy, 청크 35,186개, 512차원)을 로컬 Docker pgvector에 그대로 넣고,
같은 검색 평가셋(v1.1 qrels, 질의 40개)으로 파일 색인과 나란히 잰다. 운영 Supabase에는 쓰지 않는다(표 생성은 팀 결정 뒤).

  docker run -d --name jiwongak-pgvector-poc -e POSTGRES_PASSWORD=poc-local-only -p 15432:5432 pgvector/pgvector:pg16
  PGVECTOR_POC_DSN=postgresql://postgres:poc-local-only@localhost:15432/postgres \
    RETRIEVAL_QRELS_DIR=data/eval/retrieval/v1_1 python tools/pgvector_poc.py --out data/eval/pgvector_poc_20261201.json

재는 것
  적재: 행 수·시간, 표·HNSW 색인 크기(halfvec(512), 내적 = 코사인, 벡터는 이미 L2 정규화)
  일치: 질의마다 '모집 중 공고' 필터를 건 상위 10 청크가 파일 색인(정확 탐색)과 얼마나 겹치는지(ANN 재현율)
  지연: 질의 한 번의 DB 왕복 시간 p50·p95
  품질: retrieval_eval.evaluate()의 dense·rrf 지표를 파일 색인과 pgvector로 각각
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

DDL = """
DROP TABLE IF EXISTS rag_chunk_vec;
CREATE TABLE rag_chunk_vec (chunk_id text PRIMARY KEY, notice_id text NOT NULL, embedding halfvec(512) NOT NULL);
"""
INDEX = "CREATE INDEX rag_chunk_vec_hnsw ON rag_chunk_vec USING hnsw (embedding halfvec_ip_ops) WITH (m = 16, ef_construction = 64)"


def vec_literal(v) -> str:
    return "[" + ",".join(f"{float(x):.6g}" for x in v) + "]"


class PgDenseIndex:
    """DenseIndex.search와 같은 모양. allowed(청크 id 판정 함수)는 SQL 공고 필터 뒤에 한 번 더 건다."""

    def __init__(self, conn, notice_filter: set[str] | None, ef_search: int = 200):
        self.conn, self.ef = conn, ef_search
        self.notices = sorted(notice_filter) if notice_filter is not None else None
        self.latency_ms: list[float] = []
        with conn.cursor() as cur:
            cur.execute(f"SET hnsw.ef_search = {int(ef_search)}")
            cur.execute("SET hnsw.iterative_scan = relaxed_order")  # 필터로 걸러져 모자라면 더 훑는다(pgvector 0.8+)
            cur.execute("SELECT count(*) FROM rag_chunk_vec")
            self.n = cur.fetchone()[0]

    def __len__(self) -> int:
        return self.n

    def search(self, qvec, allowed=None, top: int = 50) -> list[tuple[str, float]]:
        q = np.asarray(list(qvec), dtype=np.float32)
        q = q / (float(np.linalg.norm(q)) or 1.0)
        where, args = ("WHERE notice_id = ANY(%s)", [self.notices]) if self.notices is not None else ("", [])
        sql = (f"SELECT chunk_id, -(embedding <#> %s::halfvec) AS s FROM rag_chunk_vec {where} "
               f"ORDER BY embedding <#> %s::halfvec LIMIT %s")
        lit = vec_literal(q)
        t = time.perf_counter()
        with self.conn.cursor() as cur:
            cur.execute(sql, [lit, *args, lit, top * 2])
            rows = cur.fetchall()
        self.latency_ms.append((time.perf_counter() - t) * 1000)
        rows.sort(key=lambda r: -r[1])  # relaxed_order라 순서를 다시 맞춘다
        out = [(cid, float(s)) for cid, s in rows if allowed is None or allowed(cid)]
        return out[:top]


def load(conn, ids: list[str], vecs: np.ndarray, notice_of: dict[str, str]) -> dict:
    t = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute(DDL)
        with cur.copy("COPY rag_chunk_vec (chunk_id, notice_id, embedding) FROM STDIN") as cp:
            for cid, v in zip(ids, vecs):
                cp.write_row((cid, notice_of.get(cid, ""), vec_literal(v)))
    conn.commit()
    t_copy = time.perf_counter() - t
    t = time.perf_counter()
    with conn.cursor() as cur:
        cur.execute("SET maintenance_work_mem = '256MB'")
        cur.execute("SET max_parallel_maintenance_workers = 0")  # Docker 기본 /dev/shm 64MB라 병렬 빌드가 실패한다
        cur.execute(INDEX)
        cur.execute("ANALYZE rag_chunk_vec")
        cur.execute("SELECT count(*), pg_size_pretty(pg_table_size('rag_chunk_vec')), pg_size_pretty(pg_relation_size('rag_chunk_vec_hnsw')),"
                    " pg_table_size('rag_chunk_vec'), pg_relation_size('rag_chunk_vec_hnsw') FROM rag_chunk_vec")
        n, tsz, isz, tb, ib = cur.fetchone()
    conn.commit()
    return {"rows": n, "copy_s": round(t_copy, 1), "hnsw_build_s": round(time.perf_counter() - t, 1),
            "table_size": tsz, "hnsw_size": isz, "total_mb": round((tb + ib) / 2**20, 1),
            "rows_without_notice": sum(1 for c in ids if c not in notice_of)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--ef-search", type=int, default=200)
    ap.add_argument("--skip-load", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    dsn = os.environ.get("PGVECTOR_POC_DSN", "postgresql://postgres:poc-local-only@localhost:15432/postgres")
    host = dsn.split("@", 1)[-1].split("/")[0].split(":")[0]
    if host not in ("localhost", "127.0.0.1"):
        raise SystemExit("PoC는 로컬 Docker pgvector에만 쓴다")
    import psycopg
    import retrieval_eval as re_
    from graphrag.engine import Engine
    from silver_labels import load_key

    engine = Engine()
    rt = re_.Retrievers(engine, load_key())
    file_idx = rt.hybrid.dense
    if file_idx is None or not rt.hybrid.dense_ready:
        raise SystemExit("파일 벡터 색인이나 OPEN_API 키가 없다")
    notice_of = {c["chunk_id"]: c["notice_id"] for c in engine.chunks}
    conn = psycopg.connect(dsn)
    out: dict = {"measured_at": date.today().isoformat(), "index": str(re_.index_dir().relative_to(ROOT) if re_.index_dir().is_relative_to(ROOT) else re_.index_dir()),
                 "embedding": file_idx.meta, "pgvector": None, "ef_search": a.ef_search, "target": "로컬 Docker pgvector/pgvector:pg16(운영 Supabase 아님)"}
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
        out["pgvector"] = cur.fetchone()[0]
    conn.commit()
    if not a.skip_load:
        out["load"] = load(conn, file_idx.ids, file_idx.vectors, notice_of)
        print("load", out["load"], flush=True)
    pg = PgDenseIndex(conn, rt.open, a.ef_search)

    # 1) ANN 일치: 모집 중 공고 필터에서 상위 10 청크 겹침
    queries = re_._jsonl(re_.OUT / "queries.jsonl")
    overlaps, file_ms = [], []
    for qr in queries:
        qv = rt.hybrid._qvec(qr["query"])
        ok = lambda cid: notice_of.get(cid) in rt.open  # noqa: E731
        t = time.perf_counter()
        exact = [c for c, _ in file_idx.search(qv, ok, top=10)]
        file_ms.append((time.perf_counter() - t) * 1000)
        approx = [c for c, _ in pg.search(qv, ok, top=10)]
        overlaps.append(len(set(exact) & set(approx)) / max(len(exact), 1))
    lat = sorted(pg.latency_ms)
    out["ann_vs_exact"] = {"queries": len(queries), "recall@10_mean": round(statistics.mean(overlaps), 4),
                           "recall@10_min": round(min(overlaps), 4), "queries_all_10_same": sum(1 for x in overlaps if x == 1.0)}
    out["latency_ms"] = {"pgvector_p50": round(statistics.median(lat), 1), "pgvector_p95": round(lat[int(len(lat) * 0.95) - 1], 1),
                         "file_numpy_p50": round(statistics.median(file_ms), 1),
                         "note": "pgvector는 로컬 Docker 왕복 포함, 파일은 메모리 행렬곱(35,186×512) + 정렬"}
    print("ann", out["ann_vs_exact"], out["latency_ms"], flush=True)

    # 2) 검색 품질: 같은 평가셋으로 파일 색인 vs pgvector
    res_file, _ = re_.evaluate(rt)
    rt.hybrid.dense = pg
    res_pg, _ = re_.evaluate(rt)
    keys = ("recall@5", "recall@5_strict", "p@5", "ndcg@10", "unjudged@10")
    out["quality"] = {"qrels": res_file["qrels"], **{f"{src}_{m}": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in res["methods"][m].items() if k in keys}
                      for src, res in (("file", res_file), ("pgvector", res_pg)) for m in ("dense", "rrf")}}
    conn.close()
    print(json.dumps(out["quality"], ensure_ascii=False), flush=True)
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
