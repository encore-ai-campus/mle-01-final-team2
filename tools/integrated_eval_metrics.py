"""Condition, retrieval and citation metrics for E2E Metric Contract v2.

Uses retrieval_eval.metrics for its existing judged-document ranking semantics.
No model, database, evaluator engine, or external service is invoked here.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from tools import retrieval_eval

CONDITION_STATES = ("PASS", "FAIL", "UNKNOWN", "HOLD")


def _ratio(n: float, d: int) -> float | None:
    return n / d if d else None


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0}


def _context(case: Mapping[str, Any], row: Mapping[str, Any]) -> tuple[Any, Any, Any]:
    return (row.get("notice_id", case.get("notice_id")),
            row.get("track_id", case.get("track_id")),
            row.get("profile_id", case.get("profile_id")))


def _condition_map(case: Mapping[str, Any], key: str) -> dict[tuple[tuple[Any, ...], str], dict[str, Any]]:
    out = {}
    rows = case.get(key)
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        raise ValueError(f"{key} must be a list: {case.get('case_id')}")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("condition_id"), str) or not row["condition_id"]:
            raise ValueError(f"Invalid {key} condition identity: {case.get('case_id')}")
        state = row.get("status")
        if state not in CONDITION_STATES:
            raise ValueError(f"Invalid condition status {state!r}: {case.get('case_id')}")
        key_ = (_context(case, row), row["condition_id"])
        if key_ in out:
            raise ValueError(f"Duplicate condition ID in context: {key_}")
        out[key_] = row
    return out


def condition_metrics(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    confusion = {g: {p: 0 for p in CONDITION_STATES} for g in CONDITION_STATES}
    by_attribute: dict[str, Counter[str]] = defaultdict(Counter)
    matched = omitted = extra = unknown_ref = unknown_recalled = false_unknown = unsafe_pass = 0
    failed_cases = search_missing_cases = unlabelled_cases = unscorable_cases = 0
    details = []
    for case in cases:
        refs = _condition_map(case, "reference_conditions")
        preds = _condition_map(case, "actual_conditions")
        if "reference_conditions" not in case or case.get("reference_conditions") is None:
            unlabelled_cases += 1
            details.append({"case_id": case.get("case_id"), "status": "UNLABELLED"})
            continue
        search_status = case.get("condition_search_status", "COMPLETED")
        execution = case.get("execution_status", "COMPLETED")
        if execution == "FAILED" or search_status == "FAILED":
            failed_cases += 1
            details.append({"case_id": case.get("case_id"), "status": "EXECUTION_FAILED"})
            continue
        if search_status == "NOT_RUN":
            unscorable_cases += 1
            details.append({"case_id": case.get("case_id"), "status": "NOT_RUN"})
            continue
        if search_status == "NOT_FOUND":
            search_missing_cases += 1
        alignment = case.get("condition_alignment", [])
        mapping: dict[tuple[tuple[Any, ...], str], tuple[tuple[Any, ...], str]] = {}
        used_targets = set()
        for item in alignment:
            if (not isinstance(item, dict) or item.get("approval_status") != "APPROVED"
                    or not isinstance(item.get("alignment_id"), str) or not item["alignment_id"].strip()
                    or not isinstance(item.get("reference_condition_id"), str)
                    or not isinstance(item.get("actual_condition_id"), str)):
                raise ValueError(f"Unapproved or invalid condition alignment: {case.get('case_id')}")
            ctx = tuple(item.get(k, case.get(k)) for k in ("notice_id", "track_id", "profile_id"))
            source = (ctx, item["reference_condition_id"])
            target = (ctx, item["actual_condition_id"])
            if source in mapping or target in used_targets:
                raise ValueError(f"Condition alignment must be one-to-one: {case.get('case_id')}")
            if source not in refs or target not in preds:
                raise ValueError(f"Condition alignment refers to an absent condition: {case.get('case_id')}")
            mapping[source] = target
            used_targets.add(target)
        paired_pred = set()
        case_detail = {"case_id": case.get("case_id"), "status": "SCORED", "omitted_conditions": [],
                       "extra_conditions": [], "condition_mismatches": []}
        # Explicit and implicit matches must jointly be one-to-one.
        targets = [mapping.get(key, key) for key in refs if mapping.get(key, key) in preds]
        if len(targets) != len(set(targets)):
            raise ValueError(f"Condition alignment conflicts with implicit ID match: {case.get('case_id')}")
        for ref_key, ref in refs.items():
            target_key = mapping.get(ref_key, ref_key)
            pred = preds.get(target_key)
            if pred is None:
                omitted += 1
                case_detail["omitted_conditions"].append(ref_key[1])
                if ref["status"] == "UNKNOWN":
                    unknown_ref += 1
                continue
            paired_pred.add(target_key)
            g, p = ref["status"], pred["status"]
            matched += 1
            confusion[g][p] += 1
            attr = str(ref.get("attribute_type") or "UNSPECIFIED")
            by_attribute[attr]["total"] += 1
            by_attribute[attr]["correct"] += g == p
            unknown_ref += g == "UNKNOWN"
            unknown_recalled += g == "UNKNOWN" and p == "UNKNOWN"
            false_unknown += g in {"PASS", "FAIL"} and p == "UNKNOWN"
            unsafe_pass += g == "FAIL" and p == "PASS"
            if g != p:
                case_detail["condition_mismatches"].append({"condition_id": ref_key[1], "reference": g, "actual": p})
        extras = set(preds) - paired_pred
        extra += len(extras)
        case_detail["extra_conditions"] = [key[1] for key in sorted(extras, key=repr)]
        details.append(case_detail)

    state_metrics = {}
    for state in CONDITION_STATES:
        tp = confusion[state][state]
        fp = sum(confusion[g][state] for g in CONDITION_STATES if g != state)
        fn = sum(confusion[state][p] for p in CONDITION_STATES if p != state)
        state_metrics[state] = {**_prf(tp, fp, fn), "tp": tp, "fp": fp, "fn": fn}
    case_den = matched
    correct = sum(confusion[s][s] for s in CONDITION_STATES)
    unknown_count = sum(row.get("status") == "UNKNOWN" for c in cases for row in (c.get("actual_conditions") or []))
    actual_count = sum(len(c.get("actual_conditions") or []) for c in cases)
    known_ref_count = sum(confusion[g][p] for g in ("PASS", "FAIL") for p in CONDITION_STATES)
    return {
        "condition_accuracy": {"numerator": correct,
                               "denominator": case_den, "value": _ratio(correct, case_den)},
        "matched_condition_pairs": matched,
        "confusion_matrix": confusion,
        "state_metrics": state_metrics,
        "attribute_accuracy": {name: {"numerator": count["correct"], "denominator": count["total"],
                                      "value": _ratio(count["correct"], count["total"])}
                               for name, count in sorted(by_attribute.items())},
        "unknown_rate": {"numerator": unknown_count, "denominator": actual_count,
                         "value": _ratio(unknown_count, actual_count)},
        "reference_unknown_recall": {"numerator": unknown_recalled, "denominator": unknown_ref,
                                     "value": _ratio(unknown_recalled, unknown_ref)},
        "false_unknown_rate": {"numerator": false_unknown,
                                "denominator": known_ref_count,
                                "value": _ratio(false_unknown, known_ref_count)},
        "unsafe_fail_as_pass": unsafe_pass,
        "omitted_reference_conditions": omitted,
        "extra_predicted_conditions": extra,
        "evaluation_failures": failed_cases,
        "condition_search_not_found_cases": search_missing_cases,
        "not_run_cases": unscorable_cases,
        "unlabelled_cases_excluded": unlabelled_cases,
        "cases": details,
    }


def retrieval_metrics(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ks = (1, 3, 5, 10)
    sums = {metric: {k: 0.0 for k in ks} for metric in ("hit", "recall", "precision", "mrr", "ndcg")}
    denoms = {metric: {k: 0 for k in ks} for metric in sums}
    duplicate_ids = missing_qrels = no_relevant = failed = zero_results = 0
    failures = []
    query_details = []
    for case in cases:
        qrels = case.get("relevance")
        if not isinstance(qrels, dict):
            missing_qrels += 1
            failures.append({"case_id": case.get("case_id"), "reason": "QRELS_MISSING"})
            continue
        status = case.get("retrieval_status", "SUCCESS")
        if status == "FAILED":
            failed += 1
            ranked = []  # Failed retrieval is retained as an empty result, not dropped.
        else:
            ranked_raw = case.get("retrieved_ids", [])
            if not isinstance(ranked_raw, list):
                raise ValueError(f"retrieved_ids must be a list: {case.get('case_id')}")
            ranked = []
            seen = set()
            for rid in ranked_raw:
                if not isinstance(rid, str) or not rid:
                    raise ValueError(f"Invalid retrieval ID: {case.get('case_id')}")
                if rid in seen:
                    duplicate_ids += 1
                    continue
                seen.add(rid)
                ranked.append(rid)
        if not ranked:
            zero_results += 1
        judged = {rid: rel for rid, rel in qrels.items() if rel is not None}
        if not judged:
            missing_qrels += 1
            failures.append({"case_id": case.get("case_id"), "reason": "NO_JUDGED_RELEVANCE_LABELS"})
            continue
        relevant_count = sum(rel >= 1 for rel in judged.values())
        if relevant_count == 0:
            no_relevant += 1
        detail = {"case_id": case.get("case_id"), "retrieval_status": status, "ranked_ids": ranked,
                  "judged_relevant_count": relevant_count, "search_failed": status == "FAILED"}
        judged_ranked = [rid for rid in ranked if qrels.get(rid) is not None]
        for k in ks:
            # Preserve retrieval_eval.metrics semantics: unjudged items are
            # omitted from rank order; P@K uses fixed K; nDCG gain is 2^rel-1.
            base = retrieval_eval.metrics(ranked, qrels, k5=k, k10=k)
            found = any(qrels[rid] >= 1 for rid in judged_ranked[:k])
            reciprocal = next((1 / rank for rank, rid in enumerate(judged_ranked[:k], 1)
                               if qrels.get(rid) is not None and qrels[rid] >= 1), None)
            values = {"hit": float(found), "precision": base["p@5"], "recall": base["recall@5"],
                      "ndcg": base["ndcg@10"], "mrr": reciprocal}
            for name, value in values.items():
                if value is not None:
                    sums[name][k] += value
                    denoms[name][k] += 1
            detail[f"hit@{k}"] = found
            detail[f"precision@{k}"] = base["p@5"]
            detail[f"recall@{k}"] = base["recall@5"]
            detail[f"ndcg@{k}"] = base["ndcg@10"]
            detail[f"mrr@{k}"] = reciprocal
        query_details.append(detail)
    metrics = {}
    for name in sums:
        for k in ks:
            denom = denoms[name][k]
            metrics[f"{name}@{k}"] = {"numerator": sums[name][k], "denominator": denom,
                                      "value": _ratio(sums[name][k], denom)}
    return {"metrics": metrics, "evaluated_queries": len(query_details), "duplicate_result_ids_ignored": duplicate_ids,
            "retrieval_failures_included_as_empty": failed, "empty_result_queries": zero_results,
            "queries_without_judged_qrels": missing_qrels, "queries_without_relevant_target": no_relevant,
            "excluded_reasons": dict(Counter(row["reason"] for row in failures)),
            "unscored_cases": failures, "cases": query_details}


def citation_metrics(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    actual_n = valid_n = present_n = invalid_n = 0
    ref_tp = ref_pred = ref_gold = ref_cases = no_ref = unapproved_ref = 0
    missing_evidence = decisions = evidence_less = structurally_uncheckable = duplicate_actual = 0
    details = []
    for case in cases:
        actual_raw = case.get("actual_citation_ids", []) or []
        refs_raw = case.get("reference_citation_ids")
        retrieved = {x["id"] for x in case.get("search_result_ids", []) if isinstance(x, dict) and isinstance(x.get("id"), str)}
        known_raw = case.get("known_citation_ids")
        known = set(known_raw) if isinstance(known_raw, list) else retrieved
        actual_list = []
        seen = set()
        for cid in actual_raw:
            if cid in seen:
                duplicate_actual += 1
                continue
            seen.add(cid)
            actual_list.append(cid)
        actual = set(actual_list)
        search_known = case.get("retrieval_status", "SUCCESS") != "FAILED"
        if actual and not search_known:
            structurally_uncheckable += len(actual)
        checkable = actual if search_known else set()
        actual_n += len(checkable)
        valid = checkable & known
        present = checkable & retrieved
        valid_n += len(valid)
        present_n += len(present)
        invalid_n += len(checkable - known)
        row = {"case_id": case.get("case_id"), "citation_count": len(actual),
               "valid_ids": sorted(valid), "in_search_results": sorted(present),
               "invalid_ids": sorted(checkable - known), "reference_scored": False,
               "missing_reference_evidence": []}
        # Null/missing/empty approved reference means no gold evidence for
        # reference matching; structural checks above remain reportable.
        if not refs_raw:
            no_ref += 1
        elif case.get("reference_citation_status") != "APPROVED":
            unapproved_ref += 1
        else:
            refs = set(refs_raw)
            ref_cases += 1
            ref_gold += len(refs)
            ref_pred += len(actual)
            ref_tp += len(actual & refs)
            missing = refs - actual
            missing_evidence += len(missing)
            row["reference_scored"] = True
            row["missing_reference_evidence"] = sorted(missing)
            row["reference_extra_ids"] = sorted(actual - refs)
        verdict = case.get("actual_verdict")
        if verdict in {"ELIGIBLE", "NOT_ELIGIBLE"} and search_known:
            decisions += 1
            evidence_less += not bool(present)
        details.append(row)
    return {
        "id_validity": {"numerator": valid_n, "denominator": actual_n, "value": _ratio(valid_n, actual_n)},
        "search_result_presence": {"numerator": present_n, "denominator": actual_n, "value": _ratio(present_n, actual_n)},
        "invalid_citation_id_rate": {"numerator": invalid_n, "denominator": actual_n, "value": _ratio(invalid_n, actual_n)},
        "reference_precision": {"numerator": ref_tp, "denominator": ref_pred, "value": _ratio(ref_tp, ref_pred), "scored_cases": ref_cases},
        "reference_recall": {"numerator": ref_tp, "denominator": ref_gold, "value": _ratio(ref_tp, ref_gold), "scored_cases": ref_cases},
        "missing_required_evidence_rate": {"numerator": missing_evidence, "denominator": ref_gold, "value": _ratio(missing_evidence, ref_gold)},
        "decisions_without_grounded_citation": {"numerator": evidence_less, "denominator": decisions,
                                                 "value": _ratio(evidence_less, decisions)},
        "cases_without_reference_evidence_excluded": no_ref,
        "cases_with_unapproved_reference_evidence_excluded": unapproved_ref,
        "citation_ids_uncheckable_due_to_retrieval_failure": structurally_uncheckable,
        "duplicate_actual_citation_ids_ignored": duplicate_actual,
        "cases": details,
    }


def evaluate_integrated(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {"report_version": "e2e-evaluation-report-v1",
            "conditions": condition_metrics(cases),
            "retrieval": retrieval_metrics(cases),
            "citations": citation_metrics(cases),
            "composite_score": None}
