"""Compare rule, context, and combined extraction on non-overlapping real notices."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from tools.condition_extractor_context_v1 import CERTIFICATIONS, extract_context_candidates
from tools.extract_condition_candidates import ROOT, extract_one, read

DATA = ROOT / "data/condition_inputs/v1/20261125"
GOLD_MANIFEST = ROOT / "data/goldsets/conditions/v1.1/20261126/final30/development/manifest.json"
DEFAULT_OUT = ROOT / "data/eval/condition_review_30_20261207"
METHODS = ("A_RULE", "B_CONTEXT", "C_COMBINED")


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _anchor(text: str, evidence: str, label: str) -> tuple[int, int] | None:
    if not evidence or not label or label not in evidence:
        return None
    at = text.find(evidence)
    if at < 0:
        return None
    start = at + evidence.find(label)
    return start, start + len(label)


def _proxy_annotation(ref: dict[str, Any], row: dict[str, Any]) -> dict[str, Any] | None:
    """Create a deliberately weak, evidence-anchored suggestion; never call it reviewed Gold."""
    attr, value = ref.get("attribute"), ref.get("normalized_value") or {}
    text, evidence = row.get("raw_text", ""), ref.get("evidence_text") or ""
    if not evidence or evidence not in text or not isinstance(value, dict):
        return None
    field = operator = unit = None
    normalized = None
    label = value.get("label")
    if attr == "company_size" and isinstance(label, str):
        field, operator, normalized, label = "BUSINESS_TYPE", "EQ", label, label
    elif attr == "region" and isinstance(label, str):
        field, operator, normalized = "BUSINESS_LOCATION", "EQ", label
    elif attr in {"business_age", "founder_age"} and isinstance(value.get("value"), (int, float)):
        n = str(int(value["value"]) if float(value["value"]).is_integer() else value["value"])
        unit = value.get("unit") or ("YEAR" if attr == "business_age" else "YEAR")
        unit_re = r"년" if unit == "YEAR" and attr == "business_age" else r"세"
        m = re.search(rf"(?<!\d){re.escape(n)}\s*{unit_re}\s*(이내|이하|미만|이상|초과)", evidence)
        if not m:
            return None
        op = {"이내": "LTE", "이하": "LTE", "미만": "LT", "이상": "GTE", "초과": "GT"}[m.group(1)]
        field = "BUSINESS_AGE" if attr == "business_age" else "APPLICANT_AGE"
        operator, normalized, label = op, value["value"], evidence[m.start():m.end()]
    elif attr == "certification" and isinstance(label, str) and any(label in x or x in label for x in CERTIFICATIONS):
        field, operator, normalized = "CERTIFICATION", "EQ", label
    else:
        return None
    if isinstance(normalized, str):
        anchor = _anchor(text, evidence, normalized)
        if anchor is None:
            return None
        quote = normalized
    else:
        # Numeric anchor includes the value and comparison phrase, not an inferred point span.
        at = text.find(evidence)
        local = evidence.find(label)
        if local < 0:
            return None
        anchor = (at + local, at + local + len(label))
        quote = label
    if anchor is None:
        return None
    return {"condition_type": "ELIGIBILITY", "field": field, "value": normalized,
            "operator": operator, "unit": unit, "raw_text": text[anchor[0]:anchor[1]],
            "evidence_start": anchor[0], "evidence_end": anchor[1],
            "candidate_ref": ref["candidate_ref"], "reference_attribute": attr,
            "review_status": "UNREVIEWED", "annotation_source": "EXACT_SUBSTRING_CANDIDATE_REF_PROXY"}


def _semantic_key(c: dict[str, Any]) -> tuple[Any, ...]:
    return (c.get("condition_type"), c.get("field"), c.get("operator"), canonical(c.get("value")),
            c.get("unit"), canonical(c.get("applicability_scope", c.get("applies_to"))),
            canonical(c.get("reference_date")))


def _combine(row: dict[str, Any], contextual: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Context extraction handles evidence-overlapping field/range corrections. Then deduplicate
    # semantic duplicates only when target and reference-date dimensions also match.
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for condition in contextual:
        key = _semantic_key(condition)
        loc = condition.get("source", {}).get("location", {})
        evidence_ref = {"start_char": loc.get("start_char"), "end_char": loc.get("end_char"),
                        "evidence_text": condition.get("source", {}).get("evidence_text"),
                        "source_field": condition.get("source", {}).get("source_field")}
        if key not in merged:
            item = dict(condition)
            item["merged_evidence_references"] = [evidence_ref]
            merged[key] = item
        else:
            refs = merged[key]["merged_evidence_references"]
            if evidence_ref not in refs:
                refs.append(evidence_ref)
    return list(merged.values())


def _signature(c: dict[str, Any]) -> tuple[Any, ...]:
    return (c.get("condition_type"), c.get("field"), c.get("operator"), canonical(c.get("value")),
            c.get("unit"), c.get("raw_text"))


def _strata(row: dict[str, Any], refs: list[dict[str, Any]]) -> list[str]:
    text = row.get("raw_text") or ""
    flags = []
    if re.search(r"및|또는|중 하나|모두|각각", text): flags.append("COMPOUND_OR_LIST")
    if re.search(r"단,|다만|예외|제외|제외하고", text): flags.append("EXCEPTION_OR_EXCLUSION")
    if re.search(r"\d|년|세|원", text): flags.append("QUANTITATIVE")
    if any(x.get("attribute") == "region" for x in refs): flags.append("REGION_REFERENCE")
    if refs: flags.append("HAS_CANDIDATE_REFERENCES")
    else: flags.append("NO_CANDIDATE_REFERENCES_UNCONFIRMED")
    if not flags: flags.append("SIMPLE_TEXT")
    return flags


def _metric(split: str, method: str, rows: list[dict[str, Any]], predictions: dict[str, dict[str, list[dict[str, Any]]]],
            proxies: dict[str, list[dict[str, Any]]], timings: dict[str, dict[str, float]],
            completeness: str = "ALL") -> dict[str, Any]:
    if completeness != "ALL":
        rows = [r for r in rows if r.get("completeness_status", "UNKNOWN") == completeness]
    tp = fp = fn = eligible_notices = zero = proxy_count = exact_evidence = 0
    by_field: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        nid = row["notice_id"]
        pred = predictions[nid][method]
        gold = proxies.get(nid, [])
        zero += not pred
        if gold:
            eligible_notices += 1
            proxy_count += len(gold)
            gold_sigs = Counter(_signature(g) for g in gold)
            pred_sigs = Counter(_signature(p) for p in pred)
            matched = gold_sigs & pred_sigs
            n_tp = sum(matched.values())
            n_fn = sum((gold_sigs - pred_sigs).values())
            n_fp = sum((pred_sigs - gold_sigs).values())
            tp += n_tp; fn += n_fn; fp += n_fp
            for g in gold:
                by_field[g["field"]]["gold_proxy"] += 1
                if pred_sigs[_signature(g)]:
                    by_field[g["field"]]["tp_proxy"] += 1
                    exact_evidence += 1
        else:
            # There is no negative Gold for this excerpt; unmatched predictions are not scored as FP.
            continue
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2*p*r/(p+r) if p is not None and r is not None and p+r else None
    return {"split": split, "input_completeness": completeness, "method": method, "notice_count": len(rows), "proxy_labeled_notice_count": eligible_notices,
            "proxy_condition_count": proxy_count, "tp_proxy": tp, "fp_proxy": fp, "fn_proxy": fn,
            "precision_proxy": p, "recall_proxy": r, "f1_proxy": f1,
            "zero_candidate_notices": zero, "zero_candidate_rate": zero / len(rows) if rows else None,
            "exact_evidence_proxy_matches": exact_evidence,
            "execution_seconds": sum(timings[r["notice_id"]][method] for r in rows),
            "condition_type_metrics_json": canonical({k: dict(v) for k, v in by_field.items()}),
            "metric_status": "PROVISIONAL_UNREVIEWED_REFERENCE_PROXY", "review_status": "UNREVIEWED"}


def run(output_dir: Path = DEFAULT_OUT) -> dict[str, Any]:
    rows = list(read(DATA / "extraction_inputs.jsonl"))
    row_by_id = {r["notice_id"]: r for r in rows}
    samples = list(read(DATA / "representative_samples.jsonl"))
    sample_by_id = {r["notice_id"]: r for r in samples}
    gold_ids = set(json.loads(GOLD_MANIFEST.read_text(encoding="utf-8"))["notice_ids"])
    dev_ids = {r["notice_id"] for r in samples if r["split"] == "DEVELOPMENT"}
    eval_ids = {r["notice_id"] for r in samples if r["split"] == "EVALUATION"}
    dev = sorted(dev_ids - gold_ids)
    val = sorted(eval_ids - gold_ids)
    if set(dev) & gold_ids or set(val) & gold_ids:
        raise ValueError("Existing 30 evaluation notices must be excluded")
    if len(dev) != 50 or len(val) != 20 or (dev_ids & eval_ids):
        raise ValueError("Pinned historical sample split is incomplete or overlapping")
    for ids in (dev, val):
        sources = Counter(sample_by_id[n]["source_system"] for n in ids)
        if len(set(sources.values())) != 1:
            raise ValueError(f"Source imbalance in split: {sources}")

    refs_by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ref in read(DATA / "candidate_refs.jsonl"):
        if ref["notice_id"] in set(dev) | set(val):
            refs_by_id[ref["notice_id"]].append(ref)
    predictions: dict[str, dict[str, list[dict[str, Any]]]] = {}
    timings: dict[str, dict[str, float]] = {}
    proxies: dict[str, list[dict[str, Any]]] = {}
    output_rows = []
    for split, ids in (("DEVELOPMENT", dev), ("VALIDATION", val)):
        for nid in ids:
            row = row_by_id[nid]
            started = time.perf_counter(); a = extract_one(row); a_time = time.perf_counter() - started
            started = time.perf_counter(); b = extract_context_candidates(row, include_existing=False); b_time = time.perf_counter() - started
            started = time.perf_counter(); c = _combine(row, extract_context_candidates(row, include_existing=True)); c_time = time.perf_counter() - started
            predictions[nid] = {"A_RULE": a, "B_CONTEXT": b, "C_COMBINED": c}
            timings[nid] = {"A_RULE": a_time, "B_CONTEXT": b_time, "C_COMBINED": c_time}
            proxy_labels = []
            exact_ref_count = 0
            unscorable_refs = 0
            ref_audit = []
            for ref in refs_by_id.get(nid, []):
                ev = ref.get("evidence_text") or ""
                excerpt = row.get("raw_text", "")
                exact = bool(ev and ev in excerpt)
                if exact:
                    exact_ref_count += 1
                pos = ref.get("source_position")
                pos_exact = bool(exact and isinstance(pos, int) and 0 <= pos <= len(excerpt)-len(ev)
                                 and excerpt[pos:pos+len(ev)] == ev)
                ref_audit.append({"candidate_ref": ref.get("candidate_ref"),
                                  "attribute": ref.get("attribute"),
                                  "source_position": pos,
                                  "evidence_exact_in_excerpt": exact,
                                  "source_position_round_trips_in_excerpt": pos_exact,
                                  "position_status": ("POSITION_ROUND_TRIP" if pos_exact else
                                      "POSITION_OUTSIDE_EXCERPT" if isinstance(pos, int) and (pos < 0 or pos+len(ev) > len(excerpt)) else
                                      "POSITION_TEXT_MISMATCH" if exact and isinstance(pos, int) else
                                      "SOURCE_OR_SPAN_UNAVAILABLE" if not exact else "POSITION_UNKNOWN")})
                label = _proxy_annotation(ref, row)
                if label:
                    proxy_labels.append(label)
                elif exact:
                    unscorable_refs += 1
            # Deduplicate identical proxy annotations without merging different fields/values/units.
            proxy_unique = {}
            for label in proxy_labels:
                proxy_unique.setdefault(_signature(label), label)
            proxies[nid] = list(proxy_unique.values())
            input_row = {
                "record_type": "NOTICE_COMPARISON", "notice_id": nid, "source_system": row["source_system"],
                "split": split, "input_completeness": row.get("completeness_status", "UNKNOWN"),
                "source_text_length": len(row.get("raw_text") or ""), "source_text": row.get("raw_text"),
                "strata": _strata(row, refs_by_id.get(nid, [])),
                "reference_review_status": "UNREVIEWED",
                "candidate_reference_count": len(refs_by_id.get(nid, [])),
                "candidate_reference_exact_substring_count": exact_ref_count,
                "candidate_reference_unscorable_count": unscorable_refs,
                "candidate_reference_position_roundtrip_count": sum(x["source_position_round_trips_in_excerpt"] for x in ref_audit),
                "candidate_reference_audit": ref_audit,
                "proxy_annotation_count": len(proxies[nid]),
                "proxy_annotations": proxies[nid],
                "predictions": {method: predictions[nid][method] for method in METHODS},
                "candidate_ref_source_position_policy": "NOT_USED_AS_EXCERPT_OFFSET",
            }
            output_rows.append(input_row)
    output_dir.mkdir(parents=True, exist_ok=True)
    pred_path = output_dir / "context_extraction_predictions.jsonl"
    pred_path.write_text("".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in output_rows), encoding="utf-8", newline="\n")

    metric_rows = []
    for split, ids in (("DEVELOPMENT", dev), ("VALIDATION", val)):
        split_rows = [row_by_id[n] for n in ids]
        completeness_groups = ["ALL"] + sorted({r.get("completeness_status", "UNKNOWN") for r in split_rows})
        for group in completeness_groups:
            for method in METHODS:
                metric_rows.append(_metric(split, method, split_rows, predictions, proxies, timings, group))
    metrics = metric_rows
    metrics_path = output_dir / "context_extraction_metrics.csv"
    with metrics_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(metrics[0]))
        writer.writeheader(); writer.writerows(metrics)
    return {"development_ids": dev, "validation_ids": val, "rows": output_rows, "metrics": metrics,
            "hashes": {"extraction_inputs": sha(DATA / "extraction_inputs.jsonl"),
                       "candidate_refs": sha(DATA / "candidate_refs.jsonl"),
                       "representative_samples": sha(DATA / "representative_samples.jsonl")},
            "outputs": [str(pred_path), str(metrics_path)]}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    result = run(args.output_dir)
    print(json.dumps({"development_count": len(result["development_ids"]),
                      "validation_count": len(result["validation_ids"]),
                      "metrics": result["metrics"], "outputs": result["outputs"]}, ensure_ascii=True, indent=2))
