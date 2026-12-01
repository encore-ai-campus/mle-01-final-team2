#!/usr/bin/env python3
"""그래프 적재 스크립트(tools/sync_graph_neo4j.py) 검증: 실제 Neo4j에 실제 그래프 파일로 돌려 본다(2026-12-01 강사 피드백).

검증 항목
  S1 첫 적재       빈 DB에 전체를 올리고 DB 건수 = 파일 건수, 점검(V0~V25) 통과
  S2 멱등(MERGE)   같은 파일로 다시 돌리면 쓰는 행 0, 건수 그대로
  S3 중복 방지     같은 노드를 두 번 넣은 파일은 DB에 접속하기 전에 막힌다(종료 코드 2), 유일 제약이 걸려 있다
  S4 변경 동기화   공고 하나의 조건 하나를 지우고 다른 조건 값을 바꾼 파일 → --prune으로 지운 조건이 사라지고 값이 바뀐다.
                   다른 노드는 그대로이고, 원래 파일로 되돌리면 원래 상태로 돌아온다
  S5 장애 복구     빈 DB에 올리다 중간 묶음에서 일부러 실패 → 일부만 들어간 상태 → 같은 명령을 다시 돌리면 S1과 같아진다
  S6 적재 이력     (2026-12-01) 첫 적재(실행 r1)는 모든 노드·관계에 first_run=last_run=r1. 조건 하나를 바꾼 둘째 실행(r2)은
                   바뀐 것의 last_run만 r2로 바꾸고 first_run은 r1 그대로. r2 되돌리기는 지울 것 0. 요건 하나(조건·관계 포함)를
                   더한 셋째 실행(r3)을 되돌리면 그 요건만 사라지고 건수가 r3 전과 같다. 끝나면 원래 파일로 되돌린다

안전장치: 로컬 Neo4j(localhost·127.0.0.1)에만 붙는다. 시작할 때 DB를 비우므로 운영·팀 Aura에는 절대 쓰지 않는다.

  docker run -d --name jiwongak-neo4j-verify -p 17687:7687 -e NEO4J_AUTH=neo4j/<로컬 시험용 암호> neo4j:5.26-community
  NEO4J_VERIFY_URI=bolt://localhost:17687 NEO4J_VERIFY_PASSWORD=<로컬 시험용 암호> python tools/verify_graph_load.py --out data/eval/graph_load_verification.json

결과 파일에는 건수·시간·통과 여부만 남긴다(접속 정보 없음).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

LOCAL_HOSTS = {"localhost", "127.0.0.1"}


class InjectedFailure(RuntimeError):
    """S5에서 일부러 낸 실패."""


def setup_env(uri: str, user: str, password: str) -> str:
    host = uri.split("://", 1)[1].split("/")[0].split(":")[0]
    if host not in LOCAL_HOSTS:
        raise SystemExit(f"로컬 Neo4j에만 쓴다(받은 호스트: {host})")
    # sync_graph_neo4j.connect()는 .env보다 이미 있는 환경 변수를 먼저 쓴다(python-dotenv 기본 동작)
    os.environ.update({"NEO4J_URI": uri, "NEO4J_USERNAME": user, "NEO4J_PASSWORD": password, "NEO4J_DATABASE": ""})
    return host


def driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(os.environ["NEO4J_URI"], auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]))


def db_counts(drv) -> dict:
    with drv.session() as s:
        labels = {r["l"]: r["c"] for r in s.run("MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS c")}
        rels = {r["t"]: r["c"] for r in s.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c")}
        cons = s.run("SHOW CONSTRAINTS YIELD type WHERE type = 'UNIQUENESS' RETURN count(*) AS c").single()["c"]
        total = s.run("MATCH (n) RETURN count(n) AS c").single()["c"]  # 레이블이 둘인 노드(Concept:Region)가 있어 레이블 합과 다르다
    return {"nodes": total, "relationships": sum(rels.values()), "labels": dict(sorted(labels.items())),
            "rel_types": dict(sorted(rels.items())), "unique_constraints": cons}


def wipe(drv) -> None:
    with drv.session() as s:
        while s.run("MATCH (n) WITH n LIMIT 10000 DETACH DELETE n RETURN count(*) AS c").single()["c"]:
            pass
        for r in list(s.run("SHOW CONSTRAINTS YIELD name RETURN name")):
            s.run(f"DROP CONSTRAINT `{r['name']}`").consume()


def sync(args: list[str], host: str, write_hook=None) -> tuple[int, dict, str]:
    """sync_graph_neo4j.main을 부르고 (종료 코드, 쓴 행 수, 출력)을 돌려준다. write_hook으로 실패를 넣는다."""
    import sync_graph_neo4j as SG

    written = Counter()
    orig = SG.run_writes

    def counting(drv, db, stmts):
        for desc, _, rows in stmts:
            written[desc.split(" ")[0]] += len(rows) if rows else 0
        if write_hook:
            return write_hook(orig, drv, db, stmts)
        return orig(drv, db, stmts)

    SG.run_writes = counting
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            try:
                code = SG.main(args + ["--confirm-host", host])
            except InjectedFailure:
                code = -1
    finally:
        SG.run_writes = orig
    return code, {"rows": sum(written.values())}, buf.getvalue()


def file_counts(graph_dir: Path) -> dict:
    import sync_graph_neo4j as SG
    nodes, edges = SG.load_files(graph_dir)
    return {"nodes": len(nodes), "relationships": len(edges)}


def changed_copy(src: Path, dst: Path) -> dict:
    """공고 하나에서 (검수 안 된) 조건 하나를 지우고 다른 조건 하나의 값을 바꾼 그래프 파일을 만든다."""
    import sync_graph_neo4j as SG
    nodes, edges = SG.load_files(src)
    conds = {n["cond_id"]: n for n in nodes if n["label"] == "Condition" and not n.get("reviewed")}
    by_req: dict[str, list[str]] = {}
    for e in edges:
        if e["type"] == "HAS_CONDITION" and e["to"] in conds:
            by_req.setdefault(e["from"], []).append(e["to"])
    req, cids = next((r, c) for r, c in sorted(by_req.items()) if len(c) >= 2)
    gone, changed = cids[0], cids[1]
    nodes = [n for n in nodes if n.get("cond_id") != gone]
    edges = [e for e in edges if gone not in (e["from"], e["to"])]
    for n in nodes:
        if n.get("cond_id") == changed:
            n["strength"] = "soft" if n.get("strength") != "soft" else "hard"
            new_strength = n["strength"]
    dst.mkdir(parents=True, exist_ok=True)
    for name, rows in (("nodes.jsonl", nodes), ("edges.jsonl", edges)):
        (dst / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    shutil.copy(src / "definition_rules.json", dst / "definition_rules.json")
    return {"requirement": req, "removed_condition": gone, "changed_condition": changed, "new_strength": new_strength}


def run_history(drv) -> dict:
    """노드·관계를 (first_run, last_run)별로 센다(S6)."""
    with drv.session() as s:
        nodes = {f"{r['f']}|{r['l']}": r["c"] for r in s.run("MATCH (n) RETURN n.first_run AS f, n.last_run AS l, count(*) AS c")}
        rels = {f"{r['f']}|{r['l']}": r["c"] for r in s.run("MATCH ()-[x]->() RETURN x.first_run AS f, x.last_run AS l, count(*) AS c")}
    return {"nodes": nodes, "relationships": rels}


def synthetic_copy(src: Path, dst: Path) -> dict:
    """src 파일에 요건 하나(조건 하나, HAS_REQUIREMENT·HAS_CONDITION·ABOUT 관계)를 새 ID로 더한 그래프 파일을 만든다(S6)."""
    import sync_graph_neo4j as SG
    nodes, edges = SG.load_files(src)
    by_id = {SG.node_id(n): n for n in nodes}
    hc = next(e for e in edges if e["type"] == "HAS_CONDITION" and not by_id[e["to"]].get("reviewed")
              and any(x["type"] == "ABOUT" and x["from"] == e["to"] for x in edges))
    hr = next(e for e in edges if e["type"] == "HAS_REQUIREMENT" and e["to"] == hc["from"])
    about = next(e for e in edges if e["type"] == "ABOUT" and e["from"] == hc["to"])
    req, cond = "VERIFY_RUN#R1", "VERIFY_RUN#R1#C1"
    nodes += [{**by_id[hc["from"]], "req_id": req}, {**by_id[hc["to"]], "cond_id": cond}]
    edges += [{**hr, "to": req}, {**hc, "from": req, "to": cond}, {**about, "from": cond}]
    dst.mkdir(parents=True, exist_ok=True)
    for name, rows in (("nodes.jsonl", nodes), ("edges.jsonl", edges)):
        (dst / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    shutil.copy(src / "definition_rules.json", dst / "definition_rules.json")
    return {"requirement": req, "condition": cond, "added_nodes": 2, "added_relationships": 3}


def cond_state(drv, cid: str) -> dict | None:
    with drv.session() as s:
        r = s.run("MATCH (c:Condition {cond_id: $id}) OPTIONAL MATCH (c)-[x]-() RETURN c.strength AS strength, count(x) AS rels",
                  id=cid).single()
    return dict(r) if r else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--graph-dir", type=Path, default=ROOT / "data" / "graph")
    ap.add_argument("--out", type=Path, help="결과 JSON(건수·통과 여부만)")
    ap.add_argument("--fail-after", type=int, default=15, help="S5에서 몇 번째 묶음 뒤에 실패를 넣을지(제약 10·추가 색인 3 다음 노드 묶음 2개 뒤)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    uri = os.environ.get("NEO4J_VERIFY_URI", "bolt://localhost:17687")
    host = setup_env(uri, os.environ.get("NEO4J_VERIFY_USER", "neo4j"), os.environ.get("NEO4J_VERIFY_PASSWORD") or "")
    drv = driver()
    drv.verify_connectivity()
    base = ["--graph-dir", str(a.graph_dir), "--with-rules", "--apply", "--prune", "--max-delete", "100000"]
    want = file_counts(a.graph_dir)
    out: dict = {"graph_dir": str(a.graph_dir.relative_to(ROOT)) if a.graph_dir.is_relative_to(ROOT) else str(a.graph_dir),
                 "file": want, "scenarios": {}}
    S = out["scenarios"]

    def record(name: str, ok: bool, **kw):
        S[name] = {"pass": bool(ok), **kw}
        print(f"{'PASS' if ok else 'FAIL'} {name}: {json.dumps(kw, ensure_ascii=False)[:300]}")

    # S1 첫 적재
    wipe(drv)
    t = time.time()
    code, w, log = sync(base, host)
    c1 = db_counts(drv)
    record("S1_first_load", code == 0 and c1["nodes"] == want["nodes"] and c1["relationships"] == want["relationships"],
           exit_code=code, seconds=round(time.time() - t, 1), rows_written=w["rows"], db_nodes=c1["nodes"],
           db_relationships=c1["relationships"], unique_constraints=c1["unique_constraints"])

    # S2 멱등
    t = time.time()
    code, w, log = sync(base, host)
    c2 = db_counts(drv)
    record("S2_idempotent_rerun", code == 0 and w["rows"] == 0 and c2 == c1 and "쓸 것이 없다" in log,
           exit_code=code, seconds=round(time.time() - t, 1), rows_written=w["rows"], counts_unchanged=c2 == c1)

    # S3 중복 방지(파일 검증) + 유일 제약
    with tempfile.TemporaryDirectory() as d:
        dup = Path(d)
        lines = (a.graph_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
        (dup / "nodes.jsonl").write_text("\n".join(lines + [lines[0]]) + "\n", encoding="utf-8")
        shutil.copy(a.graph_dir / "edges.jsonl", dup / "edges.jsonl")
        code, w, log = sync(["--graph-dir", str(dup), "--apply"], host)
    with drv.session() as s:
        try:
            s.run("CREATE (:Notice {notice_id: $id})", id=json.loads(lines[0]).get("notice_id") or
                  next(json.loads(x)["notice_id"] for x in lines if '"label": "Notice"' in x)).consume()
            constraint_blocked = False
        except Exception as e:  # noqa: BLE001 — 제약 위반이 나야 정상
            constraint_blocked = "already exists" in str(e) or "ConstraintValidationFailed" in type(e).__name__ or "Constraint" in str(e)
    record("S3_duplicate_guard", code == 2 and w["rows"] == 0 and constraint_blocked and db_counts(drv) == c1,
           duplicate_file_exit_code=code, rows_written=w["rows"], unique_constraint_blocks_second_create=constraint_blocked)

    # S4 변경 동기화
    with tempfile.TemporaryDirectory() as d:
        info = changed_copy(a.graph_dir, Path(d))
        code, w, log = sync(["--graph-dir", d] + base[2:], host)
        c4 = db_counts(drv)
        gone, ch = cond_state(drv, info["removed_condition"]), cond_state(drv, info["changed_condition"])
        ok4 = (code == 0 and gone is None and ch and ch["strength"] == info["new_strength"]
               and c4["nodes"] == c1["nodes"] - 1 and c4["relationships"] < c1["relationships"])
        code_back, w_back, _ = sync(base, host)
        c4b = db_counts(drv)
    record("S4_change_sync", bool(ok4) and code_back == 0 and c4b == c1, exit_code=code, rows_written=w["rows"],
           removed_condition_gone=gone is None, changed_value_applied=bool(ch and ch["strength"] == info["new_strength"]),
           nodes_delta=c4["nodes"] - c1["nodes"], relationships_delta=c4["relationships"] - c1["relationships"],
           restored_to_original=c4b == c1, restore_rows_written=w_back["rows"])

    # S5 장애 복구
    wipe(drv)
    seen = {"batches": 0}

    def failing(orig, drv_, db, stmts):
        import sync_graph_neo4j as SG
        with drv_.session(database=db) as s:
            for desc, cypher, rows in stmts:
                for chunk in (list(SG.batches(rows)) if rows else [None]):
                    if seen["batches"] >= a.fail_after:
                        raise InjectedFailure(f"{seen['batches']}번째 묶음 뒤 실패")
                    s.execute_write(SG._write, cypher, chunk)
                    seen["batches"] += 1

    code_fail, _, _ = sync(base, host, write_hook=failing)
    partial = db_counts(drv)
    t = time.time()
    code, w, log = sync(base, host)
    c5 = db_counts(drv)
    record("S5_failure_recovery", code_fail == -1 and 0 < partial["nodes"] < c1["nodes"] and code == 0 and c5 == c1,
           injected_after_batches=a.fail_after, partial_nodes=partial["nodes"], partial_relationships=partial["relationships"],
           rerun_exit_code=code, rerun_rows_written=w["rows"], rerun_seconds=round(time.time() - t, 1), recovered_equals_first_load=c5 == c1)

    # S6 적재 이력과 실행분 되돌리기
    wipe(drv)
    r1, r2, r3 = "verify_r1", "verify_r2", "verify_r3"
    code1, _, _ = sync(base + ["--run-id", r1], host)
    h1 = run_history(drv)
    with tempfile.TemporaryDirectory() as d2, tempfile.TemporaryDirectory() as d3:
        info = changed_copy(a.graph_dir, Path(d2))
        code2, w2, _ = sync(["--graph-dir", d2] + base[2:] + ["--run-id", r2], host)
        with drv.session() as s:
            ch = s.run("MATCH (c:Condition {cond_id: $id}) RETURN c.first_run AS f, c.last_run AS l", id=info["changed_condition"]).single()
        h2 = run_history(drv)
        code_rb2, _, log_rb2 = sync(["--rollback-run", r2, "--apply"], host)
        c_after_rb2 = db_counts(drv)
        syn = synthetic_copy(Path(d2), Path(d3))
        code3, _, _ = sync(["--graph-dir", d3] + base[2:] + ["--run-id", r3], host)
        c3 = db_counts(drv)
        code_new, _, log_new = sync(["--new-since", r3], host)
        code_dry, _, log_dry = sync(["--rollback-run", r3], host)
        c_dry = db_counts(drv)
        code_cap, _, _ = sync(["--rollback-run", r3, "--apply", "--max-delete", "1"], host)
        code_rb3, _, log_rb3 = sync(["--rollback-run", r3, "--apply"], host)
        c_rb3 = db_counts(drv)
        with drv.session() as s:
            synth_left = s.run("MATCH (n) WHERE n.req_id = $r OR n.cond_id = $c RETURN count(n) AS c", r=syn["requirement"], c=syn["condition"]).single()["c"]
    code_back, _, _ = sync(base, host)
    c6 = db_counts(drv)
    only_r1 = set(h1["nodes"]) == {f"{r1}|{r1}"} and set(h1["relationships"]) == {f"{r1}|{r1}"}
    changed_ok = bool(ch) and ch["f"] == r1 and ch["l"] == r2
    no_new_first_in_r2 = not any(k.startswith(f"{r2}|") for k in list(h2["nodes"]) + list(h2["relationships"]))
    rb2_nothing = code_rb2 == 0 and "지울 것이 없다" in log_rb2
    added = (c3["nodes"] - c_after_rb2["nodes"], c3["relationships"] - c_after_rb2["relationships"])
    ok6 = (code1 == 0 and only_r1 and code2 == 0 and changed_ok and no_new_first_in_r2 and rb2_nothing
           and code3 in (0, 5) and added == (syn["added_nodes"], syn["added_relationships"]) and code_new == 0 and code_dry == 0
           and c_dry == c3 and code_cap == 3 and code_rb3 == 0 and c_rb3 == c_after_rb2 and synth_left == 0 and code_back == 0
           and c6["nodes"] == c1["nodes"] and c6["relationships"] == c1["relationships"])
    record("S6_run_history_rollback", ok6, first_load_exit=code1, first_load_all_first_run_r1=only_r1,
           second_run_rows_written=w2["rows"], changed_condition_first_last=[ch["f"], ch["l"]] if ch else None,
           second_run_created_nothing=no_new_first_in_r2, history_after_r2={"nodes": h2["nodes"], "relationships": h2["relationships"]},
           rollback_r2_exit=code_rb2, rollback_r2_deleted_nothing=rb2_nothing,
           r3_exit=code3, r3_added=list(added), new_since_r3_exit=code_new, dry_run_unchanged=c_dry == c3, max_delete_exit=code_cap,
           rollback_r3_exit=code_rb3, after_rollback_r3_equals_before_r3=c_rb3 == c_after_rb2, synthetic_left=synth_left,
           restored_exit=code_back, restored_counts_equal_first_load=(c6["nodes"], c6["relationships"]) == (c1["nodes"], c1["relationships"]))

    out["db_after"] = {k: c1[k] for k in ("nodes", "relationships", "unique_constraints")}
    out["db_labels"] = c1["labels"]
    out["all_pass"] = all(v["pass"] for v in S.values())
    drv.close()
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"저장: {a.out}")
    print("전체:", "PASS" if out["all_pass"] else "FAIL")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
