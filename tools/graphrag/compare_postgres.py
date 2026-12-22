#!/usr/bin/env python3
"""서버형 SQL(PostgreSQL) 비교: `compare_neo4j.py`의 SQL 구성 A·A2·A3를 같은 기기의 PostgreSQL에서 다시 잰다.

왜: 기존 비교의 SQL은 SQLite(같은 프로세스 메모리)라 네트워크·직렬화 비용이 없고, Neo4j는 서버라 공정하지 않다는 한계가 남아 있었다
(docs/evaluation/BASELINE_SQL_벡터RAG_측정방법_KPI산정근거_v0.1.md §7 "서버형 SQL과의 비교는 남았다"). 운영 DB(Supabase)도 PostgreSQL이다.

같은 것: 공고 집합(모집 중, 지역 조건 있음), 지역 간선·폐쇄 테이블(SQLite와 같은 행), SQL 문(파라미터 표기만 다름), 프로필 300개(시드 20261124),
3회 반복, 워밍업 5. 기준 C(파이썬 평가기)와 3값 판정을 쌍마다 비교한다.
적는 것: 왕복 시간(호출 쪽 perf_counter, 드라이버·직렬화 포함), 서버 실행 시간(EXPLAIN ANALYZE의 Execution Time, 따로 1회),
빈 질의(`SELECT 1`) 왕복, 같은 실행 안의 SQLite 시간.

해석 기준(결과를 보기 전에 정했다, 2026-11-29)
  1. PostgreSQL A2·A3가 C와 한 쌍도 다르지 않으면 "같은 결과"(SQLite와 같아야 정상)
  2. 서버 실행 시간 p50을 로컬 Neo4j 서버 처리 시간 p50(2026-11-27 같은 기기, `compare_sql_graph_20261127_local.json`)과 비교해
     2배 이내면 "비슷", Neo4j가 2배 넘게 크면 "PostgreSQL이 빠름", 반대면 "PostgreSQL이 느림"으로만 적는다(--neo4j-ref로 같은 날 결과를 준다)
  3. 왕복 시간은 빈 질의 왕복과 함께 적는다(질의 고정 비용을 빼고 보려고)

실행(로컬 Docker, 시험용 계정):
    docker run -d --name pg-bench -p 15432:5432 -e POSTGRES_USER=bench -e POSTGRES_PASSWORD=bench -e POSTGRES_DB=bench postgres:16-alpine
    pip install "psycopg[binary]>=3.2,<4"      # 측정에만 쓴다. 프로젝트 의존성에는 넣지 않는다
    python tools/graphrag/compare_postgres.py  # 결과: data/eval/compare_sql_postgres_<날짜>_local.json
    docker rm -f pg-bench
연결 문자열은 PGBENCH_DSN(기본 postgresql://bench:bench@localhost:15432/bench). 로컬 호스트가 아니면 거부한다(운영 DB에 표를 만들지 않으려고).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from graphrag import compare_neo4j as cn  # noqa: E402
from graphrag.cleaned import load_cleaned  # noqa: E402
from graphrag.regions import RegionGraph  # noqa: E402

DSN = "postgresql://bench:bench@localhost:15432/bench"
NEO4J_LOCAL = ROOT / "data" / "eval" / "compare_sql_graph_20261127_local.json"  # --neo4j-ref로 바꾼다(같은 날 같은 스냅샷 권장)
TABLES = """DROP TABLE IF EXISTS edge, notice_region, closure;
CREATE TABLE edge(child TEXT, parent TEXT, rel TEXT); CREATE INDEX edge_c ON edge(child); CREATE INDEX edge_p ON edge(parent);
CREATE TABLE notice_region(notice_id TEXT, target TEXT); CREATE INDEX nr_t ON notice_region(target);
CREATE TABLE closure(region TEXT, ancestor TEXT, hops INTEGER); CREATE INDEX cl_r ON closure(region); CREATE INDEX cl_a ON closure(ancestor);"""


def to_pg(sql: str) -> str:
    """SQLite 이름 파라미터(:u) → psycopg(%(u)s). 문은 그대로 둔다."""
    return sql.replace(":u", "%(u)s")


ARMS = {"A": to_pg(cn.SQL_A), "A2": to_pg(cn.SQL_A2), "A3": to_pg(cn.SQL_A3)}
NONE_SQL = to_pg(cn.SQL_NONE)


def check_local(dsn: str) -> None:
    host = urlparse(dsn).hostname or ""
    if host not in cn.LOCAL_HOSTS:
        raise SystemExit(f"로컬 PostgreSQL만 쓴다(받은 호스트: {host or '없음'}). 운영 DB에 시험 표를 만들지 않는다")


def copy_tables(sqlite_db, pg) -> dict[str, int]:
    """SQLite에 만든 표(같은 폐쇄 테이블 계산 결과)를 그대로 PostgreSQL로 옮긴다."""
    counts = {}
    with pg.cursor() as cur:
        cur.execute(TABLES)
        for table, cols in (("edge", 3), ("notice_region", 2), ("closure", 3)):
            rows = sqlite_db.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608 (고정 표 이름)
            with cur.copy(f"COPY {table} FROM STDIN") as cp:
                for r in rows:
                    cp.write_row(r)
            counts[table] = len(rows)
        cur.execute("ANALYZE")
    pg.commit()
    return counts


def run_pg(cur, sql: str, region: str | None) -> list[tuple]:
    if region is None:
        cur.execute(NONE_SQL)
    else:
        cur.execute(sql, {"u": region})
    return cur.fetchall()


def server_ms(cur, sql: str, region: str | None) -> float:
    q, params = (NONE_SQL, None) if region is None else (sql, {"u": region})
    cur.execute("EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) " + q, params)
    plan = cur.fetchone()[0]
    plan = plan[0] if isinstance(plan, list) else json.loads(plan)[0]
    return float(plan["Execution Time"])


def split_rows(rows) -> tuple[set, set]:
    sat = {n for n, s in rows if s == "SAT"}
    return sat, {n for n, s in rows if s == "UNK"} - sat


def main(argv: list[str] | None = None) -> int:
    import psycopg

    ap = argparse.ArgumentParser(description="서버형 SQL(PostgreSQL) 대 기준 C 비교(로컬 전용)")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--neo4j-ref", type=Path, default=NEO4J_LOCAL, help="비교할 로컬 Neo4j 결과(compare_neo4j.py 출력)")
    a = ap.parse_args(argv)
    dsn = os.environ.get("PGBENCH_DSN", DSN)
    check_local(dsn)

    hier, notice_region, _nodes, _edges = cn.load_inputs()
    rg = RegionGraph()
    cleaned = load_cleaned(rg)
    notice_region, cond, dropped = cn.align_with_cleaned(notice_region, cleaned)
    universe = sorted(notice_region)
    lite = cn.build_sql(hier, notice_region)
    profiles = cn.make_profiles(rg)

    with psycopg.connect(dsn) as pg:
        counts = copy_tables(lite, pg)
        version = pg.execute("SHOW server_version").fetchone()[0]
        cur = pg.cursor()
        times = {k: [] for k in ("PG_A", "PG_A2", "PG_A3", "SQLITE_A2", "C")}
        srv = {k: [] for k in ("PG_A", "PG_A2", "PG_A3")}
        mism = {k: 0 for k in ARMS}
        for r in profiles[:cn.WARMUP]:
            for sql in ARMS.values():
                run_pg(cur, sql, r)
        for _ in range(10):
            cur.execute("SELECT 1").fetchall()
        ping = []
        for _ in range(cn.PING_N):
            t = time.perf_counter()
            cur.execute("SELECT 1").fetchall()
            ping.append((time.perf_counter() - t) * 1000)

        for region in profiles:
            res = {}
            for rep in range(cn.REPEATS):
                for name, sql in ARMS.items():
                    t = time.perf_counter()
                    rows = run_pg(cur, sql, region)
                    times[f"PG_{name}"].append((time.perf_counter() - t) * 1000)
                    if rep == 0:
                        res[name] = split_rows(rows)
                t = time.perf_counter()
                cn.run_sql(lite, cn.SQL_A2, region)
                times["SQLITE_A2"].append((time.perf_counter() - t) * 1000)
                t = time.perf_counter()
                c_sat, c_unk = cn.run_c(rg, cond, region)
                times["C"].append((time.perf_counter() - t) * 1000)
            for name, sql in ARMS.items():
                srv[f"PG_{name}"].append(server_ms(cur, sql, region))
            ref = cn.to_status(universe, c_sat, c_unk)
            for name in ARMS:
                got = cn.to_status(universe, *res[name])
                mism[name] += sum(got[n] != ref[n] for n in universe)

    neo = json.loads(a.neo4j_ref.read_text(encoding="utf-8")) if a.neo4j_ref.exists() else None
    pg_a2 = statistics.median(srv["PG_A2"])
    verdict = None
    if neo:
        n_srv = neo["neo4j_server_ms_per_profile"]["p50_ms"]
        verdict = ("비슷" if max(n_srv, pg_a2) <= 2 * max(min(n_srv, pg_a2), 1e-9)
                   else "PostgreSQL이 빠름" if n_srv > pg_a2 else "PostgreSQL이 느림")
    report = {
        "snapshot": {"notices_with_region_condition_open": len(universe), "profiles": len(profiles), "seed": cn.SEED,
                     "repeats": cn.REPEATS, "warmup_profiles": cn.WARMUP, "postgres_version": version, "postgres_location": "local(Docker)",
                     "rows": counts, "measured_on": time.strftime("%Y-%m-%d"),
                     "excluded_notices_not_in_cleaned_layer": dropped},
        "pairs_checked_per_arm": len(universe) * len(profiles),
        "mismatch_vs_C": {f"PG_{k}": v for k, v in mism.items()},
        "roundtrip_ms_per_profile": {k: cn.summarize(v) for k, v in times.items()},
        "server_execution_ms_per_profile": {k: cn.summarize(v) for k, v in srv.items()},
        "ping_roundtrip_ms": cn.summarize(ping),
        "reference_neo4j_local": None if not neo else {"file": a.neo4j_ref.resolve().relative_to(ROOT).as_posix(), "measured_on": neo["snapshot"].get("measured_on"),
            "notices": neo["snapshot"].get("notices_with_region_condition_open"),
            "server_ms_p50": neo["neo4j_server_ms_per_profile"]["p50_ms"], "roundtrip_ms_p50": neo["latency_per_profile_query"]["G"]["p50_ms"],
            "ping_ms_p50": neo.get("neo4j_ping_roundtrip_ms", {}).get("p50_ms"), "queries_per_profile": 2},
        "interpretation_rule2": verdict,
        "note": "PostgreSQL은 프로필당 질의 1번(UNION), Neo4j는 2번(SAT·UNK). 같은 기기의 로컬 Docker 둘",
    }
    out = (a.out or ROOT / "data" / "eval" / f"compare_sql_postgres_{time.strftime('%Y%m%d')}_local.json").resolve()
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"mismatch": report["mismatch_vs_C"], "server_p50": {k: v["p50_ms"] for k, v in report["server_execution_ms_per_profile"].items()},
                      "roundtrip_p50": {k: v["p50_ms"] for k, v in report["roundtrip_ms_per_profile"].items()},
                      "ping_p50": report["ping_roundtrip_ms"]["p50_ms"], "rule2": verdict}, ensure_ascii=False))
    print("저장:", out.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
