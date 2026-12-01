#!/usr/bin/env python3
"""복합 조건(AND·OR·NOT) 논리 구조가 정답셋 → 그래프 → 판정까지 그대로 가는지 검증한다(2026-12-01 강사 피드백 ③).

정답: 개발용 조건 정답 v1.1 final30(사람 검수 논리 트리 `reviewed_logic_gold.jsonl`, 조건 `reviewed_condition_gold.jsonl`).
그래프: 적재된 Neo4j의 `(:Notice)-[:HAS_REQUIREMENT]->(:Requirement {status:'reviewed_excerpt'})-[:HAS_CONDITION]->(:Condition)`.

검사(요건마다)
  L1 트리 보존     Requirement.logic_tree(JSON) == 정답 트리(평가 대상 아닌 우대·미분류 조건을 뺀 것, gold_bridge 규칙)
  L2 최상위 논리   Requirement.logic == 트리 맨 위 연산자(AND/OR/ATOM)
  L3 참조 무결성   트리가 가리키는 조건 id 집합 == HAS_CONDITION으로 이어진 Condition 집합(빠짐·남음 0)
  L4 부정(NOT)     정답에서 제외(EXCLUSION) 조건 → 그래프 Condition.negate=true, 나머지는 false
  L5 판정 동치     조건 상태(충족·불충족·모름)를 무작위로 200번 넣어, 그래프 트리와 정답 트리의 3값 판정이 모두 같다
                   (제외 조건은 negate를 적용한 뒤 넣는다: 해당=불충족)
그리고 정답 논리 그룹 중 그래프로 옮기지 않은 것(우대·미분류만 가리키던 가지)을 따로 센다.

  NEO4J_VERIFY_URI=bolt://localhost:17687 NEO4J_VERIFY_PASSWORD=... python tools/verify_logic_integrity.py --out data/eval/logic_integrity_20261201.json
읽기만 한다. 로컬이 아닌 DB(Aura)에 붙이려면 --allow-remote(읽기 전용 세션).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from graphrag import gold_bridge  # noqa: E402
from graphrag.evaluator import INVERT, SAT, UNK, UNSAT, evaluate_tree  # noqa: E402

Q = """MATCH (n:Notice {notice_id: $nid})-[:HAS_REQUIREMENT]->(r:Requirement {status: 'reviewed_excerpt'})
OPTIONAL MATCH (r)-[:HAS_CONDITION]->(c:Condition)
RETURN r.req_id AS req_id, r.logic AS logic, r.logic_tree AS tree, collect({id: c.cond_id, negate: c.negate}) AS conds"""


def refs(node: dict) -> list[str]:
    return [node["condition_id"]] if node["node_type"] == "CONDITION_REF" else [x for c in node["children"] for x in refs(c)]


def ops(node: dict, acc: Counter) -> Counter:
    if node["node_type"] != "CONDITION_REF":
        acc[node["operator"]] += 1
        for c in node["children"]:
            ops(c, acc)
    return acc


def apply_negate(statuses: dict[str, str], negate: dict[str, bool]) -> dict[str, str]:
    return {k: (INVERT[v] if negate.get(k) else v) for k, v in statuses.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--trials", type=int, default=200)
    ap.add_argument("--allow-remote", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from neo4j import READ_ACCESS, GraphDatabase
    uri = os.environ.get("NEO4J_VERIFY_URI", "bolt://localhost:17687")
    host = uri.split("://", 1)[1].split("/")[0].split(":")[0]
    if host not in ("localhost", "127.0.0.1") and not a.allow_remote:
        raise SystemExit("로컬이 아닌 DB는 --allow-remote로만(읽기 전용)")
    drv = GraphDatabase.driver(uri, auth=(os.environ.get("NEO4J_VERIFY_USER", "neo4j"), os.environ.get("NEO4J_VERIFY_PASSWORD", "")))

    root = gold_bridge.GOLD_ROOT / "development"
    raw_logic = {r["notice_id"]: r for r in gold_bridge._read(root / "reviewed_logic_gold.jsonl")}
    raw_conds = {g["gold_condition_id"]: g for r in gold_bridge._read(root / "reviewed_condition_gold.jsonl")
                 for g in r["gold_conditions"] + r["missed_condition_candidates"]}
    expected = gold_bridge.load()  # 서비스가 그래프에 넣어야 하는 모양(평가 대상 조건만, AND/OR 단일 자식 축약)
    rng = random.Random(20261201)
    checks = Counter()
    fails: list[dict] = []
    gold_ops, graph_ops = Counter(), Counter()
    for nid, lg in raw_logic.items():
        for t in lg["gold_logic_roots"]:
            ops(t, gold_ops)
    with drv.session(default_access_mode=READ_ACCESS) as s:
        for nid, exp in sorted(expected.items()):
            got = {r["req_id"]: r for r in s.run(Q, nid=nid)}
            for req in exp["requirements"]:
                g = got.get(req["req_id"])
                key = {"notice_id": nid, "req_id": req["req_id"]}
                if g is None:
                    fails.append({**key, "check": "MISSING_REQUIREMENT"})
                    checks["missing"] += 1
                    continue
                tree = json.loads(g["tree"])
                ops(tree, graph_ops)
                cond_ids = {c["id"] for c in g["conds"] if c["id"]}
                negate = {c["id"]: bool(c["negate"]) for c in g["conds"] if c["id"]}
                exp_negate = {cid: raw_conds[cid]["condition_type"] == "EXCLUSION" for cid in set(refs(req["logic_tree"]))}
                results = {
                    "L1_tree": tree == req["logic_tree"],
                    "L2_root_logic": g["logic"] == req["logic_tree"].get("operator", "ATOM"),
                    "L3_refs": set(refs(tree)) == cond_ids,
                    "L4_negate": all(negate.get(k) == v for k, v in exp_negate.items()),
                }
                ids = sorted(set(refs(req["logic_tree"])))
                same = True
                for _ in range(a.trials):
                    st = {i: rng.choice((SAT, UNSAT, UNK)) for i in ids}
                    if evaluate_tree(tree, apply_negate(st, negate)) != evaluate_tree(req["logic_tree"], apply_negate(st, exp_negate)):
                        same = False
                        break
                results["L5_verdict_equiv"] = same
                for k, ok in results.items():
                    checks[f"{k}_{'pass' if ok else 'fail'}"] += 1
                if not all(results.values()):
                    fails.append({**key, **{k: v for k, v in results.items() if not v}})
    drv.close()
    n_req = sum(len(e["requirements"]) for e in expected.values())
    kept_groups = sum(graph_ops.values())
    out = {
        "goldset": "conditions v1.1 final30 development",
        "notices": len(expected), "requirements": n_req,
        "gold_logic_groups": dict(gold_ops), "graph_logic_groups": dict(graph_ops),
        "gold_conditions_by_type": dict(Counter(g["condition_type"] for g in raw_conds.values())),
        "exclusion_conditions_negated_in_graph": sum(1 for g in raw_conds.values() if g["condition_type"] == "EXCLUSION"),
        "checks": dict(sorted(checks.items())), "failures": fails[:50], "trials_per_requirement": a.trials,
        "all_pass": not fails,
        "note": ("그래프 논리 그룹 수는 우대(PREFERENCE)·미분류 조건만 가리키던 가지를 빼고 자식이 하나 남은 AND/OR를 그 자식으로 줄인 뒤의 수다"
                 f"(정답 {sum(gold_ops.values())} → 그래프 {kept_groups}). 논리 검수가 없는 조건은 AND로 묶는다(logic_basis=assumed)."),
    }
    print(json.dumps({k: out[k] for k in ("notices", "requirements", "gold_logic_groups", "graph_logic_groups", "checks", "all_pass")}, ensure_ascii=False))
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
