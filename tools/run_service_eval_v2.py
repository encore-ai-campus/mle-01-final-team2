#!/usr/bin/env python3
"""Reproduce the recorded 47-case service evaluation. No files are written."""
from __future__ import annotations
import argparse, hashlib, json, os, subprocess, sys, tempfile
from collections import Counter
from datetime import date
from pathlib import Path

MAIN_COMMIT = "4f6e145d0c3802aab52b3e5c0e1e8c883317847f"
PACKAGED_INPUT_SHA256 = "fb08dd7cd571959cbec64aa54a48d60807a9e87d01fbe6bd3a9e9c0fddd95aad"
FIXED_INPUT_SHA256 = "2f516402e682701a15aaa7a217c92b6d3ffad5735c6682158b527431a29253b7"  # 프로필 보완본(2026-12-16)
SOURCE_INPUT_SHA256 = "ce5c371dcdaf0604e556141c43db182a609e1d6f3a01b04119c91eab82d2d712"
LABELS = ("ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK")


def git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args])


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def worktree_manifest(repo: Path) -> dict:
    tracked = git(repo, "diff", "--name-only", "--no-renames", "-z", "HEAD", "--")
    new_code = git(repo, "ls-files", "--others", "--exclude-standard", "-z", "--",
                   "api", "tools", "tests", "agent", "config", "configs", "schemas")
    paths = sorted(set((tracked + new_code).decode("utf-8").split("\0")) - {""})
    files = {name: sha256(repo / name) if (repo / name).is_file() else None for name in paths}
    manifest = {
        "head": git(repo, "rev-parse", "HEAD").decode("ascii").strip(),
        "changed_files_sha256": files,
    }
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {**manifest, "worktree_sha256": hashlib.sha256(encoded).hexdigest()}


def verify_snapshot(repo: Path) -> dict:
    manifest_path = repo / "data/evaluations/core_goldset_baseline_20261215/manifest.json"
    baseline = json.loads(manifest_path.read_text(encoding="utf-8"))
    snapshot = baseline["cleaned_snapshot"]
    latest = repo / "data/cleaned/LATEST"
    if snapshot != "20261129" or latest.read_text(encoding="utf-8").strip() != snapshot:
        raise SystemExit("Expected the baseline cleaned snapshot 20261129")
    inputs = {}
    for name, expected in baseline["engine_source_sha256"].items():
        if name.startswith("data/cleaned/"):
            actual = sha256(repo / name)
            if actual != expected:
                raise SystemExit(f"Baseline snapshot SHA-256 mismatch: {name}")
            inputs[name] = actual
    if any((repo / "data/archive/closed" / name).exists() for name in ("notices.jsonl", "chunks.jsonl")):
        raise SystemExit("Local archive inputs exist outside the baseline snapshot")
    return {"cleaned_snapshot": snapshot, "snapshot_files_sha256": inputs,
            "baseline_manifest_sha256": sha256(manifest_path)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--expected-head", default=MAIN_COMMIT,
                        help="Full commit SHA for the evaluation target")
    parser.add_argument("--expected-worktree-sha256",
                        help="Required for a target other than the published reproduction commit")
    parser.add_argument("--describe-worktree", action="store_true",
                        help="Print the evaluation target fingerprint and exit without running cases")
    parser.add_argument("--cases", type=Path, default=Path(__file__).resolve().parents[1] / "data" / "evaluations" / "core_goldset_baseline_20261215" / "frozen_profile_labels_47.jsonl")
    parser.add_argument("--provisional", action="store_true", help="운영처럼 임시 통과(하한 1)를 켠다")
    args = parser.parse_args()
    repo = args.repo_root.resolve()
    head = git(repo, "rev-parse", "HEAD").decode("ascii").strip()
    if head != args.expected_head:
        raise SystemExit(f"Expected repository HEAD {args.expected_head}; got {head}")
    if args.describe_worktree:
        print(json.dumps(worktree_manifest(repo), indent=2))
        return 0
    if head != MAIN_COMMIT and not args.expected_worktree_sha256:
        parser.error("A different evaluation commit requires --expected-worktree-sha256")
    provenance = {}
    if args.expected_worktree_sha256:
        target = worktree_manifest(repo)
        if target["head"] != head or target["worktree_sha256"] != args.expected_worktree_sha256:
            raise SystemExit("Evaluation worktree SHA-256 mismatch")
        provenance = {**target, **verify_snapshot(repo)}
    raw = args.cases.resolve().read_bytes()
    profile_input_sha256 = hashlib.sha256(raw).hexdigest()
    if profile_input_sha256 not in (PACKAGED_INPUT_SHA256, FIXED_INPUT_SHA256):
        raise SystemExit("Packaged profile/label input SHA-256 mismatch")
    cases = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    if len(cases) != 47 or len({case["as_of"] for case in cases}) != 1:
        raise SystemExit("Expected the original 47 cases with a shared reference date")
    if provenance and (profile_input_sha256 != FIXED_INPUT_SHA256 or cases[0]["as_of"] != "2026-12-04"):
        raise SystemExit("Expected the fixed 47 profiles and reference date 2026-12-04")
    sys.path.insert(0, str(repo))
    from api.schemas.eligibility import ApplicantProfile
    from api.services.eligibility import EngineEligibilityService
    os.environ.pop("PROVISIONAL_PASS_UNREVIEWED", None)
    os.environ.pop("PROVISIONAL_PASS_MIN_SATISFIED", None)
    if args.provisional:
        os.environ["PROVISIONAL_PASS_UNREVIEWED"] = "1"
        os.environ["PROVISIONAL_PASS_MIN_SATISFIED"] = "1"
    rows = []
    with tempfile.TemporaryDirectory(prefix="fixed-service-eval-reviews-") as review_root:
        # The service mode reads only reviewed service conditions. Point it at
        # a fresh empty directory so local operational review JSONL cannot enter
        # this fixed evaluation, while preserving the API judgment path.
        service = EngineEligibilityService(
            use_cleaned=True, live=False, as_of=date.fromisoformat(cases[0]["as_of"]),
            include_development_gold=False, service_review_root=Path(review_root))
        if service._engine._live or service._engine._include_development_gold:
            raise RuntimeError("Fixed service evaluation must use an isolated service-review input root")
        for case in cases:
            profile = ApplicantProfile(**case["profile_input"])
            response = service.judge_notice(case["notice_id"], profile).model_dump(mode="json")
            selected = [row for row in response.get("results", []) if row.get("notice_id") == case["notice_id"]]
            if len(selected) != 1:
                raise RuntimeError(f"{case['case_id']}: expected one result, got {len(selected)}")
            result = selected[0]
            rows.append({"case_id": case["case_id"], "reference": case["reference_verdict"],
                         "actual": result["verdict"], "reasons": result.get("reasons") or [],
                         "conditions": result.get("conditions") or []})
    matrix = {ref: {pred: sum(row["reference"] == ref and row["actual"] == pred for row in rows)
                    for pred in LABELS} for ref in LABELS}
    accuracy = sum(matrix[label][label] for label in LABELS) / len(rows)
    f1 = []
    for label in LABELS:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in LABELS if other != label)
        fn = sum(matrix[label][other] for other in LABELS if other != label)
        f1.append(2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0)
    mismatches = [row for row in rows if row["reference"] != row["actual"]]
    output = {
        "main_commit": head, "case_count": len(rows), "source_input_sha256": SOURCE_INPUT_SHA256,
        "packaged_profile_label_sha256": PACKAGED_INPUT_SHA256,
        "profile_input_sha256": profile_input_sha256,
        "profile_input_variant": "fixed" if profile_input_sha256 == FIXED_INPUT_SHA256 else "original",
        "reference_date": cases[0]["as_of"],
        "accuracy": accuracy, "macro_f1": sum(f1) / len(f1), "confusion_matrix": matrix,
        "req_unparsed_cases": sum("REQ_UNPARSED" in row["reasons"] for row in rows),
        "req_unparsed_rate": sum("REQ_UNPARSED" in row["reasons"] for row in rows) / len(rows),
        "wrong_definitive_count": sum(row["actual"] in {"ELIGIBLE", "NOT_ELIGIBLE"} for row in mismatches),
        "mismatch_count": len(mismatches),
        "mismatch_with_unknown_condition": sum(any(str(c.get("status", "")).upper() == "UNKNOWN"
                                                    for c in row["conditions"]) for row in mismatches),
        "actual_distribution": dict(Counter(row["actual"] for row in rows)),
        "provisional": bool(args.provisional),
        "mismatches": [{"case_id": r["case_id"], "reference": r["reference"], "actual": r["actual"], "reasons": r["reasons"],
                        "conditions": [f'{c.get("attribute")}={c.get("status")}' for c in r["conditions"]]} for r in mismatches],
    }
    if provenance:
        if worktree_manifest(repo) != target or verify_snapshot(repo) != {
            key: provenance[key] for key in ("cleaned_snapshot", "snapshot_files_sha256", "baseline_manifest_sha256")
        } or sha256(args.cases.resolve()) != profile_input_sha256:
            raise SystemExit("Evaluation inputs changed during execution")
        output["evaluation_target"] = provenance
        output["actual_by_case"] = {row["case_id"]: row["actual"] for row in rows}
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
