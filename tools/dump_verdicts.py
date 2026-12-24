"""판정 회귀: 지금 폴더의 코드로 판정을 모두 떠서 JSON으로 남긴다. 코드가 다른 두 폴더에서 같은 데이터로 돌려 --diff로 견준다.

사용: python tools/dump_verdicts.py --out a.json [--as-of 2026-12-24] [--cases 정답.jsonl]   (저장소 최상위에서)
     python tools/dump_verdicts.py --diff a.json b.json
"""
import argparse
import collections
import json
import os
import sys
from datetime import date
from pathlib import Path

PROFILES = {
    "서울 2년차": {"region": "REGION:1100000000", "business_age_years": 2, "pre_founder": False, "founder_age": 34},
    "부산 8년차": {"region": "REGION:2600000000", "business_age_years": 8, "pre_founder": False, "founder_age": 51},
    "경기 예비창업": {"region": "REGION:4100000000", "pre_founder": True, "founder_age": 27},
    "빈 조건": {},
}


def dump(out: Path, as_of: str | None, cases: Path | None) -> None:
    sys.path.insert(0, os.getcwd())
    for k in ("PROVISIONAL_PASS_UNREVIEWED", "PROVISIONAL_PASS_MIN_SATISFIED"):
        os.environ.pop(k, None)
    from api.schemas.eligibility import ApplicantProfile, EligibilityRequest
    from api.services.eligibility import EngineEligibilityService
    s = EngineEligibilityService(use_cleaned=True)
    s._engine._live = False
    res = {}
    if cases:
        rows = [json.loads(x) for x in cases.read_text(encoding="utf-8").splitlines() if x.strip()]
        s._engine._as_of = date.fromisoformat(rows[0]["as_of"])
        for c in rows:
            r = s.judge_notice(c["notice_id"], ApplicantProfile(**c["profile_input"])).results[0]
            res[c["case_id"]] = {"verdict": str(getattr(r.verdict, "value", r.verdict)), "reference": c["reference_verdict"]}
    else:
        if as_of:
            s._engine._as_of = date.fromisoformat(as_of)
        for name, p in PROFILES.items():
            req = EligibilityRequest(profile=ApplicantProfile(**p), top=2000, full_list=True, include_other_regions=True)
            for r in s.judge(req).results:
                res[f"{name}|{r.notice_id}"] = {"verdict": str(getattr(r.verdict, "value", r.verdict))}
    out.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    print(out.name, len(res), dict(collections.Counter(v["verdict"] for v in res.values())))


def diff(a: Path, b: Path) -> None:
    x, y = (json.loads(p.read_text(encoding="utf-8")) for p in (a, b))
    both = sorted(x.keys() & y.keys())
    ch = collections.Counter((x[k]["verdict"], y[k]["verdict"]) for k in both if x[k]["verdict"] != y[k]["verdict"])
    print(json.dumps({"both": len(both), "only_a": len(x.keys() - y.keys()), "only_b": len(y.keys() - x.keys()),
                      "same": len(both) - sum(ch.values()), "changed": {f"{i} -> {j}": n for (i, j), n in ch.items()},
                      "changed_ids": [k for k in both if x[k]["verdict"] != y[k]["verdict"]][:80]}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    ap.add_argument("--as-of")
    ap.add_argument("--cases", type=Path)
    ap.add_argument("--diff", nargs=2, type=Path)
    a = ap.parse_args()
    diff(*a.diff) if a.diff else dump(a.out, a.as_of, a.cases)
