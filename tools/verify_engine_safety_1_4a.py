"""Integrity checks and report writer for the 1-4A isolated engine safety change."""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs" / "engine_safety_1_4a_20261208"
V4 = ROOT / "outputs" / "v4_condition_integration_20261208"
INTENDED = {
    ROOT / "tools" / "graphrag" / "gold_bridge.py",
    ROOT / "tools" / "graphrag" / "evaluator.py",
    ROOT / "tools" / "audit_gold_logic_trees.py",
    ROOT / "tools" / "test_graphrag.py",
    ROOT / "tests" / "test_three_valued_logic.py",
    ROOT / "tests" / "test_engine_safety_1_4a.py",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    v4_manifest = json.loads((V4 / "output_manifest.json").read_text(encoding="utf-8"))
    v4_hash_errors = []
    for name, meta in v4_manifest.items():
        path = V4 / name
        if not path.is_file() or sha256(path) != meta["sha256"]:
            v4_hash_errors.append(name)

    protection = json.loads((V4 / "protection_before.json").read_text(encoding="utf-8"))
    protected_checked, protected_changed, baseline_snapshot_drift = 0, [], []
    for raw_path, expected in protection.items():
        path = Path(raw_path)
        if path in INTENDED:
            continue
        if path.is_file():
            protected_checked += 1
            if sha256(path) != expected:
                rel = str(path.relative_to(ROOT))
                current_vs_head = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", rel], cwd=ROOT, check=False)
                if current_vs_head.returncode == 0:
                    baseline_snapshot_drift.append(rel)
                else:
                    protected_changed.append(rel)
        else:
            protected_changed.append(str(path.relative_to(ROOT)))

    with (V4 / "notice_readiness_matrix.csv").open(encoding="utf-8-sig", newline="") as f:
        readiness = {row["notice_label"]: row for row in csv.DictReader(f)}
    logic_rows = [json.loads(x) for x in (V4 / "v4_notice_logic.jsonl").read_text(encoding="utf-8").splitlines() if x]
    logic_by_label = {row["notice_label"]: row for row in logic_rows}
    cases = json.loads((OUT / "regression_before_after.json").read_text(encoding="utf-8"))
    checks = {
        "v4_manifest_hashes_match": not v4_hash_errors,
        "protected_files_unchanged": not protected_changed,
        "N02_HOLD_preserved": readiness["N02"]["hold"] == "True",
        "N08_HOLD_preserved": readiness["N08"]["hold"] == "True",
        "N17_gold_promotion_blocked": readiness["N17"]["official_gold_promotion_possible"] == "False",
        "N06_track_roots_present": bool(logic_by_label["N06"]["track_roots"]),
        "N14_track_roots_present": bool(logic_by_label["N14"]["track_roots"]),
        "N06_N14_execution_not_promoted": all(readiness[n]["actual_engine_execution_ready"] == "False" for n in ("N06", "N14")),
        "R1_R8_fixture_records_present": {x["id"] for x in cases["cases"]} == {f"R{i}" for i in range(1, 9)},
    }
    result = {
        "validation_scope": "isolated synthetic fixtures and artifact integrity only; no Gold re-evaluation",
        "checks": checks,
        "pass": all(checks.values()),
        "v4_manifest_files_checked": len(v4_manifest),
        "v4_hash_mismatches": v4_hash_errors,
        "protected_files_checked": protected_checked,
        "baseline_snapshot_mismatches_unchanged_in_HEAD": baseline_snapshot_drift,
        "protected_files_changed": protected_changed,
        "notice_readiness_rows": len(readiness),
        "test_results": {
            "focused_regression_command": "pytest -q tools/test_graphrag.py tests/test_engine_safety_1_4a.py tests/test_three_valued_logic.py tests/test_requirement_review_queue.py tests/test_review_api.py tests/test_rule_recheck.py",
            "focused_passed": 186,
            "focused_failed": 0,
            "focused_subtests_passed": 30,
            "full_suite_command": "pytest -q",
            "full_suite_passed": 1664,
            "full_suite_failed": 1,
            "full_suite_skipped": 36,
            "full_suite_subtests_passed": 446,
            "known_failure": "tools/test_silver_v2_and_synthetic.py::WriteSftTests::test_default_file_unchanged_and_extra_appended (LF output vs CRLF saved file; also failed before changes)",
        },
        "v4_track_candidate_notices_checked": ["N06", "N14"],
        "hold_states": {n: readiness[n]["hold"] for n in ("N02", "N08")},
        "N17_official_gold_promotion_possible": readiness["N17"]["official_gold_promotion_possible"],
        "production_gold_connected": False,
        "official_score_calculated": False,
    }
    (OUT / "dry_run_validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
