#!/usr/bin/env python3
"""SQL(Supabase PostgreSQL) 대 그래프(Neo4j Aura) 속도·쿼리 길이 비교. 둘 다 원격 서버다(같은 네트워크 조건).

무엇을: `compare_query_size.py`의 질문 Q0~Q4를 같은 데이터로 두 DB에서 잰다.
  - 데이터: Aura 그래프를 **읽기 전용**으로 내려받아 정규화 관계형 표 11개로 바꾼 것(compare_query_size.EXPORT)
  - SQL: 그 표를 Supabase의 임시 스키마 `bench`에 넣고 실행 / Cypher: Aura에 그대로 실행(READ_ACCESS)
  - 결과가 입력마다 같은지 확인하고, 왕복 시간·서버 실행 시간·빈 질의 왕복·줄 수를 적는다

팀 운영 DB 안전 규칙(2026-12-01 사용자 지시: "다른 것은 절대 건드리지 않는다")
  1. `bench` 스키마가 이미 있으면 아무것도 하지 않고 끝낸다(남의 것일 수 있다)
  2. 세션의 search_path를 `bench` 하나로 두고, 표를 만들기 전에 current_schema()가 bench인지 확인한다
  3. ANALYZE는 bench 표에만 한다. public 등 다른 스키마에는 읽기·쓰기 모두 하지 않는다
  4. 끝나면(실패해도) `DROP SCHEMA bench CASCADE`로 지우고, 지워졌는지 확인한다
  5. 연결 문자열·호스트는 출력·파일에 남기지 않는다
Aura는 읽기만 한다(READ_ACCESS).

해석 기준(결과를 보기 전에 정했다, 2026-12-01)
  - 질문마다 왕복 p50을 비교해 2배 이내면 "비슷", 한쪽이 2배 넘게 크면 "SQL이 빠름"/"그래프가 빠름"으로만 적는다
  - 서버 실행 시간(PostgreSQL EXPLAIN ANALYZE, Neo4j result_available_after + result_consumed_after)도 같은 규칙으로 따로 적는다
  - 결과가 다른 입력이 있으면 그 질문의 속도는 비교하지 않는다

사용(.env의 SUPA_URI·NEO4J_*):
  uv run --with "psycopg[binary]>=3.2,<4" python tools/graphrag/compare_supabase.py
결과: data/eval/compare_sql_supabase_<날짜>.json
"""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

from graphrag.compare_query_size import DDL, EXPORT, QUERIES, metrics, norm_rows  # noqa: E402

SCHEMA = "bench"
WARMUP = 3
REPEATS = 3
PING_N = 30
TABLES = list(EXPORT)


def env_uri() -> str:
    v = os.environ.get("SUPA_URI")
    if not v:
        for line in (REPO / ".env").read_text(encoding="utf-8").splitlines():
            if line.startswith("SUPA_URI="):
                v = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not v or not v.startswith("postgres"):
        raise SystemExit("SUPA_URI(PostgreSQL 연결 문자열)가 없습니다")
    return v


def to_pg(sql: str) -> str:
    """SQLite 이름 파라미터(:nid) → psycopg(%(nid)s::text). 재귀 CTE 첫 행의 파라미터 형을 정하려고 text로 둔다."""
    return re.sub(r":(nid|u|aid)\b", r"%(\1)s::text", sql)


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def summ(xs: list[float]) -> dict:
    return {"n": len(xs), "p50_ms": round(statistics.median(xs), 2), "p95_ms": round(pct(xs, 0.95), 2)}


def verdict(sql_ms: float, graph_ms: float) -> str:
    lo, hi = sorted([sql_ms, graph_ms])
    if hi <= 2 * max(lo, 1e-9):
        return "비슷"
    return "SQL이 빠름" if sql_ms < graph_ms else "그래프가 빠름"


def main() -> int:
    import psycopg
    from neo4j import READ_ACCESS

    from api.core.config import get_settings
    from api.repositories.graph import from_settings

    repo = from_settings(get_settings())
    if repo is None:
        raise SystemExit("NEO4J_* 설정이 없습니다")

    # 1) Aura에서 읽기 전용으로 내려받기
    data = {t: [tuple(r.values()) for r in repo._read(cy)] for t, cy in EXPORT.items()}
    regions = [r["id"] for r in repo._read("MATCH (k:Region) WHERE k.level IN ['SIGUNGU','GU','SIDO'] RETURN k.concept_id AS id ORDER BY id")][::10]
    def_notices = [r["id"] for r in repo._read(
        "MATCH (n:Notice)-[:HAS_REQUIREMENT]->()-[:HAS_CONDITION]->()-[:ABOUT]->()-[:IS_A*0..2]->()-[:DEFINED_BY]->() "
        "RETURN DISTINCT n.notice_id AS id ORDER BY id LIMIT 40")]
    reg_notices = [(r["nid"], r["u"]) for r in repo._read(
        "MATCH (n:Notice)-[:HAS_REQUIREMENT]->()-[:HAS_CONDITION]->(c:Condition {attribute:'region'})-[:ABOUT]->(t:Concept) "
        "MATCH (u:Region)-[:WITHIN*1..2]->(t) WHERE u.level IN ['SIGUNGU','GU'] "
        "WITH n, head(collect(u.concept_id)) AS u RETURN n.notice_id AS nid, u ORDER BY nid LIMIT 40")]
    articles = [r["id"] for r in repo._read("MATCH (:Definition)-[:CITES_LAW]->(a:LawArticle) RETURN DISTINCT a.article_id AS id")]
    inputs = {"Q0": [{"nid": n} for n in def_notices[:20]], "Q1": [{"u": u} for u in regions], "Q2": [{"nid": n} for n in def_notices],
              "Q3": [{"nid": n, "u": u} for n, u in reg_notices], "Q4": [{"aid": a} for a in articles]}

    created = False
    report: dict = {}
    pg = psycopg.connect(env_uri(), autocommit=True)
    try:
        cur = pg.cursor()
        if cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (SCHEMA,)).fetchone():
            raise SystemExit(f"스키마 {SCHEMA}가 이미 있습니다. 남의 것일 수 있어 아무것도 하지 않고 끝냅니다")
        version = cur.execute("SHOW server_version").fetchone()[0]
        cur.execute(f"CREATE SCHEMA {SCHEMA}")
        created = True
        cur.execute(f"SET search_path TO {SCHEMA}")
        assert cur.execute("SELECT current_schema()").fetchone()[0] == SCHEMA
        with pg.transaction():
            for stmt in [s.strip() for s in DDL.split(";") if s.strip()]:
                cur.execute(re.sub(r"\s+REFERENCES\s+\w+", "", stmt))  # SQLite는 외래키를 검사하지 않으므로 같게 뺀다
            for t in TABLES:
                rows = list(dict.fromkeys(data[t]))  # SQLite의 INSERT OR IGNORE와 같게 중복 행 제거
                if t in ("notice", "requirement", "condition", "concept", "definition", "external_law", "law_article"):
                    seen, uniq = set(), []
                    for r in rows:  # 기본키 중복은 첫 행만
                        if r[0] not in seen:
                            seen.add(r[0])
                            uniq.append(r)
                    rows = uniq
                with cur.copy(f"COPY {SCHEMA}.{t} FROM STDIN") as cp:
                    for r in rows:
                        cp.write_row(r)
        for t in TABLES:
            cur.execute(f"ANALYZE {SCHEMA}.{t}")
        sizes = {t: cur.execute(f"SELECT count(*) FROM {SCHEMA}.{t}").fetchone()[0] for t in TABLES}

        with repo._driver.session(database=repo._db, default_access_mode=READ_ACCESS) as neo:
            def run_cy(q, p):
                res = neo.run(q, **p)
                rows = [tuple(r.values()) for r in res]
                s = res.consume()
                return rows, (s.result_available_after or 0) + (s.result_consumed_after or 0)

            # 빈 질의 왕복
            for _ in range(5):
                cur.execute("SELECT 1").fetchall()
                neo.run("RETURN 1").consume()
            ping_pg, ping_neo = [], []
            for _ in range(PING_N):
                t0 = time.perf_counter(); cur.execute("SELECT 1").fetchall(); ping_pg.append((time.perf_counter() - t0) * 1000)
                t0 = time.perf_counter(); neo.run("RETURN 1").consume(); ping_neo.append((time.perf_counter() - t0) * 1000)

            out_q = {}
            for qid, q in QUERIES.items():
                sql, cy = to_pg(q["sql"]), q["cypher"]
                for p in inputs[qid][:WARMUP]:
                    cur.execute(sql, p).fetchall()
                    run_cy(cy, p)
                rt_sql, rt_cy, srv_sql, srv_cy, mism, nrows = [], [], [], [], 0, 0
                for p in inputs[qid]:
                    for rep in range(REPEATS):
                        t0 = time.perf_counter(); s_rows = cur.execute(sql, p).fetchall(); rt_sql.append((time.perf_counter() - t0) * 1000)
                        t0 = time.perf_counter(); g_rows, g_srv = run_cy(cy, p); rt_cy.append((time.perf_counter() - t0) * 1000)
                        srv_cy.append(float(g_srv))
                        if rep == 0:
                            a, b = norm_rows(s_rows), norm_rows(g_rows)
                            nrows += len(a)
                            mism += a != b
                    plan = cur.execute("EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) " + sql, p).fetchone()[0]
                    plan = plan[0] if isinstance(plan, list) else json.loads(plan)[0]
                    srv_sql.append(float(plan["Execution Time"]))
                ms, mc = metrics(q["sql"], "sql"), metrics(q["cypher"], "cypher")
                out_q[qid] = {
                    "title": q["title"], "inputs": len(inputs[qid]), "result_rows": nrows, "mismatched_inputs": mism,
                    "lines": {"sql": ms["lines"], "cypher": mc["lines"], "diff": mc["lines"] - ms["lines"]},
                    "tokens": {"sql": ms["tokens"], "cypher": mc["tokens"]}, "recursive_cte_sql": ms["recursive_cte"],
                    "roundtrip_ms": {"supabase_sql": summ(rt_sql), "aura_cypher": summ(rt_cy)},
                    "server_ms": {"supabase_sql": summ(srv_sql), "aura_cypher": summ(srv_cy)},
                    "verdict_roundtrip": None if mism else verdict(statistics.median(rt_sql), statistics.median(rt_cy)),
                    "verdict_server": None if mism else verdict(statistics.median(srv_sql), statistics.median(srv_cy)),
                }
        report = {
            "measured_on": time.strftime("%Y-%m-%d %H:%M"), "postgres_version": version,
            "where": {"sql": "Supabase PostgreSQL(팀 프로젝트, 임시 스키마 bench, 측정 후 삭제)", "graph": "Neo4j Aura(읽기 전용)",
                      "client": "개발 PC(같은 기기에서 두 원격 DB에 접속)"},
            "data": "Aura 그래프를 읽기 전용으로 내려받아 정규화 표 11개로 옮김(compare_query_size.EXPORT)", "rows": sizes,
            "warmup_inputs": WARMUP, "repeats": REPEATS,
            "ping_roundtrip_ms": {"supabase_sql": summ(ping_pg), "aura_cypher": summ(ping_neo)},
            "queries": out_q,
            "note": "Neo4j 서버 시간은 정수 ms(result_available_after + result_consumed_after). PostgreSQL은 EXPLAIN ANALYZE Execution Time",
        }
    finally:
        if created:
            pg.execute(f"DROP SCHEMA {SCHEMA} CASCADE")
            left = pg.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (SCHEMA,)).fetchone()
            print("bench 스키마 삭제:", "실패(남아 있음)" if left else "완료")
        pg.close()
        repo.close()

    out = REPO / "data" / "eval" / f"compare_sql_supabase_{time.strftime('%Y%m%d')}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("| 질문 | 불일치 | SQL 줄 | Cypher 줄 | Supabase 왕복 p50 | Aura 왕복 p50 | Supabase 서버 p50 | Aura 서버 p50 | 판정(왕복) |")
    for qid, r in report["queries"].items():
        print(f"| {qid} | {r['mismatched_inputs']}/{r['inputs']} | {r['lines']['sql']} | {r['lines']['cypher']} | "
              f"{r['roundtrip_ms']['supabase_sql']['p50_ms']} | {r['roundtrip_ms']['aura_cypher']['p50_ms']} | "
              f"{r['server_ms']['supabase_sql']['p50_ms']} | {r['server_ms']['aura_cypher']['p50_ms']} | {r['verdict_roundtrip']} |")
    print("ping", {k: v["p50_ms"] for k, v in report["ping_roundtrip_ms"].items()}, "rows", report["rows"])
    print("저장:", out.relative_to(REPO).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
