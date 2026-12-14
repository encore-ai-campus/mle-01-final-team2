"""Common case/run contract and official-evaluation input guard.

This module does not invoke the verdict engine or retrieval stack. It validates
aligned records and gates official-mode datasets on explicit review approval.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

CONTRACT_VERSION = "e2e-metric-contract-v1"
VERDICTS = {"ELIGIBLE", "NOT_ELIGIBLE", "HOLD", "UNKNOWN", "NEEDS_CHECK"}
CONDITION_STATES = {"PASS", "FAIL", "HOLD", "UNKNOWN", "NOT_APPLICABLE"}
REFERENCE_FIELDS = ("reference_verdict", "reference_reason_codes", "reference_condition_states",
                    "reference_conditions", "condition_alignment", "reference_citation_ids",
                    "reference_citation_status", "relevance")


def reference_records_sha256(records: list[dict[str, Any]]) -> str:
    """Stable digest binding the labels actually scored to review approval."""
    identity_fields = ("notice_id", "track_id", "profile_id")
    payload = [{"case_id": row["case_id"], **{k: row[k] for k in identity_fields if k in row},
                **{k: row[k] for k in REFERENCE_FIELDS if k in row}}
               for row in sorted(records, key=lambda item: item["case_id"])]
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_records(records: list[dict[str, Any]], *, allow_missing_reference_citations: bool = False,
                     contract_version: str = CONTRACT_VERSION) -> dict[str, Any]:
    """Validate uniqueness, required identity, and typed rank/citation fields."""
    keys: set[tuple[str, str]] = set()
    for i, row in enumerate(records):
        if not isinstance(row, dict):
            raise ValueError(f"record[{i}] must be an object")
        for key in ("case_id", "run_id"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError(f"record[{i}].{key} is required")
        pair = (row["run_id"], row["case_id"])
        if pair in keys:
            raise ValueError(f"Duplicate run_id/case_id: {pair}")
        keys.add(pair)
        for key in ("reference_verdict", "actual_verdict"):
            value = row.get(key)
            if value is not None and (not isinstance(value, str) or value not in VERDICTS):
                raise ValueError(f"Unsupported {key}: {value}")
        for key in ("reference_condition_states", "actual_condition_states"):
            states = row.get(key, {})
            if not isinstance(states, dict) or any(not isinstance(v, str) or v not in CONDITION_STATES for v in states.values()):
                raise ValueError(f"Invalid {key}: record {pair}")
        for key in ("search_result_ids", "reference_citation_ids", "actual_citation_ids"):
            if key == "reference_citation_ids" and allow_missing_reference_citations and row.get(key) is None:
                continue
            if not isinstance(row.get(key, []), list):
                raise ValueError(f"{key} must be a list: record {pair}")
            if key != "search_result_ids" and any(not isinstance(item, str) or not item for item in row.get(key, [])):
                raise ValueError(f"{key} must contain non-empty string IDs: record {pair}")
        for hit in row.get("search_result_ids", []):
            if not isinstance(hit, dict) or type(hit.get("rank")) is not int or hit["rank"] < 1 or not isinstance(hit.get("id"), str) or not hit["id"].strip():
                raise ValueError(f"Invalid ranked search result: record {pair}")
    return {"records": len(records), "unique_run_case_pairs": len(keys), "contract_version": contract_version}


def verify_official_dataset(dataset_dir: str | Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Fail closed unless a frozen dataset has explicit completed review approval.

    The review artifact hash is checked against disk. Dataset and label paths
    under known Golden Set roots are rejected until the manifest explicitly
    says approved; this function never infers approval from a directory name.
    """
    folder = Path(dataset_dir).resolve()
    status = manifest.get("review_status")
    if status != "APPROVED" or manifest.get("review_complete") is not True:
        raise ValueError("Official evaluation blocked: dataset review is not approved and complete")
    approval = manifest.get("approval")
    if not isinstance(approval, dict) or approval.get("mode") != "HUMAN_REVIEW_COMPLETE":
        raise ValueError("Official evaluation blocked: human review approval provenance is missing")
    rel = approval.get("artifact")
    expected = approval.get("sha256")
    if not isinstance(rel, str) or not isinstance(expected, str) or len(expected) != 64:
        raise ValueError("Official evaluation blocked: review artifact hash is missing")
    artifact = (folder / rel).resolve()
    try:
        artifact.relative_to(folder)
    except ValueError as exc:
        raise ValueError("Approval artifact must be inside the dataset directory") from exc
    if not artifact.is_file():
        raise ValueError("Official evaluation blocked: approval artifact is absent")
    artifact_bytes = artifact.read_bytes()
    actual = hashlib.sha256(artifact_bytes).hexdigest()
    if actual != expected:
        raise ValueError("Official evaluation blocked: approval artifact hash differs")
    try:
        approval_record = json.loads(artifact_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("Official evaluation blocked: approval artifact is not a review record") from exc
    if (not isinstance(approval_record, dict)
            or approval_record.get("dataset_id") != manifest.get("dataset_id")
            or approval_record.get("review_status") != "APPROVED"
            or approval_record.get("review_complete") is not True
            or approval_record.get("approval_mode") != "HUMAN_REVIEW_COMPLETE"
            or approval_record.get("dataset_sha256") != (manifest.get("dataset_sha256") or manifest.get("data_sha256"))
            or not isinstance(approval_record.get("reference_records_sha256"), str)
            or len(approval_record["reference_records_sha256"]) != 64
            or any(c not in "0123456789abcdef" for c in approval_record["reference_records_sha256"])):
        raise ValueError("Official evaluation blocked: approval artifact does not bind this reviewed dataset and label set")
    dataset_rel = manifest.get("dataset_artifact")
    dataset_expected = manifest.get("dataset_sha256") or manifest.get("data_sha256")
    if not isinstance(dataset_rel, str) or not isinstance(dataset_expected, str) or len(dataset_expected) != 64:
        raise ValueError("Official evaluation blocked: frozen dataset artifact/hash is missing")
    dataset_artifact = (folder / dataset_rel).resolve()
    try:
        dataset_artifact.relative_to(folder)
    except ValueError as exc:
        raise ValueError("Frozen dataset artifact must be inside the dataset directory") from exc
    if not dataset_artifact.is_file():
        raise ValueError("Official evaluation blocked: frozen dataset artifact hash differs")
    digest = hashlib.sha256()
    with dataset_artifact.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != dataset_expected:
        raise ValueError("Official evaluation blocked: frozen dataset artifact hash differs")
    return {"dataset_id": manifest.get("dataset_id"), "review_status": status,
            "review_complete": True, "approval_artifact": rel, "approval_sha256": actual,
            "dataset_sha256": dataset_expected,
            "reference_records_sha256": approval_record["reference_records_sha256"]}


def load_manifest(path: str | Path, *, official: bool = False) -> dict[str, Any]:
    """Read a manifest; official mode applies the fail-closed review guard."""
    path = Path(path)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Manifest must be an object")
    if official:
        manifest["_verified_approval"] = verify_official_dataset(path.parent, manifest)
    return manifest
