"""Offline condition-extraction diagnostics layered beside the frozen v1.1 evaluator.

This module reads saved outputs only. It does not call a provider, change the
Metric Contract v2 schema, or write back to evaluation inputs.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from tools.evaluate_condition_pipeline_v11 import (
    _common_value,
    common_differences,
    compare_notice_logic,
    match_notice,
    prf,
)

TECHNICAL_FAILURE_TYPES = (
    "JSON_PARSE_ERROR",
    "SCHEMA_VALIDATION_ERROR",
    "OUTPUT_TRUNCATED",
    "EMPTY_RESPONSE",
    "API_ERROR",
    "UNSUPPORTED_SCHEMA",
)
FIELD_METRICS = {"attribute": "field", "operator": "operator", "value": "value"}
KNOWN_OBSERVATION_STATES = {"PASS", "FAIL", "NOT_EVALUATED"}


CAUSE_CODES = {
    "INPUT_INCOMPLETE", "INPUT_EMPTY", "NO_CANDIDATE_REFERENCE", "NO_RULE_MATCH",
    "ATTRIBUTE_UNRESOLVED", "NORMALIZATION_FAILED", "SCHEMA_VALIDATION_FAILED",
    "EVIDENCE_INVALID", "DUPLICATE_REMOVED", "FILTERED_OUT", "UNKNOWN_CAUSE",
}


def _condition_validator(root: Path):
    from jsonschema import Draft202012Validator, FormatChecker
    from referencing import Registry, Resource

    schema_dir = root / "schemas/conditions"
    resources = []
    condition_schema = json.loads((schema_dir / "condition-v1.schema.json").read_text(encoding="utf-8"))
    for path in schema_dir.glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return Draft202012Validator(condition_schema,
                                registry=Registry().with_resources(resources),
                                format_checker=FormatChecker())


def diagnose_rows(rows: Iterable[dict[str, Any]], references: Iterable[dict[str, Any]], *, root: Path,
                  extractor=None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run the unchanged extractor and describe observed stages; never filters predictions."""
    if extractor is None:
        from tools.extract_condition_candidates import extract_one
        extractor = extract_one
    refs_by_notice: dict[str, list[dict[str, Any]]] = {}
    for ref in references:
        refs_by_notice.setdefault(ref["notice_id"], []).append(ref)
    validator = _condition_validator(root)
    diagnostics, predictions = [], []
    for row in rows:
        stage: dict[str, Any] = {}
        candidates = extractor(row, diagnostics=stage)
        predictions.extend(candidates)
        errors = [list(validator.iter_errors(c)) for c in candidates]
        invalid_schema = sum(bool(e) for e in errors)
        invalid_evidence = 0
        text = row.get("raw_text") or ""
        for candidate in candidates:
            src = candidate.get("source") or {}
            loc = src.get("location") or {}
            start, end = loc.get("start_char"), loc.get("end_char")
            if (not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start
                    or end > len(text) or text[start:end] != src.get("evidence_text")
                    or text[start:end] != candidate.get("raw_text")):
                invalid_evidence += 1
        evidence = row.get("evidence") or []
        evidence_labels = [f"{item.get('path', '')} {item.get('source_kind', '')}".upper() for item in evidence]
        completeness = row.get("completeness_status", "UNKNOWN")
        codes = []
        if not text.strip():
            codes.append("INPUT_EMPTY")
        if completeness not in {"COMPLETE", "CONFIRMED_COMPLETE"}:
            codes.append("INPUT_INCOMPLETE")
        if not refs_by_notice.get(row["notice_id"]):
            codes.append("NO_CANDIDATE_REFERENCE")
        if stage["rule_detection_count"] == 0 and text.strip():
            codes.append("NO_RULE_MATCH")
        if stage["attribute_unresolved_count"]:
            codes.append("ATTRIBUTE_UNRESOLVED")
        if stage["normalization_failed_count"]:
            codes.append("NORMALIZATION_FAILED")
        if invalid_schema:
            codes.append("SCHEMA_VALIDATION_FAILED")
        if invalid_evidence:
            codes.append("EVIDENCE_INVALID")
        if stage["duplicate_removed_count"]:
            codes.append("DUPLICATE_REMOVED")
        if stage["filtering_dropped_count"]:
            codes.append("FILTERED_OUT")
        if not candidates and not codes:
            codes.append("UNKNOWN_CAUSE")
        stage.update({
            "notice_id": row["notice_id"], "source_system": row.get("source_system"),
            "input_completeness": completeness, "source_text_length": len(text),
            "extraction_status": "CANDIDATES_EMITTED" if candidates else ("INPUT_EMPTY" if not text.strip() else "NO_CANDIDATE"),
            "attachment_evidence_status": "PRESENT" if any("ATTACHMENT" in label for label in evidence_labels) else ("ABSENT_IN_INPUT" if evidence else "UNKNOWN"),
            "external_evidence_status": "PRESENT" if any("EXTERNAL" in label or "LAW" in label for label in evidence_labels) else ("ABSENT_IN_INPUT" if evidence else "UNKNOWN"),
            "candidate_reference_count": len(refs_by_notice.get(row["notice_id"], [])),
            "schema_validation_failed_count": invalid_schema, "evidence_invalid_count": invalid_evidence,
            "diagnostic_cause_codes": codes,
            "diagnostic_notes": ["NO_CANDIDATE_REFERENCE is an upstream observation; extract_one does not require references.",
                                 "Filtering stage is not implemented in extract_one; zero dropped is not an inferred filter result."],
        })
        diagnostics.append(stage)
    return diagnostics, predictions


def write_diagnostics(rows: list[dict[str, Any]], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    jsonl_path, csv_path = out / "extraction_diagnostics.jsonl", out / "extraction_stage_summary.csv"
    jsonl_path.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows),
                          encoding="utf-8", newline="\n")
    numeric = ("input_condition_text_count", "candidate_reference_count", "rule_detection_count",
               "attribute_classification_success_count", "attribute_unresolved_count",
               "normalization_success_count", "normalization_failed_count", "filtering_dropped_count",
               "duplicate_removed_count", "schema_validation_failed_count", "evidence_invalid_count",
               "final_candidate_count")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["stage_or_cause", "count", "notices", "interpretation"])
        for key in numeric:
            writer.writerow([key, sum(int(row.get(key, 0)) for row in rows), len(rows), "observed aggregate"])
        counts = Counter(code for row in rows for code in row.get("diagnostic_cause_codes", []))
        for code in sorted(CAUSE_CODES):
            writer.writerow([code, counts[code], len(rows), "notice count; codes may co-occur"])
    return jsonl_path, csv_path


def _ratio(numerator: int, denominator: int, *, reason: str) -> dict[str, Any]:
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None,
            "status": "DEFINED" if denominator else reason}


def _unique_index(rows: list[dict[str, Any]], key: str, label: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        value = row.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"{label} row is missing {key}")
        if value in result:
            raise ValueError(f"Duplicate {key} in {label}: {value}")
        result[value] = row
    return result


def _prediction_index(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        notice_id = row.get("notice_id")
        if not isinstance(notice_id, str) or not notice_id:
            raise ValueError("Prediction row is missing notice_id")
        result[notice_id].append(row)
    return result


def _condition_scores(gold_rows: list[dict[str, Any]], predictions: list[dict[str, Any]]) -> dict[str, Any]:
    by_prediction = _prediction_index(predictions)
    totals = Counter()
    for row in gold_rows:
        gold = row.get("gold_conditions", []) + row.get("missed_condition_candidates", [])
        predicted = by_prediction.get(row["notice_id"], [])
        matched = match_notice(gold, predicted)
        totals["tp"] += matched["metrics"]["tp"]
        totals["fp"] += matched["metrics"]["fp"]
        totals["fn"] += matched["metrics"]["fn"]
    return {**totals, **prf(totals["tp"], totals["fp"], totals["fn"]),
            "case_count": len(gold_rows)}


def _field_accuracy(gold_rows: list[dict[str, Any]], predictions: list[dict[str, Any]]) -> dict[str, Any]:
    by_prediction = _prediction_index(predictions)
    counts = {name: Counter() for name in FIELD_METRICS}
    for row in gold_rows:
        gold_conditions = row.get("gold_conditions", []) + row.get("missed_condition_candidates", [])
        matches = match_notice(gold_conditions, by_prediction.get(row["notice_id"], []))
        for pair in matches["pairs"]:  # Existing v1.1 one-to-one FULL and PARTIAL alignments.
            gold, predicted = pair["gold"], pair["prediction"]
            differences = set(common_differences(gold, predicted))
            for metric, field in FIELD_METRICS.items():
                gold_value = _common_value(gold, field)
                if gold_value is None or gold_value == "UNKNOWN":
                    continue
                counts[metric]["compared"] += 1
                counts[metric]["correct"] += field not in differences
    return {
        metric: {"correct": count["correct"], "compared": count["compared"],
                 "accuracy": count["correct"] / count["compared"] if count["compared"] else None,
                 "status": "DEFINED" if count["compared"] else "NO_ALIGNED_KNOWN_GOLD_VALUES",
                 "denominator_basis": "one-to-one FULL or PARTIAL v1.1 matched pairs with a known gold field"}
        for metric, count in counts.items()
    }


def _logic_accuracy(gold_rows: list[dict[str, Any]], predictions: list[dict[str, Any]],
                    logic_gold_rows: list[dict[str, Any]] | None,
                    logic_predictions: list[dict[str, Any]] | None) -> dict[str, Any]:
    if logic_gold_rows is None or logic_predictions is None:
        return {"status": "NOT_MEASURED_INPUTS_MISSING", "correct_groups": None,
                "gold_groups": None, "accuracy": None}
    gold_logic = _unique_index(logic_gold_rows, "notice_id", "logic gold")
    pred_logic = _unique_index(logic_predictions, "notice_id", "logic predictions")
    predictions_by_notice = _prediction_index(predictions)
    notice_ids = {row["notice_id"] for row in gold_rows}
    if set(gold_logic) != notice_ids:
        raise ValueError("Logic gold notice IDs must exactly match condition gold notice IDs")
    logic_totals = Counter()
    for row in gold_rows:
        notice_id = row["notice_id"]
        gold_conditions = row.get("gold_conditions", []) + row.get("missed_condition_candidates", [])
        matches = match_notice(gold_conditions, predictions_by_notice.get(notice_id, []))
        logical = compare_notice_logic(gold_logic[notice_id], pred_logic.get(notice_id, {}), matches["id_map"])
        accuracy = logical["operator_accuracy"]
        logic_totals["correct_groups"] += accuracy["correct_groups"]
        logic_totals["gold_groups"] += accuracy["gold_groups"]
    return {"status": "DEFINED" if logic_totals["gold_groups"] else "NO_GOLD_AND_OR_GROUPS",
            "correct_groups": logic_totals["correct_groups"], "gold_groups": logic_totals["gold_groups"],
            "accuracy": (logic_totals["correct_groups"] / logic_totals["gold_groups"]
                         if logic_totals["gold_groups"] else None),
            "definition": "existing v1.1 operator_accuracy: exact canonical AND/OR group matches / gold AND/OR groups"}


def evaluate_condition_extraction(
    gold_rows: list[dict[str, Any]],
    prediction_rows: list[dict[str, Any]],
    execution_rows: list[dict[str, Any]],
    *,
    logic_gold_rows: list[dict[str, Any]] | None = None,
    logic_prediction_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Score saved extraction artifacts without dropping technical failures.

    The official extraction P/R/F1 is the existing v1.1 strict micro score.
    Valid-response F1 is a clearly secondary, conditional diagnostic.
    """
    gold_by_id = _unique_index(gold_rows, "notice_id", "condition gold")
    executions = _unique_index(execution_rows, "notice_id", "execution")
    expected_ids = set(gold_by_id)
    if set(executions) != expected_ids:
        raise ValueError("Execution notice IDs must exactly cover the supplied gold cases")
    prediction_index = _prediction_index(prediction_rows)
    unknown_predictions = set(prediction_index) - expected_ids
    if unknown_predictions:
        raise ValueError("Predictions contain notice IDs outside the supplied gold cases")

    for row in executions.values():
        for key in ("json_parse_status", "schema_validation_status"):
            state = row.get(key, "NOT_EVALUATED")
            if state not in KNOWN_OBSERVATION_STATES:
                raise ValueError(f"Invalid {key}: {state!r}")

    all_gold = list(gold_by_id.values())
    all_predictions = [row for row in prediction_rows if row.get("notice_id") in expected_ids]
    valid_ids = {nid for nid, row in executions.items()
                 if row.get("json_parse_status") == "PASS" and row.get("schema_validation_status") == "PASS"}
    valid_gold = [row for row in all_gold if row["notice_id"] in valid_ids]
    valid_predictions = [row for row in all_predictions if row["notice_id"] in valid_ids]

    parse_pass = sum(row.get("json_parse_status") == "PASS" for row in executions.values())
    parse_fail = sum(row.get("json_parse_status") == "FAIL" for row in executions.values())
    schema_pass = sum(row.get("schema_validation_status") == "PASS" for row in executions.values())
    schema_fail = sum(row.get("schema_validation_status") == "FAIL" for row in executions.values())
    truncation_known = all("output_truncated" in row or row.get("failure_type") == "OUTPUT_TRUNCATED"
                           for row in executions.values())
    truncated = sum(row.get("output_truncated") is True or row.get("failure_type") == "OUTPUT_TRUNCATED"
                    for row in executions.values())

    failure_cases = Counter(row.get("failure_type", "NONE") for row in executions.values()
                            if row.get("failure_type", "NONE") != "NONE")
    outcome_cases = Counter(row.get("outcome_type", "LEGACY_UNAVAILABLE") for row in executions.values())
    technical_cases = sum(failure_cases[name] for name in TECHNICAL_FAILURE_TYPES)
    type_rates = {name: _ratio(failure_cases[name], len(executions), reason="NO_CASES")
                  for name in TECHNICAL_FAILURE_TYPES}
    attempt_failure_counts = Counter(
        failure for row in executions.values() for failure in row.get("attempt_failure_types", [])
    )
    total_attempts = sum(row.get("attempts", 0) for row in executions.values())

    proposal_measured = [row for row in executions.values()
                         if row.get("schema_validation_status") == "PASS"
                         and isinstance(row.get("proposed_condition_count"), int)
                         and isinstance(row.get("evidence_not_in_source_count"), int)]
    proposal_total = sum(row["proposed_condition_count"] for row in proposal_measured)
    unsupported_evidence = sum(row["evidence_not_in_source_count"] for row in proposal_measured)

    empty_measured = []
    for nid in valid_ids:
        row = executions[nid]
        if row.get("outcome_type") == "MODEL_ABSTAIN":
            continue
        if row.get("outcome_type") not in {"EMPTY_CONDITIONS", "CONDITIONS_RETURNED"}:
            continue
        if type(row.get("proposed_condition_count")) is int:
            empty_measured.append((nid, row["proposed_condition_count"] == 0))
    empty_correct = sum(
        (len(gold_by_id[nid].get("gold_conditions", []))
         + len(gold_by_id[nid].get("missed_condition_candidates", [])) == 0) == predicted_empty
        for nid, predicted_empty in empty_measured
    )

    overall = _condition_scores(all_gold, all_predictions)
    valid_response = _condition_scores(valid_gold, valid_predictions) if valid_gold else {
        "tp": 0, "fp": 0, "fn": 0, "precision": None, "recall": None, "f1": None, "case_count": 0,
        "status": "NOT_MEASURED_NO_VALID_STRUCTURED_RESPONSES"}
    return {
        "diagnostic_metric_version": "condition-extraction-diagnostics-v1",
        "official_contracts_changed": False,
        "case_count": len(executions),
        "technical": {
            "json_parse_success_rate": _ratio(parse_pass, parse_pass + parse_fail, reason="NO_PARSEABLE_NONEMPTY_RESPONSES"),
            "json_parse_observed_cases": parse_pass + parse_fail,
            "schema_validation_success_rate": _ratio(schema_pass, schema_pass + schema_fail, reason="NO_PARSED_RESPONSES"),
            "schema_validation_observed_cases": schema_pass + schema_fail,
            "output_truncation_rate": (_ratio(truncated, len(executions), reason="NO_CASES")
                                        if truncation_known else {"numerator": None, "denominator": len(executions),
                                                                  "value": None, "status": "NOT_MEASURED_LEGACY_TELEMETRY"}),
            "technical_failure_count": technical_cases,
            "technical_failure_rate": _ratio(technical_cases, len(executions), reason="NO_CASES"),
            "failure_type_cases": {name: failure_cases[name] for name in TECHNICAL_FAILURE_TYPES
                                   if failure_cases[name]},
            "failure_type_case_rates": type_rates,
            "outcome_type_cases": dict(outcome_cases),
            "other_failure_type_cases": {name: count for name, count in failure_cases.items()
                                         if name not in TECHNICAL_FAILURE_TYPES},
            "attempt_failure_counts": dict(attempt_failure_counts),
            "attempt_failure_rates": {name: _ratio(count, total_attempts, reason="NO_PROVIDER_ATTEMPTS")
                                      for name, count in sorted(attempt_failure_counts.items())},
            "provider_attempt_count": total_attempts,
        },
        "condition_extraction": {
            "overall_v1_1_strict_micro": overall,
            "valid_response_v1_1_strict_micro": valid_response,
            "valid_response_case_count": len(valid_ids),
            "valid_response_case_ids": sorted(valid_ids),
            "field_accuracy_on_aligned_pairs": _field_accuracy(all_gold, all_predictions),
            "ungrounded_condition_rate": _ratio(unsupported_evidence, proposal_total,
                                                  reason="NO_GROUNDED_CONDITION_PROPOSALS"),
            "ungrounded_condition_count": unsupported_evidence,
            "grounding_rate_measured_proposal_count": proposal_total,
            "grounding_measurement_case_count": len(proposal_measured),
            "empty_condition_accuracy": _ratio(empty_correct, len(empty_measured),
                                                 reason="NO_VALID_EMPTY_OR_NONEMPTY_OUTCOMES"),
            "empty_condition_measured_case_count": len(empty_measured),
        },
        "logic": {
            "and_or_group_accuracy": _logic_accuracy(all_gold, all_predictions, logic_gold_rows, logic_prediction_rows),
            "definition_source": "tools.evaluate_condition_pipeline_v11.compare_notice_logic",
        },
        "failure_type_rates_denominator": "all scheduled cases; one final failure_type per case",
        "overall_f1_policy": "all supplied gold cases remain in the denominator; failed/no-output cases contribute missing predictions",
        "valid_response_f1_policy": "secondary diagnostic over cases with both JSON parse and schema validation PASS; never substitutes for overall F1",
    }


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"Expected JSON object at {path}:{line_number}")  # noqa: TRY004 - malformed JSONL is a data validation error
            rows.append(value)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gold-conditions", type=Path, required=True)
    parser.add_argument("--conditions", type=Path, required=True, help="Saved extracted condition JSONL")
    parser.add_argument("--execution", type=Path, required=True, help="Saved per_notice_execution.jsonl")
    parser.add_argument("--gold-logic", type=Path)
    parser.add_argument("--logic", type=Path, help="Saved notice_condition_sets.jsonl")
    parser.add_argument("--output", type=Path, help="Optional diagnostics JSON output; inputs remain read-only")
    args = parser.parse_args()
    if (args.gold_logic is None) != (args.logic is None):
        parser.error("--gold-logic and --logic must be supplied together")
    result = evaluate_condition_extraction(
        _read_jsonl(args.gold_conditions), _read_jsonl(args.conditions), _read_jsonl(args.execution),
        logic_gold_rows=_read_jsonl(args.gold_logic) if args.gold_logic else None,
        logic_prediction_rows=_read_jsonl(args.logic) if args.logic else None,
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
