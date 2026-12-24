"""사람이 검수한 조건이 판정 엔진에 반영되고, 근거 문장이 원문과 같은지 본다(읽기만 한다).

사용(저장소 최상위 또는 컨테이너 /app에서): python tools/audit_reviewed_reflection.py --out 결과.json
"""
import argparse
import collections
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())
PROFILES = [{"region": "REGION:1100000000", "business_age_years": 2, "pre_founder": False, "founder_age": 34},
            {"region": "REGION:2600000000", "business_age_years": 8, "pre_founder": False, "founder_age": 51},
            {"region": "REGION:4100000000", "pre_founder": True, "founder_age": 27}, {}]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", type=Path, default=Path("data/reviews/requirements/service/reviewed_condition_gold.jsonl"))
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    from api.schemas.eligibility import ApplicantProfile
    from api.services.eligibility import EngineEligibilityService
    s = EngineEligibilityService(use_cleaned=True)
    s._engine._live = False
    rows, ids = [], []
    for line in a.gold.read_text(encoding="utf-8").splitlines():
        g = json.loads(line)
        conds = {c["gold_condition_id"]: c for c in g["gold_conditions"]}
        ids += conds
        in_source = sum(c["raw_text"] in g["source_text"] for c in conds.values())
        results = [s.judge_notice(g["notice_id"], ApplicantProfile(**p)).results for p in PROFILES]
        row = {"notice_id": g["notice_id"], "conditions": len(conds), "in_source": in_source, "whole_complete": g["whole_notice_conditions_complete"]}
        if not all(results):
            rows.append({**row, "judged": False})
            continue
        shown, same, status, verdicts = set(), True, collections.Counter(), []
        for r in results:
            verdicts.append(str(getattr(r[0].verdict, "value", r[0].verdict)))
            for c in r[0].conditions:
                c = c if isinstance(c, dict) else c.model_dump()
                if c["cond_id"] in conds:
                    shown.add(c["cond_id"])
                    same &= c["evidence"] == conds[c["cond_id"]]["raw_text"]
                    status[str(getattr(c["status"], "value", c["status"]))] += 1
        rows.append({**row, "judged": True, "in_engine": len(shown), "evidence_same": same, "status": dict(status), "verdicts": verdicts,
                     "stale": bool((s._engine.by_id.get(g["notice_id"]) or {}).get("review_stale")),
                     "missing": {k: f"{conds[k]['condition_type']}/{conds[k]['field']}" for k in sorted(conds.keys() - shown)}})
    n = lambda k: sum(r.get(k) or 0 for r in rows)  # noqa: E731
    total = {"notices": len(rows), "conditions": n("conditions"), "in_source": n("in_source"), "judged_notices": sum(r["judged"] for r in rows),
             "in_engine": n("in_engine"), "evidence_same_notices": sum(bool(r.get("evidence_same")) for r in rows),
             "stale_notices": sum(bool(r.get("stale")) for r in rows), "stale_conditions": sum(r["conditions"] for r in rows if r.get("stale")),
             "missing_not_stale": dict(collections.Counter(v for r in rows if not r.get("stale") for v in r.get("missing", {}).values())),
             "ids_md5": hashlib.md5(",".join(sorted(ids)).encode()).hexdigest(),
             "eligible_without_complete": sum("ELIGIBLE" in r.get("verdicts", []) and not r["whole_complete"] for r in rows),
             "status": dict(sum((collections.Counter(r.get("status", {})) for r in rows), collections.Counter()))}
    a.out.write_text(json.dumps({"total": total, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(total, ensure_ascii=False))


if __name__ == "__main__":
    main()
