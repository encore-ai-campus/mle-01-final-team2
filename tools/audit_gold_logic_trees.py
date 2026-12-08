#!/usr/bin/env python3
"""정답 논리 트리 점검(읽기 전용): NOT 자식 수 등 모양 오류와 gold_bridge._prune이 가지를 빼서 생기는 영향.

- 모양 오류는 gold_bridge.logic_tree_problems로 센다(NOT은 자식이 정확히 하나, 모르는 연산자, 자식 없는 묶음).
- 가지 빼기 영향: 평가기로 옮기지 않는 조건(우대 PREFERENCE, 미검수, 의미 미분류)을 가리키는 가지는 _prune이 뺀다.
  OR 묶음에서 가지가 빠지면 대안이 줄어 요건이 더 엄격해지고, AND 묶음에서 빠지면 더 느슨해진다. 둘을 나눠 센다.
- 정답 파일은 읽기만 한다. 결과는 표준 출력(JSON)으로 내고, --out을 주면 그 경로에도 쓴다.

사용: python tools/audit_gold_logic_trees.py [--root data/goldsets] [--out 결과.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.graphrag.gold_bridge import _prune, _read, logic_tree_problems, to_condition  # noqa: E402

LOGIC_NAMES = ("reviewed_logic_gold.jsonl", "approved_logic_gold.jsonl", "logic_review.jsonl")
CONDITION_FOR = {"reviewed_logic_gold.jsonl": "reviewed_condition_gold.jsonl", "approved_logic_gold.jsonl": "approved_condition_gold.jsonl"}


def walk_groups(node: dict):
    if node.get("node_type") == "CONDITION_REF":
        return
    yield node
    for k in node.get("children") or []:
        yield from walk_groups(k)


def shape_report(logic_rows: list[dict]) -> dict:
    ops, not_kids, problems = Counter(), Counter(), []
    trees = 0
    for row in logic_rows:
        for i, r in enumerate(row.get("gold_logic_roots") or [], 1):
            trees += 1
            for g in walk_groups(r):
                ops[g.get("operator")] += 1
                if g.get("operator") == "NOT":
                    not_kids[len(g.get("children") or [])] += 1
            problems += logic_tree_problems(r, f"{row['notice_id']}#R{i}")
    return {"notices": len(logic_rows), "trees": trees, "operators": dict(ops), "not_child_counts": {str(k): v for k, v in not_kids.items()},
            "violations": len(problems), "violation_examples": problems[:20]}


def prune_impact(cond_rows: list[dict], logic_rows: list[dict], resolve_region) -> dict:
    """gold_bridge.load와 같은 기준(to_condition)으로 남는 조건을 정하고, 원래 트리에서 빠지는 가지를 센다."""
    logic = {r["notice_id"]: r for r in logic_rows}
    c, dropped_kind = Counter(), Counter()
    affected, examples = set(), []
    for row in cond_rows:
        nid = row["notice_id"]
        allc = row.get("gold_conditions", []) + row.get("missed_condition_candidates", [])
        kept = {x["cond_id"] for x in (to_condition(g, nid, resolve_region) for g in allc) if x}
        excluded = {g["gold_condition_id"] for g in allc if g.get("condition_type") == "PREFERENCE"}
        kind = {g["gold_condition_id"]: f"{g.get('review_status')}/{g.get('condition_type')}" for g in allc}
        for g in allc:
            if g["gold_condition_id"] not in kept:
                dropped_kind[kind[g["gold_condition_id"]]] += 1
        lg = logic.get(nid)
        if not lg:
            continue
        for i, r in enumerate(lg.get("gold_logic_roots") or [], 1):
            c["trees"] += 1
            if _prune(r, kept, excluded) is None:
                c["roots_dropped_whole"] += 1
                affected.add(nid)
                examples.append({"notice_id": nid, "root": i, "effect": "요건 전체가 빠짐", "dropped": [kind.get(x, "MISSING") for x in _ref_ids(r)]})
                continue
            tree_hit = False
            for g in walk_groups(r):
                lost = [k for k in g.get("children") or [] if _prune(k, kept, excluded) is None]
                if not lost:
                    continue
                tree_hit = True
                op = g.get("operator")
                c[f"{op}_groups_losing_children"] += 1
                effect = {"OR": "더 엄격해짐(대안 감소)", "AND": "더 느슨해짐(요건 감소)"}.get(op, "판정 의미 바뀜")
                examples.append({"notice_id": nid, "root": i, "group": g.get("group_id"), "operator": op, "children_before": len(g["children"]),
                                 "children_after": len(g["children"]) - len(lost), "effect": effect,
                                 "dropped": [kind.get(x, "MISSING") for k in lost for x in _ref_ids(k)]})
            if tree_hit:
                c["trees_with_pruned_branch"] += 1
                affected.add(nid)
    return {**dict(c), "notices_affected": len(affected), "dropped_conditions_by_kind": dict(dropped_kind), "examples": examples[:30]}


def _ref_ids(node: dict) -> list[str]:
    if node.get("node_type") == "CONDITION_REF":
        return [node["condition_id"]]
    return [x for k in node.get("children") or [] for x in _ref_ids(k)]


def audit(root: Path, resolve_region=None) -> dict:
    if resolve_region is None:
        from tools.graphrag.label_eval import resolve_region
    files = {}
    for name in LOGIC_NAMES:
        for path in sorted(root.rglob(name)):
            rows = _read(path)
            rel = path.relative_to(root).as_posix()
            entry = {"shape": shape_report(rows)}
            cname = CONDITION_FOR.get(name)
            if cname and (path.parent / cname).exists():
                entry["prune"] = prune_impact(_read(path.parent / cname), rows, resolve_region)
            files[rel] = entry
    return {"root": str(root), "files": files, "total_violations": sum(f["shape"]["violations"] for f in files.values()),
            "total_trees": sum(f["shape"]["trees"] for f in files.values())}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT / "data" / "goldsets"), help="정답 폴더(하위의 *logic*.jsonl을 모두 읽는다)")
    ap.add_argument("--out", help="결과 JSON 경로(선택)")
    a = ap.parse_args()
    rep = audit(Path(a.root))
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
