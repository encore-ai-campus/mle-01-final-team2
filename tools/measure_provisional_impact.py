#!/usr/bin/env python3
"""임시 통과(PROVISIONAL_PASS_UNREVIEWED)를 끄면 판정이 얼마나 바뀌는지 잰다(로컬 정리층, 읽기 전용).

서버에는 2026-12-09부터 임시 통과가 켜져 있다(중간발표용, 발표 뒤 검수하고 끄기로 함). 끌 시점을 정하려고
1) 모집 중 공고 중 본문 요건 검수가 끝난 공고와 아닌 공고 수
2) 합성 프로필마다 '조건 충족'이 몇 건이고 그중 임시 통과가 몇 건인지(끄면 '확인 필요'로 내려간다)
3) 임시 통과가 걸리는 공고를 마감 임박 순으로(검수 우선순위 후보)
를 센다. 프로필은 tools/audit_needs_check.py의 합성 시나리오를 그대로 쓴다(실사용자 비율이 아니다).

사용: python tools/measure_provisional_impact.py [--as-of 2026-12-13] [--out 결과.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from audit_needs_check import scenarios
from graphrag import provisional
from graphrag.engine import Engine
from graphrag.evaluator import ELIGIBLE, NEEDS_CHECK


def impact(results: list[dict]) -> dict:
    """한 프로필의 판정 목록(임시 통과 적용 뒤)을 켬/끔으로 나눠 센다."""
    on = Counter(r["verdict"] for r in results)
    prov = [r for r in results if r.get("provisional")]
    off = Counter(on)
    off[ELIGIBLE] -= len(prov)
    off[NEEDS_CHECK] += len(prov)
    return {"on": dict(on), "off": {k: v for k, v in off.items() if v}, "provisional": len(prov),
            "eligible_share_provisional": round(len(prov) / on[ELIGIBLE], 4) if on[ELIGIBLE] else None,
            "provisional_ids": sorted(r["notice_id"] for r in prov)}


def run(as_of: date) -> dict:
    eng = Engine(as_of=as_of)
    listed = [n for n in eng.notices if eng.is_listed(n)]
    review = Counter(n.get("text_requirements") or "none" for n in listed)
    env = {provisional.ENV: "1"}
    per, hits = {}, Counter()
    env_min1 = {**env, provisional.MIN_ENV: "1"}  # 대안: 확인한 조건이 하나 이상일 때만(2026-12-13, 팀 검토 전)
    for name, prof in scenarios(as_of).items():
        raw = _raw(eng, prof)
        res = [provisional.apply(r, env) for r in raw]
        per[name] = impact(res)
        alt = impact([provisional.apply(r, env_min1) for r in raw])
        per[name]["min_satisfied_1"] = {"eligible": alt["on"].get(ELIGIBLE, 0), "provisional": alt["provisional"]}
        hits.update(per[name]["provisional_ids"])
    meta = {n["notice_id"]: n for n in listed}
    for v in per.values():
        v["provisional_ids"] = v["provisional_ids"][:20]
    return {"as_of": as_of.isoformat(), "listed": len(listed), "text_requirements": dict(review),
            "profiles": per,
            "empty_profile_eligible": per.get("empty", {}).get("on", {}).get(ELIGIBLE, 0),
            "review_priority": [{"notice_id": k, "title": meta[k].get("title"), "deadline": meta[k].get("deadline"), "profiles": hits[k]}
                                for k in sorted(hits, key=lambda k: (meta[k].get("deadline") or "9999", -hits[k], k))[:30]]}


def _raw(eng: Engine, prof) -> list[dict]:
    """임시 통과를 적용하기 전 판정(환경변수와 무관하게)."""
    from graphrag.evaluator import evaluate_notice

    return [evaluate_notice(n, prof, eng.rg, today=eng.reference_date) for n in eng.notices if eng.is_listed(n)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    rep = run(a.as_of)
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
