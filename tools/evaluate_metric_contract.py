"""Score a contract JSON file; official mode requires approved review provenance."""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.e2e_metric_contract import (
    load_manifest,
    reference_records_sha256,
    validate_records,
)
from tools.reason_code_metrics import evaluate_reason_codes


def _validate_envelope(payload: dict) -> None:
    if not isinstance(payload, dict):
        raise ValueError("Contract must be an object")
    if payload.get("contract_version") not in {"e2e-metric-contract-v1", "e2e-metric-contract-v2"}:
        raise ValueError("Unsupported contract_version")
    run = payload.get("run")
    if not isinstance(run, dict):
        raise ValueError("Contract requires a run object")
    for key in ("run_id", "data_version"):
        if not isinstance(run.get(key), str) or not run[key].strip():
            raise ValueError(f"run.{key} is required")
    if not isinstance(run.get("config"), dict):
        raise ValueError("run.config must be an object")
    digest = run.get("data_sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("run.data_sha256 must be a lowercase SHA-256 digest")
    if payload.get("contract_version") == "e2e-metric-contract-v2":
        from jsonschema import Draft202012Validator
        schema_path = ROOT / "schemas/evaluation/e2e-metric-contract-v2.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        errors = sorted(Draft202012Validator(schema).iter_errors(payload), key=lambda error: tuple((0, part) if isinstance(part, int) else (1, str(part)) for part in error.absolute_path))
        if errors:
            error = errors[0]
            path = "/".join(str(part) for part in error.absolute_path)
            raise ValueError(f"Metric Contract v2 schema violation at {path or '/'}: {error.message}")


def evaluate(payload: dict, *, official_manifest: Path | None = None) -> dict:
    _validate_envelope(payload)
    run = payload.get("run")
    if not isinstance(run, dict) or not isinstance(payload.get("cases"), list):
        raise ValueError("Contract requires run object and cases list")
    records = payload["cases"]
    contract_version = payload.get("contract_version")
    identities = validate_records(records, allow_missing_reference_citations=contract_version == "e2e-metric-contract-v2",
                                  contract_version=contract_version)
    if any(row["run_id"] != run["run_id"] for row in records):
        raise ValueError("Case run_id differs from envelope run_id")
    mode = run.get("mode")
    if mode == "official":
        if contract_version != "e2e-metric-contract-v2":
            raise ValueError("Official evaluation blocked: integrated Metric Contract v2 is required")
        if official_manifest is None:
            raise ValueError("Official evaluation blocked: --official-manifest is required")
        manifest = load_manifest(official_manifest, official=True)
        if run.get("data_version") != manifest.get("dataset_id"):
            raise ValueError("Official evaluation blocked: dataset version/ID differs from approved manifest")
        expected_data_hash = manifest.get("dataset_sha256") or manifest.get("data_sha256")
        if not isinstance(expected_data_hash, str) or run.get("data_sha256") != expected_data_hash:
            raise ValueError("Official evaluation blocked: dataset hash is absent or differs from approved manifest")
        verified_approval = manifest.get("_verified_approval") or {}
        if reference_records_sha256(records) != verified_approval.get("reference_records_sha256"):
            raise ValueError("Official evaluation blocked: scored reference records differ from approved review labels")
    elif official_manifest is not None:
        raise ValueError("--official-manifest is only valid for mode=official")
    elif mode not in {"synthetic", "development"}:
        raise ValueError(f"Unsupported evaluation mode: {mode}")

    scoreable_rows = [row for row in records if row.get("execution_status", "COMPLETED") != "FAILED"
                      and row.get("evaluation_status") != "UNSCORABLE"]
    verdict_pairs = [(row.get("reference_verdict"), row.get("actual_verdict")) for row in scoreable_rows
                     if row.get("reference_verdict") is not None]
    verdict_scored = [(ref, actual) for ref, actual in verdict_pairs if actual is not None]
    verdict_matches = sum(ref == actual for ref, actual in verdict_scored)
    actual_verdict_counts = Counter(actual for _, actual in verdict_scored)
    reason_rows = [{"case_id": row["case_id"],
                    **({"reference_codes": row["reference_reason_codes"]}
                       if "reference_reason_codes" in row else {}),
                    "predicted_codes": row.get("actual_reason_codes", []),
                    "reference_verdict": row.get("reference_verdict"),
                    "predicted_verdict": row.get("actual_verdict")}
                   for row in scoreable_rows]
    reason_metrics = evaluate_reason_codes(reason_rows)
    result = {
        "mode": mode,
        "run_id": run.get("run_id"),
        "records": identities,
        "verdict": {
            "labelled_cases": len(verdict_pairs),
            "scored_cases": len(verdict_scored),
            "unscorable_actual_missing": len(verdict_pairs) - len(verdict_scored),
            "execution_failures_excluded": len(records) - len(scoreable_rows),
            "accuracy": verdict_matches / len(verdict_scored) if verdict_scored else None,
            "matches": verdict_matches,
            "actual_distribution": dict(sorted(actual_verdict_counts.items())),
            "unknown_rate": {"numerator": actual_verdict_counts["UNKNOWN"], "denominator": len(verdict_scored),
                             "value": actual_verdict_counts["UNKNOWN"] / len(verdict_scored) if verdict_scored else None},
            "hold_rate": {"numerator": actual_verdict_counts["HOLD"], "denominator": len(verdict_scored),
                          "value": actual_verdict_counts["HOLD"] / len(verdict_scored) if verdict_scored else None},
        },
        "reason_codes": reason_metrics,
        "official_performance_claim": False,
    }
    if contract_version == "e2e-metric-contract-v2":
        from tools.integrated_eval_metrics import evaluate_integrated
        result["schema_version"] = "e2e-metric-contract-v2"
        result["run_metadata"] = {key: run.get(key) for key in ("config", "data_version", "data_sha256")}
        result["official_evaluation"] = mode == "official"
        integrated_cases = []
        for row in records:
            metric_row = dict(row)
            if "retrieved_ids" not in metric_row:
                metric_row["retrieved_ids"] = [item["id"] for item in sorted(row.get("search_result_ids", []), key=lambda x: x["rank"])]
            integrated_cases.append(metric_row)
        integrated = evaluate_integrated(integrated_cases)
        result["integrated_metrics"] = integrated
        def keyed(section: dict, key: str = "cases") -> dict[str, dict]:
            return {row["case_id"]: row for row in section.get(key, []) if isinstance(row, dict) and row.get("case_id")}
        condition_rows = keyed(integrated["conditions"])
        retrieval_rows = keyed(integrated["retrieval"])
        retrieval_rows.update(keyed(integrated["retrieval"], "unscored_cases"))
        citation_rows = keyed(integrated["citations"])
        reason_by_case = keyed(reason_metrics)
        result["case_results"] = []
        failure_type_counts = Counter()
        for row in records:
            case_id = row["case_id"]
            scoreable = row.get("execution_status", "COMPLETED") != "FAILED" and row.get("evaluation_status") != "UNSCORABLE"
            failure_types = []
            if row.get("execution_status") == "FAILED":
                failure_types.append("EXECUTION_FAILED")
            if row.get("condition_search_status") == "FAILED":
                failure_types.append("CONDITION_SEARCH_FAILED")
            if row.get("retrieval_status") == "FAILED":
                failure_types.append("RETRIEVAL_FAILED")
            if row.get("evaluation_status") == "UNSCORABLE":
                failure_types.append("EVALUATION_UNSCORABLE")
            if row.get("failure_type"):
                failure_types.append(str(row["failure_type"]))
            failure_types = sorted(set(failure_types))
            failure_type_counts.update(failure_types)
            result["case_results"].append({
                "case_id": case_id, "run_id": run["run_id"], "notice_id": row.get("notice_id"),
                "track_id": row.get("track_id"), "profile_id": row.get("profile_id"),
                "verdict": {"reference": row.get("reference_verdict"), "actual": row.get("actual_verdict"),
                            "scored": scoreable and row.get("reference_verdict") is not None and row.get("actual_verdict") is not None},
                "reason_codes": {"reference": row.get("reference_reason_codes"), "actual": row.get("actual_reason_codes", []),
                                 "scored": case_id in reason_by_case and reason_by_case[case_id].get("labelled") is True},
                "condition_metrics": condition_rows.get(case_id),
                "retrieval_metrics": retrieval_rows.get(case_id),
                "citation_metrics": citation_rows.get(case_id),
                "hold_reasons": row.get("hold_reasons", []), "unknown_reasons": row.get("unknown_reasons", []),
                "execution_status": row.get("execution_status", "COMPLETED"),
                "failure_types": failure_types,
            })
        unlabelled_verdict = sum(row.get("reference_verdict") is None for row in records)
        unlabelled_reason = sum(row.get("reference_reason_codes") is None for row in records)
        result["excluded_cases"] = {
            "unlabelled_verdict": unlabelled_verdict,
            "unlabelled_reason_codes": unlabelled_reason,
            "execution_failed": sum(row.get("execution_status") == "FAILED" for row in records),
            "condition_reference_missing": sum(row.get("reference_conditions") is None for row in records),
            "retrieval_without_qrels": sum(not isinstance(row.get("relevance"), dict)
                                            or not any(rel is not None for rel in row["relevance"].values()) for row in records),
            "citation_without_approved_reference_evidence": sum(
                not row.get("reference_citation_ids") or row.get("reference_citation_status") != "APPROVED" for row in records),
            "failure_type_counts": dict(sorted(failure_type_counts.items())),
        }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", type=Path)
    parser.add_argument("--official-manifest", type=Path)
    parser.add_argument("--out", type=Path, help="Write deterministic JSON report to this path")
    args = parser.parse_args(argv)
    payload = json.loads(args.contract.read_text(encoding="utf-8"))
    result = evaluate(payload, official_manifest=args.official_manifest)
    output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8")
    else:
        print(output, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
