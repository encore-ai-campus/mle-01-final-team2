"""Run the fixed 47 profiles against an isolated copy of operational review data."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

from api.schemas.eligibility import ApplicantProfile
from api.services.eligibility import EngineEligibilityService
from tools.run_service_eval_v2 import FIXED_INPUT_SHA256, LABELS

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "data/evaluations/core_goldset_baseline_20261215/frozen_profile_labels_47_fixed.jsonl"
# data/reviews/requirements/service는 운영 서버가 검수 결과로 덮어쓰는 자리다. 저장소에서 고치면 배포의 git checkout이 멈추므로 평가용 사본을 따로 둔다
REVIEW_ROOT = ROOT / "data/evaluations/core_goldset_47_reviews_20261224"
BASELINE = ROOT / "outputs/service_eval_v2_47_20261217_history.json"
OUT = ROOT / "outputs/service_eval_v2_47_with_operational_review_20261217.json"
ENGINE_FILES = (
    "api/schemas/eligibility.py",
    "api/services/eligibility.py",
    "tools/graphrag/evaluator.py",
    "tools/graphrag/gold_bridge.py",
    "tools/graphrag/profile_fact_bindings.py",
    "tools/graphrag/source_provenance.py",
    "tools/requirement_review_queue.py",
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def engine_metadata() -> dict[str, str]:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.strip()
    digest = hashlib.sha256()
    for relative in ENGINE_FILES:
        path = ROOT / relative
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return {"engine_commit": commit, "engine_code_sha256": digest.hexdigest()}


def metrics(cases: list[dict], actual: dict[str, str]) -> dict:
    matrix = {ref: {pred: sum(row["reference_verdict"] == ref and actual[row["case_id"]] == pred
                              for row in cases) for pred in LABELS} for ref in LABELS}
    accuracy = sum(matrix[label][label] for label in LABELS) / len(cases)
    f1 = []
    for label in LABELS:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in LABELS if other != label)
        fn = sum(matrix[label][other] for other in LABELS if other != label)
        f1.append(2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0)
    mismatches = [row for row in cases if actual[row["case_id"]] != row["reference_verdict"]]
    return {"accuracy": accuracy, "macro_f1": sum(f1) / len(f1), "confusion_matrix": matrix,
            "verdict_distribution": dict(Counter(actual.values())), "mismatch_count": len(mismatches),
            "wrong_definitive_count": sum(actual[row["case_id"]] in {"ELIGIBLE", "NOT_ELIGIBLE"}
                                           for row in mismatches)}


def main() -> None:
    raw = CASES.read_bytes()
    if sha256(CASES) != FIXED_INPUT_SHA256:
        raise SystemExit("Fixed 47-case profile/label input hash mismatch")
    cases = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    if len(cases) != 47 or {case["as_of"] for case in cases} != {"2026-12-04"}:
        raise SystemExit("Expected the frozen 47 profiles with reference date 2026-12-04")
    baseline = json.loads(BASELINE.read_text(encoding="utf-8-sig"))
    if baseline.get("profile_input_sha256") != FIXED_INPUT_SHA256 or baseline.get("profile_input_variant") != "fixed":
        raise SystemExit("The independent fixed evaluation baseline does not match this input")

    source = REVIEW_ROOT / "service"
    with tempfile.TemporaryDirectory(prefix="isolated-operational-review-") as temp:
        isolated_root = Path(temp)
        shutil.copytree(source, isolated_root / "service")
        service = EngineEligibilityService(use_cleaned=True, live=False,
                                           as_of=date.fromisoformat(cases[0]["as_of"]),
                                           include_development_gold=False,
                                           service_review_root=isolated_root)
        if service._engine._live or service._engine._include_development_gold:
            raise RuntimeError("Operational queue evaluation must exclude live and development Gold")
        active_review = service._engine.by_id.get("KSTARTUP:179850", {}).get("gold_review", {})
        rows = []
        actual = {}
        for case in cases:
            profile = ApplicantProfile(**case["profile_input"])
            response = service.judge_notice(case["notice_id"], profile).model_dump(mode="json")
            selected = [row for row in response.get("results", []) if row.get("notice_id") == case["notice_id"]]
            if len(selected) != 1:
                raise RuntimeError(f"{case['case_id']}: expected one result, got {len(selected)}")
            result = selected[0]
            actual[case["case_id"]] = result["verdict"]
            rows.append({"case_id": case["case_id"], "reference": case["reference_verdict"],
                         "actual": result["verdict"], "reasons": result.get("reasons") or [],
                         "conditions": result.get("conditions") or []})

    baseline_actual = baseline.get("actual_by_case")
    if not baseline_actual:
        raise SystemExit("Independent fixed baseline is missing per-case results")
    changes = [{"case_id": row["case_id"], "baseline": baseline_actual[row["case_id"]],
                "with_operational_review": actual[row["case_id"]]}
               for row in cases if baseline_actual[row["case_id"]] != actual[row["case_id"]]]
    output = {"case_count": len(cases), "profile_input_sha256": FIXED_INPUT_SHA256,
              **engine_metadata(),
              "reference_date": "2026-12-04", "evaluation_mode": "isolated_operational_review_copy",
              "operational_review_source": source.relative_to(ROOT).as_posix(),
              "operational_review_files_sha256": {
                  name: sha256(source / name) for name in
                  ("reviewed_condition_gold.jsonl", "reviewed_logic_gold.jsonl", "ingest_report.json")},
              "KSTARTUP_179850_loaded_review": active_review,
              "independent_fixed_baseline": {key: baseline[key] for key in
                  ("accuracy", "macro_f1", "actual_distribution", "wrong_definitive_count", "mismatch_count")},
              "with_operational_review_metrics": metrics(cases, actual),
              "changed_verdict_cases": changes, "case_results": rows}
    OUT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: output[key] for key in
                      ("independent_fixed_baseline", "with_operational_review_metrics",
                       "changed_verdict_cases", "KSTARTUP_179850_loaded_review")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
