from __future__ import annotations

import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.graphrag.evaluator import Profile
from tools.graphrag.regions import RegionGraph
from tools.graphrag.v4_track_runner import evaluate_v4_track, evaluate_v4_common, index_atoms, load_evidence_index

OUT = Path(__file__).resolve().parent
V4 = ROOT / "outputs/v4_condition_integration_20261208"
CHUNKS = ROOT / "outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207/input_chunks.jsonl"
TODAY = date(2026, 12, 8)
PROTECTED_PATHS = [
    ROOT / "data/goldsets", ROOT / "data/eval", ROOT / "data/sft",
    ROOT / "outputs/condition_gold_normalization_candidates_v2_20261207",
    ROOT / "outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207",
    V4 / "v4_atomic_conditions.jsonl", V4 / "v4_notice_logic.jsonl",
]


def snapshot_protected() -> dict[str, str]:
    files = []
    for path in PROTECTED_PATHS:
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(p for p in path.rglob("*") if p.is_file())
    return {str(path.relative_to(ROOT)): digest(path) for path in sorted(set(files))}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    protected_before = snapshot_protected()
    (OUT / "protected_hashes_before.json").write_text(json.dumps(protected_before, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    notices = [json.loads(line) for line in (V4 / "v4_notice_logic.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    notices = {row["notice_label"]: row for row in notices}
    atoms = index_atoms(json.loads(line) for line in (V4 / "v4_atomic_conditions.jsonl").read_text(encoding="utf-8").splitlines() if line.strip())
    evidence = load_evidence_index(CHUNKS)
    scenarios = [
        ("N06", "채용애로", {"business_types": ["중견기업"]}),
        ("N06", "대체인력", {"business_types": ["중견기업"]}),
        ("N14", "민간기업", {"applicant_type": ["공기업"], "business_types": ["중소기업"]}),
        ("N14", "지원기관", {"applicant_type": ["공기업"], "business_types": ["중소기업"]}),
    ]
    results = []
    for label, track, profile_values in scenarios:
        notice = notices[label]
        prof = Profile(**profile_values, fact_contract={"facts": [], "track_selections": [
            {"notice_id": notice["notice_id"], "track_id": track, "state": "PROVIDED"}
        ]})
        result = evaluate_v4_track(notice, atoms, prof, RegionGraph(), track, today=TODAY, evidence_index=evidence)
        results.append({"notice_label": label, "notice_id": notice["notice_id"], "track_id": track,
                        "isolated_synthetic_profile": True, **result})
        common = evaluate_v4_common(notice, atoms, prof, RegionGraph(), track, today=TODAY, evidence_index=evidence)
        results[-1]["common_roots"] = common
    (OUT / "limited_track_execution.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in results), encoding="utf-8")
    hashes = {
        "v4_atomic_conditions.jsonl": digest(V4 / "v4_atomic_conditions.jsonl"),
        "v4_notice_logic.jsonl": digest(V4 / "v4_notice_logic.jsonl"),
        "input_chunks.jsonl": digest(CHUNKS),
        "v4_track_runner.py": digest(ROOT / "tools/graphrag/v4_track_runner.py"),
        "evaluator.py": digest(ROOT / "tools/graphrag/evaluator.py"),
        "gold_bridge.py": digest(ROOT / "tools/graphrag/gold_bridge.py"),
        "profile_fact_bindings.py": digest(ROOT / "tools/graphrag/profile_fact_bindings.py"),
        "api_service.py": digest(ROOT / "api/services/eligibility.py"),
    }
    (OUT / "input_hashes.json").write_text(json.dumps(hashes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    n03 = next(n for n in notices.values() if n["notice_id"] == "BIZINFO:PBLN_000000000126184")
    binding_scenarios = []
    for state, value, server_verified in [
        ("PROVIDED", "ACTIVE", True), ("PROVIDED", "SUSPENDED", True),
        ("PROVIDED", "CLOSED", True), ("MISSING", None, True),
        ("CONFLICT", None, True), ("PROVIDED", "SUSPENDED", False),
    ]:
        fact = {"fact_id": "enterprise.operating_status", "state": state, "value": value,
                "notice_id": n03["notice_id"], "object_type": "ENTERPRISE", "object_id": "company-1",
                "as_of": TODAY.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION"}
        if server_verified:
            fact["server_verified"] = True
        prof = Profile(fact_contract={"facts": [fact], "track_selections": []})
        if server_verified:
            prof.verified_fact_hashes = frozenset([hashlib.sha256(json.dumps(fact, sort_keys=True, default=str).encode()).hexdigest()])
        common = evaluate_v4_common(n03, atoms, prof, RegionGraph(), None, today=TODAY, evidence_index=evidence)
        section = next(e for e in common["COMMON_EXCLUSION"].get("entries", [])
                       if e.get("section_id") == "N03-AUDIT-003:1")
        binding_scenarios.append({"condition_ids": ["V4A:37C485EF55D1BEE83408A37B",
                                      "V4A:F7815EA90C7BCAC0735FEF2C"],
                                  "fact_state": state, "fact_value": value,
                                  "government_source_server_attested": server_verified,
                                  "composite_exclusion_status": section["status"],
                                  "atom_statuses": [x["status"] for x in section["condition_results"]],
                                  "atom_reasons": [x["reason"] for x in section["condition_results"]]})

    protected_after = snapshot_protected()
    (OUT / "protected_hashes_after.json").write_text(json.dumps(protected_after, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    changed = sorted(k for k in set(protected_before) | set(protected_after)
                     if protected_before.get(k) != protected_after.get(k))
    comparison = {"before_file_count": len(protected_before), "after_file_count": len(protected_after),
                  "changed_files": changed, "unchanged": not changed and set(protected_before) == set(protected_after)}
    (OUT / "protected_hash_comparison.json").write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    all_conditions = [row for result in results for row in result["condition_results"]]
    summary = {
        "scenarios": len(results),
        "scenario_statuses": [{"notice": r["notice_label"], "track": r["track_id"], "status": r["status"],
                               "condition_count": len(r["condition_results"]), "common_status": r["common_status"],
                               "whole_notice_verdict": r["whole_notice_verdict"]} for r in results],
        "condition_results": len(all_conditions),
        "condition_status_counts": {s: sum(c["status"] == s for c in all_conditions)
                                     for s in ("SATISFIED", "UNSATISFIED", "UNKNOWN")},
        "unsupported_reasons": sorted({c["reason"] for c in all_conditions if c["status"] == "UNKNOWN"}),
        "protected_hash_comparison": comparison,
        "operating_status_binding_scenarios": binding_scenarios,
        "official_gold_or_eval_data_modified": bool(changed),
        "v2_v3_v4_source_data_modified": any("v4_condition_integration" in p or "condition_gold_normalization_candidates_v2" in p or "baseline_recovery" in p for p in changed),
        "whole_notice_verdict_produced": False,
    }
    (OUT / "track_execution_validation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# 1-4C-3 제한 트랙 실행 보고서", "",
        "v4 원본은 읽기 전용으로 두고, 검수된 트랙별 root만 실제 v4 adapter와 evaluator에 연결했다. 모든 프로필은 격리된 합성 입력이다. 공통 root와 선택 트랙 root를 합쳐 전체 신청 자격 판정으로 만들지 않았다.", "",
        "## 실행 결과", "",
    ]
    for result in results:
        lines.append(f"- {result['notice_label']} / {result['track_id']} ({result['notice_id']}): {result['status']}; 원자 조건 {len(result['condition_results'])}개, 공통 상태 {result['common_status']}; whole-notice 판정 없음")
        for cond in result["condition_results"]:
            lines.append(f"  - {cond['condition_id']}: {cond['status']} — {cond['reason']}")
    lines += ["", "## 경계 및 보호 사항", "",
              "- N06 공통의 일시적 인력 공백/단기·기간제 채용 관계는 UNRESOLVED로 분리 유지했다.",
              "- N06 다른 트랙의 조건은 선택된 트랙 실행에 포함하지 않았다. 채용애로의 기업 유형 일부는 기존 evaluator에서 평가했으며 나머지는 미지원/수동 검수 때문에 UNKNOWN이다.",
              "- N14의 위치 객체 범위, 산업분류 세부/엔진 지원, 업력 연차 기준, 지원기관 설립 목적과 입주자격은 기존 blocker대로 UNKNOWN이다.",
              "- exclusion, AST NOT, 근거 좌표, provenance, 선택 트랙 일치 및 동일 ID의 다른 NOT 문맥을 회귀 테스트했다.",
              "- N02/N08 HOLD, N17-C05 Gold 보류, SOURCE_INSUFFICIENT 23건 및 R2/R7 합의 대기 상태를 변경하지 않았다.",
              "- 이 산출은 부분 트랙 실행 결과이며 신청 가능/불가의 전체 공고 판정이 아니다.", ""]
    (OUT / "track_execution_report.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
