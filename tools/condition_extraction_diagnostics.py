"""Optional, sidecar-only observability for the legacy v1 condition extractor."""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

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
        for c in candidates:
            src = c.get("source") or {}
            loc = src.get("location") or {}
            start, end = loc.get("start_char"), loc.get("end_char")
            if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start or end > len(text) or text[start:end] != src.get("evidence_text") or text[start:end] != c.get("raw_text"):
                invalid_evidence += 1
        evidence = row.get("evidence") or []
        evidence_labels = [f"{x.get('path', '')} {x.get('source_kind', '')}".upper() for x in evidence]
        completeness = row.get("completeness_status", "UNKNOWN")
        codes = []
        if not text.strip(): codes.append("INPUT_EMPTY")
        if completeness not in {"COMPLETE", "CONFIRMED_COMPLETE"}: codes.append("INPUT_INCOMPLETE")
        if not refs_by_notice.get(row["notice_id"]): codes.append("NO_CANDIDATE_REFERENCE")
        if stage["rule_detection_count"] == 0 and text.strip(): codes.append("NO_RULE_MATCH")
        if stage["attribute_unresolved_count"]: codes.append("ATTRIBUTE_UNRESOLVED")
        if stage["normalization_failed_count"]: codes.append("NORMALIZATION_FAILED")
        if invalid_schema: codes.append("SCHEMA_VALIDATION_FAILED")
        if invalid_evidence: codes.append("EVIDENCE_INVALID")
        if stage["duplicate_removed_count"]: codes.append("DUPLICATE_REMOVED")
        if stage["filtering_dropped_count"]: codes.append("FILTERED_OUT")
        if not candidates and not codes: codes.append("UNKNOWN_CAUSE")
        stage.update({
            "notice_id": row["notice_id"], "source_system": row.get("source_system"),
            "input_completeness": completeness, "source_text_length": len(text),
            "extraction_status": "CANDIDATES_EMITTED" if candidates else ("INPUT_EMPTY" if not text.strip() else "NO_CANDIDATE"),
            "attachment_evidence_status": "PRESENT" if any("ATTACHMENT" in x for x in evidence_labels) else ("ABSENT_IN_INPUT" if evidence else "UNKNOWN"),
            "external_evidence_status": "PRESENT" if any("EXTERNAL" in x or "LAW" in x for x in evidence_labels) else ("ABSENT_IN_INPUT" if evidence else "UNKNOWN"),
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
    jsonl_path.write_text("".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows), encoding="utf-8", newline="\n")
    numeric = ("input_condition_text_count", "candidate_reference_count", "rule_detection_count",
               "attribute_classification_success_count", "attribute_unresolved_count",
               "normalization_success_count", "normalization_failed_count", "filtering_dropped_count",
               "duplicate_removed_count", "schema_validation_failed_count", "evidence_invalid_count",
               "final_candidate_count")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["stage_or_cause", "count", "notices", "interpretation"])
        for key in numeric:
            writer.writerow([key, sum(int(r.get(key, 0)) for r in rows), len(rows), "observed aggregate"])
        counts = Counter(code for r in rows for code in r.get("diagnostic_cause_codes", []))
        for code in sorted(CAUSE_CODES):
            writer.writerow([code, counts[code], len(rows), "notice count; codes may co-occur"])
    return jsonl_path, csv_path
