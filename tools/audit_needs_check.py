"""Local snapshot diagnostic; synthetic scenarios, not observed user rates or accuracy.

Does not attach evaluation labels, complete reviews, mutate notices, or contact services.
Reason categories are diagnostic heuristics over evaluator explanations; raw reasons remain
in the output so unclassified or mixed explanations can be inspected.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from graphrag.engine import Engine  # noqa: E402
from graphrag.evaluator import Profile, evaluate_notice  # noqa: E402
from graphrag import gold_bridge  # noqa: E402


def unknown_kind(reason: str) -> str:
    """First matching category; ambiguous explanations remain explicitly mixed."""
    if "미입력·미해소" in reason:
        return "MIXED_REGION_UNCERTAINTY"
    if "평가 규칙 없는" in reason:
        return "UNSUPPORTED_CONDITION"
    if "다른 기준일" in reason:
        return "PROFILE_DATE_REQUIRED"
    if "기준일을 확인하거나 계산" in reason:
        return "NOTICE_REFERENCE_DATE_UNRESOLVED"
    if any(s in reason for s in ("검수 전", "사전에서 확인", "지역 코드", "상위 지역", "공고의 지역보다", "자동으로 확정하지 못함")):
        return "REGION_RESOLUTION_OR_REVIEW"
    if any(s in reason for s in ("유효기간", "신청 전에", "확인서를 받아")):
        return "CERTIFICATE_CHECK"
    if any(s in reason for s in ("미입력", "입력 없음", "판정 입력", "보유 여부")):
        return "PROFILE_MISSING"
    if any(s in reason for s in ("경계", "기준일", "±")):
        return "BOUNDARY_OR_REFERENCE_DATE"
    if any(s in reason for s in ("옵션", "모호", "정보를 주지")):
        return "AMBIGUOUS_SOURCE_OPTIONS"
    return "OTHER_REQUIRES_INSPECTION"


def blockers(result: dict) -> set[str]:
    """Nonexclusive blockers. Ignore unknown leaves inside a satisfied OR requirement."""
    if result["verdict"] != "NEEDS_CHECK":
        return set()
    reasons = set(result.get("reasons", []))
    out = reasons - {"UNKNOWN_CONDITION"}
    active = {cid for r in result.get("requirements", [])
              if r["status"] == "UNKNOWN" or (r.get("source") != "gold" and r.get("logic") == "AND")
              for cid in r["cond_ids"]}
    by_id = {c.cond_id: c for c in result["conditions"]}
    for cid in active:
        c = by_id.get(cid)
        if c and c.status == "UNKNOWN":
            out.add(unknown_kind(c.reason))
    for r in result.get("requirements", []):
        if r["status"] != "UNKNOWN":
            continue
        leaves = [by_id[cid] for cid in r["cond_ids"] if cid in by_id]
        if leaves and all(c.status == "SATISFIED" for c in leaves) and r.get("logic_basis") == "assumed":
            out.add("ASSUMED_LOGIC")
    if "UNKNOWN_CONDITION" in reasons and not active:
        out.add("UNKNOWN_WITHOUT_REQUIREMENT_TRACE")
    return out or {"UNCLASSIFIED_BLOCKER"}


def scenarios(as_of: date) -> dict[str, Profile]:
    # Stable generic contrasts. Do not adapt inputs to an individual notice or label.
    common = dict(pre_founder=False, applicant_type="일반기업", sme_status="certified",
                  sme_cert_valid_until=f"{as_of.year + 1}-03-31", business_types=[],
                  certifications=[], employees=5, revenue_krw=100_000_000)
    numeric = Profile(region="REGION:1100000000", business_age_years=3, founder_age=35, **common)
    dated = {**asdict(numeric), "business_start_date": f"{as_of.year - 3}-{as_of:%m-%d}",
             "birth_date": f"{as_of.year - 35}-{as_of:%m-%d}"}
    return {"empty": Profile(), "seoul_numeric": numeric, "seoul_dates": Profile(**dated),
            "busan_dates": Profile(**{**dated, "region": "REGION:2600000000"}),
            "pre_founder_seoul": Profile(region="REGION:1100000000", pre_founder=True,
                                         applicant_type="예비창업자", birth_date=dated["birth_date"])}


def run(as_of: date) -> dict:
    eng = Engine(as_of=as_of)
    listed = [n for n in eng.notices if eng.is_listed(n)]
    source_files = [Path(__file__), ROOT / "tools/graphrag/evaluator.py",
                    ROOT / "tools/graphrag/gold_bridge.py", ROOT / "tools/graphrag/engine.py"]
    def hashes():
        return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in source_files}
    before = hashes()
    sections: dict[str, set] = {}
    for c in eng.chunks:
        sections.setdefault(c["notice_id"], set()).add(c.get("section", "").split("@")[0])
    coverage = {}
    for name, ns in (("all", eng.notices), ("listed", listed)):
        coverage[name] = {"notices": len(ns), "by_source": dict(Counter(n["source"] for n in ns)),
            "text_requirements": dict(Counter(n.get("text_requirements", "unparsed") for n in ns)),
            "with_body_requirements": sum(bool(n.get("gold_requirements")) for n in ns),
            "body_requirement_count": sum(bool(g.get("conditions")) for n in ns for g in n.get("gold_requirements", [])),
            "body_condition_count": sum(len(g["conditions"]) for n in ns for g in n.get("gold_requirements", [])),
            "stale_reviews": sum(bool(n.get("review_stale")) for n in ns),
            "with_eligibility_sections": sum(bool(sections.get(n["notice_id"], set()) & {"eligibility_api", "att_eligibility", "att_exclusion"}) for n in ns),
            "with_attachment_eligibility_sections": sum(bool(sections.get(n["notice_id"], set()) & {"att_eligibility", "att_exclusion"}) for n in ns)}
    details, all_results = {}, {}
    for name, prof in scenarios(as_of).items():
        results = [evaluate_notice(n, prof, eng.rg, today=as_of) for n in listed]
        all_results[name] = results
        counts, combos, texts, attrs, examples = Counter(), Counter(), Counter(), Counter(), {}
        for r in results:
            bs = blockers(r)
            counts.update(bs)
            if bs:
                combos[" + ".join(sorted(bs))] += 1
                for b in sorted(bs):
                    examples.setdefault(b, [])
                    if len(examples[b]) < 3:
                        examples[b].append(r["notice_id"])
            for c in r["conditions"]:
                if c.status == "UNKNOWN":
                    texts[c.reason] += 1
                    attrs[c.attribute] += 1
        # Match default region filtering through the production query path, not a copy.
        query = eng.query(prof, top=1)
        details[name] = {"profile": asdict(prof), "all_listed_verdicts": dict(Counter(r["verdict"] for r in results)),
            "default_query_after_region_filter": {k: query[k] for k in ("counts", "evaluated", "candidates", "region_filter")},
            "blocker_notice_counts_nonexclusive": dict(counts.most_common()),
            "blocker_combinations_exclusive": dict(combos.most_common()),
            "unknown_leaf_attributes_including_nonblocking": dict(attrs.most_common()),
            "unknown_leaf_reasons_including_nonblocking": dict(texts.most_common()), "examples": examples,
            "sole_review_gate_with_other_checks_passing": sum(blockers(r) == {"REQ_UNPARSED"} for r in results),
            "no_evaluated_conditions": sum(not r["conditions"] for r in results)}
    queue = gold_bridge.SERVICE_ROOT / "queue.jsonl"
    queue_status = Counter()
    if queue.exists():
        for line in queue.read_text(encoding="utf-8").splitlines():
            if line.strip():
                queue_status[json.loads(line).get("review_status", "UNKNOWN")] += 1
    transitions = Counter(f"{a['verdict']} -> {b['verdict']}" for a, b in
                          zip(all_results["seoul_numeric"], all_results["seoul_dates"], strict=True))
    body = [c for n in listed for g in n.get("gold_requirements", []) for c in g["conditions"]]
    return {"as_of": str(as_of), "snapshot": (ROOT / "data/cleaned/LATEST").read_text().strip(),
            "scope": "Local snapshot, generic synthetic profiles. No production user frequency or accuracy claim.",
            "counting": "Blockers overlap per NEEDS_CHECK notice; combinations are exclusive. Unknown leaves also include nonblocking OR branches.",
            "source_sha256": before, "source_unchanged": hashes() == before,
            "coverage": coverage, "listed_body_conditions": {"by_attribute": dict(Counter(c["attribute"] for c in body)),
                "unsupported_by_attribute": dict(Counter(c["attribute"] for c in body if c["value"].get("unsupported")))},
            "numeric_to_dates_transitions": dict(transitions),
            "service_review_queue": {"exists": queue.exists(), "statuses": dict(queue_status),
            "loaded_service_review_notices": len(gold_bridge.load(gold_bridge.SERVICE_ROOT, ("service",)))},
            "scenarios": details}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--as-of", type=date.fromisoformat, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    result = run(args.as_of)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"coverage": result["coverage"], "scenarios": {k: {x: v[x] for x in
        ("all_listed_verdicts", "blocker_notice_counts_nonexclusive", "sole_review_gate_with_other_checks_passing")}
        for k, v in result["scenarios"].items()}}, ensure_ascii=False))
    return 0 if result["source_unchanged"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
