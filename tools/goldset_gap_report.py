#!/usr/bin/env python3
"""정답셋 빈틈 보고(읽기 전용): 판정 규칙이 없는 조건 필드, 출처별 공고 수, 사람 라벨러가 한 명뿐인 항목, 다음에 라벨할 공고 후보.

라벨을 만들지 않는다. 있는 정답·라벨 파일을 읽어 세기만 한다. 경로를 하나 이상 주면 모양을 보고 알아서 읽는다.
- 정답 폴더: 아래의 reviewed_condition_gold.jsonl(검수 반영 정답 v1.x)을 모두 읽는다. revision_history·approval_history 아래는 예전 판이라 뺀다.
  판정 규칙이 없는 조건은 gold_bridge.to_condition이 value.unsupported로 바꾸는 것(업종 등) 또는 옮기지 않는 것(우대 등)이다.
- 라벨 폴더: labels/<라벨러>/<A|B>/<공고>.json(A=요건 라벨, B=판정 라벨). 'model'로 시작하는 라벨러 폴더나 reviewer가 'model:'인 파일은
  사람 라벨이 아니라서 사람 수에서 뺀다. A 라벨의 속성 중 label_eval.eval_condition에 판정 규칙이 없는 것을 센다.
- --candidates CSV(notice_id·source 열)가 있으면 아직 정답·라벨이 없는 공고를 출처별로 고르게 뽑아 다음 라벨 후보로 낸다.

사용: python tools/goldset_gap_report.py data/goldsets/conditions/v1.1/20261126/final30 [data/goldset/labels] [--candidates data/goldset/candidates_v0.1.csv] [--out 결과.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.graphrag.gold_bridge import to_condition  # noqa: E402

# label_eval.eval_condition이 판정 규칙을 가진 A 라벨 속성. 나머지(other 등)는 늘 UNKNOWN이다
LABEL_SUPPORTED = {"business_age", "founder_age", "employees", "revenue", "region", "company_size", "applicant_type", "certification", "industry"}
HISTORY_DIRS = ("revision_history", "approval_history")


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _source(nid: str) -> str:
    return nid.split(":", 1)[0] if ":" in nid else "UNKNOWN"


def _no_region(_text):
    return None, True


def _is_model(name: str | None) -> bool:
    return bool(name) and (name.startswith("model") or name.startswith("model:"))


def gold_report(root: Path) -> dict:
    files = [p for p in sorted(root.rglob("reviewed_condition_gold.jsonl")) if not any(h in p.parts for h in HISTORY_DIRS)]
    notices: dict[str, dict] = {}
    field_total, unsupported, not_used = Counter(), Counter(), Counter()
    for f in files:
        for row in _jsonl(f):
            nid = row["notice_id"]
            people = {row.get("reviewer")} | {h.get("reviewer") for h in row.get("revision_history") or []}
            people = {p for p in people if p and not _is_model(p)}
            notices[nid] = {"file": f.relative_to(root).as_posix(), "human_reviewers": len(people),
                            "adjudication_status": row.get("adjudication_status"), "whole_notice_complete": bool(row.get("whole_notice_conditions_complete"))}
            for g in row.get("gold_conditions", []) + row.get("missed_condition_candidates", []):
                field = g.get("field") or g.get("category") or "NONE"
                field_total[field] += 1
                c = to_condition(g, nid, _no_region)
                if c is None:
                    not_used[f"{g.get('condition_type')}:{field}"] += 1
                elif c["value"].get("unsupported"):
                    unsupported[field] += 1
    total_conds = sum(field_total.values())
    return {"files": [f.relative_to(root).as_posix() for f in files], "notices": len(notices),
            "notices_by_source": dict(Counter(_source(n) for n in notices)),
            "conditions": total_conds, "conditions_unsupported": sum(unsupported.values()), "conditions_not_used": sum(not_used.values()),
            "unsupported_share": round(sum(unsupported.values()) / total_conds, 4) if total_conds else None,
            "unsupported_by_field": dict(unsupported.most_common()), "not_used_by_kind": dict(not_used.most_common()),
            "notices_single_human_reviewer": sorted(n for n, v in notices.items() if v["human_reviewers"] <= 1),
            "notices_partial_scope": sorted(n for n, v in notices.items() if not v["whole_notice_complete"]),
            "_ids": sorted(notices)}


def labels_report(root: Path) -> dict:
    """labels/<라벨러>/<A|B>/<공고>.json."""
    who: dict[tuple[str, str], set[str]] = defaultdict(set)
    models: dict[tuple[str, str], set[str]] = defaultdict(set)
    attrs, unsupported = Counter(), Counter()
    for f in sorted(root.glob("*/*/*.json")):
        person, kind = f.parts[-3], f.parts[-2]
        data = json.loads(f.read_text(encoding="utf-8"))
        nid = data.get("notice_id") or f.stem.replace("_", ":", 1)
        if _is_model(person) or _is_model(str(data.get("reviewer") or "")):
            models[(nid, kind)].add(person)
            continue
        who[(nid, kind)].add(person)
        if kind == "A":
            for req in data.get("requirements", []):
                for c in _flat(req.get("conditions", [])):
                    a = c.get("attribute") or "NONE"
                    attrs[a] += 1
                    if a not in LABEL_SUPPORTED:
                        unsupported[a] += 1
    keys = set(who) | set(models)
    by_kind = defaultdict(Counter)
    for nid, kind in keys:
        by_kind[kind][len(who.get((nid, kind), set()))] += 1
    single = sorted(f"{nid} [{kind}]" for (nid, kind) in keys if len(who.get((nid, kind), set())) == 1)
    none = sorted(f"{nid} [{kind}]" for (nid, kind) in keys if not who.get((nid, kind)))
    total = sum(attrs.values())
    return {"items": len(keys), "notices": len({n for n, _ in keys}), "notices_by_source": dict(Counter(_source(n) for n in {n for n, _ in keys})),
            "human_annotators_per_item": {k: {str(n): c for n, c in sorted(v.items())} for k, v in sorted(by_kind.items())},
            "items_single_human": single, "items_model_only": none,
            "label_conditions": total, "label_conditions_unsupported": sum(unsupported.values()),
            "unsupported_share": round(sum(unsupported.values()) / total, 4) if total else None,
            "unsupported_by_attribute": dict(unsupported.most_common()), "_ids": sorted({n for n, _ in keys})}


def _flat(conds: list[dict]):
    for c in conds:
        if c.get("children"):
            yield from _flat(c["children"])
        else:
            yield c


def next_to_label(candidates: Path | None, done: set[str], single: list[str], n: int, seed: int) -> dict:
    """사람 한 명만 본 항목(두 번째 라벨러 필요)을 먼저, 그다음 아직 정답이 없는 후보를 출처별로 번갈아 뽑는다."""
    second = sorted(set(single))[:n]
    fresh: list[dict] = []
    remaining = None
    if candidates and candidates.exists():
        with candidates.open(encoding="utf-8-sig") as f:
            rows = [r for r in csv.DictReader(f) if r.get("notice_id") and r["notice_id"] not in done]
        remaining = dict(Counter(r.get("source") or _source(r["notice_id"]) for r in rows))
        rng = random.Random(seed)
        pools: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            pools[r.get("source") or _source(r["notice_id"])].append(r)
        for p in pools.values():
            rng.shuffle(p)
        while len(fresh) < n and any(pools.values()):
            for src in sorted(pools):
                if pools[src] and len(fresh) < n:
                    r = pools[src].pop()
                    fresh.append({"notice_id": r["notice_id"], "source": src, "title": r.get("title", "")})
    return {"second_annotator_needed": second, "second_annotator_needed_total": len(set(single)), "new_notices": fresh,
            "candidates_unlabeled_by_source": remaining, "seed": seed}


def report(paths: list[Path], candidates: Path | None = None, n: int = 10, seed: int = 20261204) -> dict:
    out: dict = {"inputs": [str(p) for p in paths]}
    done: set[str] = set()
    single: list[str] = []
    for p in paths:
        if not p.exists():
            out.setdefault("missing", []).append(str(p))
            continue
        if any(p.rglob("reviewed_condition_gold.jsonl")):
            r = gold_report(p)
            single += r["notices_single_human_reviewer"]
        else:
            r = labels_report(p)
            single += [s.split(" [")[0] for s in r["items_single_human"]]
        done |= set(r.pop("_ids"))
        out[str(p)] = r
    out["next_to_label"] = next_to_label(candidates, done, single, n, seed)
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+", help="정답 폴더 또는 라벨 폴더(여럿 가능)")
    ap.add_argument("--candidates", help="후보 공고 CSV(notice_id, source 열)")
    ap.add_argument("--n", type=int, default=10, help="다음 라벨 후보 수(종류마다)")
    ap.add_argument("--seed", type=int, default=20261204)
    ap.add_argument("--out", help="결과 JSON 경로(선택)")
    a = ap.parse_args()
    rep = report([Path(p) for p in a.paths], Path(a.candidates) if a.candidates else None, a.n, a.seed)
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
