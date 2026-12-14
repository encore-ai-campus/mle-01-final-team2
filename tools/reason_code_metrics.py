"""Reason-code set metrics for reviewed, case-aligned evaluations.

Missing reference labels are excluded. An explicitly empty reference is a valid
empty set. Codes are compared after trimming surrounding whitespace; unknown codes are reported, never
renamed or silently discarded.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence


def _codes(value: object, *, field: str, case_id: str) -> tuple[set[str], int]:
    if value is None:
        raise ValueError(f"{field} must be a list when present: {case_id}")
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{field} must be a list: {case_id}")
    result: set[str] = set()
    duplicates = 0
    for code in value:
        if not isinstance(code, str) or not code.strip():
            raise ValueError(f"{field} contains an empty or non-string code: {case_id}")
        normalized = code.strip()
        if normalized in result:
            duplicates += 1
        result.add(normalized)
    return result, duplicates


def evaluate_reason_codes(
    rows: Sequence[Mapping[str, object]],
    *,
    registered_codes: Iterable[str] | None = None,
) -> dict:
    """Evaluate row mappings with case_id, reference_codes and predicted_codes.

    Rows without the reference_codes key are unlabelled and excluded from
    denominators. Empty lists are labelled empty sets. Duplicate case IDs fail.
    Unregistered codes remain literal metric tokens and are separately reported.
    """
    if isinstance(registered_codes, (str, bytes, Mapping)):
        raise ValueError("registered_codes must be an iterable of codes")
    registry = set(registered_codes) if registered_codes is not None else None
    if registry is not None and any(not isinstance(code, str) or not code.strip() for code in registry):
        raise ValueError("registered_codes contains an invalid code")
    seen: set[str] = set()
    per_code: dict[str, Counter[str]] = defaultdict(Counter)
    tp = fp = fn = labelled = exact = duplicates = 0
    missing_labels = 0
    all_ref: set[str] = set()
    all_pred: set[str] = set()
    cases = []
    verdict_reason_cross = Counter()
    verdict_unavailable = 0
    for row in rows:
        case_id = row.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError("case_id is required")
        if case_id in seen:
            raise ValueError(f"Duplicate case_id: {case_id}")
        seen.add(case_id)
        if "predicted_codes" not in row:
            raise ValueError(f"predicted_codes is required: {case_id}")
        predicted, dup_p = _codes(row["predicted_codes"], field="predicted_codes", case_id=case_id)
        duplicates += dup_p
        if "reference_codes" not in row or row["reference_codes"] is None:
            missing_labels += 1
            cases.append({"case_id": case_id, "labelled": False, "scored": False,
                          "exact_set_match": None, "missing_codes": [], "extra_codes": []})
            continue
        reference, dup_r = _codes(row["reference_codes"], field="reference_codes", case_id=case_id)
        duplicates += dup_r
        labelled += 1
        hit, extra, absent = predicted & reference, predicted - reference, reference - predicted
        tp += len(hit); fp += len(extra); fn += len(absent)
        exact += predicted == reference
        all_ref.update(reference); all_pred.update(predicted)
        for code in reference | predicted:
            count = per_code[code]
            count.update({"tp": int(code in hit), "fp": int(code in extra), "fn": int(code in absent)})
        cases.append({"case_id": case_id, "labelled": True, "scored": True,
                      "exact_set_match": predicted == reference,
                      "missing_codes": sorted(absent), "extra_codes": sorted(extra)})
        ref_verdict, pred_verdict = row.get("reference_verdict"), row.get("predicted_verdict")
        if isinstance(ref_verdict, str) and isinstance(pred_verdict, str):
            verdict_reason_cross[(ref_verdict == pred_verdict, predicted == reference)] += 1
        else:
            verdict_unavailable += 1

    code_names = sorted(set(per_code) | (registry if registry is not None else set()))
    code_metrics = {}
    macro_values = {name: [] for name in ("precision", "recall", "f1")}
    for code in code_names:
        c = per_code.get(code, Counter())
        p, r, f = _prf(c["tp"], c["fp"], c["fn"])
        code_metrics[code] = {"tp": c["tp"], "fp": c["fp"], "fn": c["fn"],
                              "precision": p, "recall": r, "f1": f}
        # Macro averages only codes with at least one reference or prediction.
        if code in per_code:
            for name, value in (("precision", p), ("recall", r), ("f1", f)):
                macro_values[name].append(value)
    micro_p, micro_r, micro_f = _prf(tp, fp, fn)
    return {
        "labelled_cases": labelled, "unlabelled_cases_excluded": missing_labels,
        "exact_set_match_rate": exact / labelled if labelled else None,
        "micro": {"precision": micro_p, "recall": micro_r, "f1": micro_f,
                  "tp": tp, "fp": fp, "fn": fn},
        "macro": {name: sum(values) / len(values) if values else None
                  for name, values in macro_values.items()},
        "by_code": code_metrics,
        "missing_code_counts": dict(sorted(Counter(code for c in cases for code in c["missing_codes"]).items())),
        "extra_code_counts": dict(sorted(Counter(code for c in cases for code in c["extra_codes"]).items())),
        "unregistered_codes": sorted((all_ref | all_pred) - registry) if registry is not None else [],
        "verdict_reason_cross_tab": {
            "both_match": verdict_reason_cross[(True, True)],
            "verdict_match_reason_mismatch": verdict_reason_cross[(True, False)],
            "verdict_mismatch_reason_match": verdict_reason_cross[(False, True)],
            "both_mismatch": verdict_reason_cross[(False, False)],
            "verdict_pair_unavailable": verdict_unavailable,
        },
        "duplicate_code_occurrences_ignored": duplicates,
        "cases": cases,
        "policy": {
            "unlabelled_reference": "exclude from all denominators",
            "empty_reference": "valid empty set",
            "empty_prediction": "valid empty set",
            "duplicate_codes": "deduplicate within case and report ignored occurrences",
            "unregistered_codes": "compare literally and report; never invent or remap codes",
            "undefined_precision_recall_f1": "0 when denominator is zero",
            "macro": "mean over codes appearing in at least one labelled reference or prediction",
        },
    }


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1
