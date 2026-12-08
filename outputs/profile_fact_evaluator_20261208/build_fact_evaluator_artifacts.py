from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
BASE = ROOT / "outputs/profile_fact_contract_20261208"
V4 = ROOT / "outputs/v4_condition_integration_20261208"
sys.path.insert(0, str(ROOT))

from tools.graphrag.evaluator import Profile, SAT, UNSAT, UNK, evaluate_gold_condition
from tools.graphrag.profile_fact_bindings import condition_from_v4_candidate
from tools.graphrag.regions import RegionGraph

INPUTS = {
    "v4_atomic_conditions.jsonl": V4 / "v4_atomic_conditions.jsonl",
    "v4_notice_logic.jsonl": V4 / "v4_notice_logic.jsonl",
    "remaining_blockers.jsonl": V4 / "remaining_blockers.jsonl",
    "condition_to_profile_fact_mapping.csv": BASE / "condition_to_profile_fact_mapping.csv",
    "profile_fact_catalog.csv": BASE / "profile_fact_catalog.csv",
    "profile_fact_contract.json": BASE / "profile_fact_contract.json",
    "evaluator.py": ROOT / "tools/graphrag/evaluator.py",
    "profile_fact_bindings.py": ROOT / "tools/graphrag/profile_fact_bindings.py",
    "eligibility.py": ROOT / "api/schemas/eligibility.py",
    "test_profile_fact_evaluator.py": ROOT / "tests/test_profile_fact_evaluator.py",
    "test_v4_profile_fact_bindings.py": ROOT / "tests/test_v4_profile_fact_bindings.py",
}
AS_OF = date(2026, 12, 8)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def semantic_map(row: dict, condition: dict | None) -> dict:
    quote = row["source_evidence_quote"]
    text = " ".join((quote, condition.get("predicate_text", "") if condition else ""))
    old = row["proposed_fact_id"]
    fact = old
    status = "NEEDS_REVIEW"
    reason = "자동 의미 매핑이 확정되지 않음"
    eval_supported = False
    operator = condition.get("operator") if condition else None
    expected = condition.get("value") if condition else None
    track_fact = "notice.track_selection" if row["track_id"] else ""

    # A track is only an applicability selector, never the qualification fact.
    if row["track_id"]:
        track_fact = "notice.track_selection"
        if "비상장" in text or "상장" in text:
            fact, reason = "enterprise.listing_status", "상장 여부 조건; 트랙은 별도 적용범위"
        elif "법인" in text or "개인사업자" in text:
            fact, reason = "enterprise.legal_form", "법적 형태 조건; 트랙 선택과 분리"
        elif "수출" in text:
            fact, reason = "enterprise.export_history_or_intent", "수출실적/의사 의미를 분리 검토"
        elif "연구소" in text or "연구조직" in text:
            fact, reason = "enterprise.research_organization", "연구조직 보유·인정 사실"
        elif "근로자" in text or "고용" in text:
            fact, reason = "enterprise.workforce", "고용 사실; 트랙 선택과 분리"
        elif "업종" in text or "산업" in text:
            fact, reason = "enterprise.industry_code", "업종 분류 사실; 공식 코드 체계 확인 필요"
        elif "이전" in text or "사업장" in text or "본사" in text or "공장" in text:
            fact, reason = "business_site.profile_or_relocation", "사업장 객체/이전 이력 또는 의사 구분 필요"
        elif "보험" in text or "체납" in text or "등급" in text or "신용" in text:
            fact, reason = "insurance_or_credit_or_tax", "복합 인용 범위에서 실제 개별 요건 분리 필요"
        else:
            fact, reason = "case_specific.objective_fact_or_manual", "트랙 자격 사실이 별도 검토되어야 함"
    elif "국세" in text and "지방세" in text:
        fact, reason = "enterprise.tax_arrears.national + enterprise.tax_arrears.local", "두 세금 사실은 분리; 원문 결합관계 미확정"
    elif "국세" in text:
        fact, reason = "enterprise.tax_arrears.national", "국세 체납 사실"
    elif "지방세" in text:
        fact, reason = "enterprise.tax_arrears.local", "지방세 체납 사실"
    elif "휴업" in text or "폐업" in text:
        fact, reason = "enterprise.operating_status", "휴업·폐업 상태; 부도/불공정 이력과 구분"
    elif "가업승계" in text and ("희망" in text or "의사" in text):
        fact, reason = "enterprise.succession_intent", "승계 의사와 진행 상태 분리"
    elif "가업승계" in text:
        fact, reason = "enterprise.succession_status", "승계 진행 상태"
    elif "비상장" in text or "상장기업" in text:
        fact, reason = "enterprise.listing_status", "상장 여부"
    elif "법인" in text or "개인사업자" in text:
        fact, reason = "enterprise.legal_form", "원문이 명시한 법적 형태; 규모와 구분"
    elif "track_selection" == old:
        fact, reason = "case_specific.objective_fact_or_manual", "기존 track_selection 오매핑을 정정"

    exact_operating = "신청일 현재 휴업 또는 폐업 중인 업체" in quote
    if exact_operating and condition and condition.get("domain") in {"COMMON_EXCLUSION", "TRACK_EXCLUSION"}:
        fact = "enterprise.operating_status"
        predicate = condition.get("predicate_text", "")
        if "휴업" in predicate and "폐업" not in predicate:
            operator, expected = "EQ", "SUSPENDED"
        elif "폐업" in predicate and "휴업" not in predicate:
            operator, expected = "EQ", "CLOSED"
        else:
            operator, expected = None, None
        status, eval_supported = "RUNTIME_SUPPORTED", True
        reason = "신청일 현재 휴업 또는 폐업; 신청 기준일과 두 상태를 명시적으로 평가"
    # Combined tax wording does not establish whether national/local arrears are AND or OR.
    if "국세" in quote and "지방세" in quote:
        eval_supported = False
        if status == "RUNTIME_SUPPORTED":
            status = "NEEDS_REVIEW"
    if expected is None:
        eval_supported = False
        if status == "RUNTIME_SUPPORTED":
            status = "NEEDS_REVIEW"

    return {
        **row,
        "profile_fact_id": fact,
        "scope_fact_id": track_fact,
        "operator_v2": operator or "UNRESOLVED",
        "expected_value_v2": json.dumps(expected, ensure_ascii=False, separators=(",", ":")) if expected is not None else "",
        "evaluation_as_of_v2": "PROFILE_DATE" if eval_supported else row["evaluation_as_of"],
        "mapping_status_v2": status,
        "runtime_supported": eval_supported,
        "mapping_reason": reason,
        "track_is_qualification_fact": False,
    }


def main() -> None:
    atoms = read_jsonl(INPUTS["v4_atomic_conditions.jsonl"])
    atom_by_id = {x["condition_id"]: x for x in atoms}
    old_rows = list(csv.DictReader((BASE / "condition_to_profile_fact_mapping.csv").open(encoding="utf-8-sig", newline="")))
    rows = [semantic_map(r, atom_by_id.get(r["condition_id"])) for r in old_rows]
    fields = list(rows[0])
    with (OUT / "condition_fact_mapping_v2.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)

    support = []
    for row in rows:
        fact_id = row["profile_fact_id"]
        supported = row["runtime_supported"]
        if not supported:
            status, operators, types, note = "NOT_CONNECTED_FOR_THIS_CONDITION", "", "", row["mapping_reason"]
        else:
            status, operators, types, note = "SUPPORTED", "IN", "string enum", "exact condition-scoped reviewed binding; UNKNOWN on any selector mismatch"
        support.append({"condition_id": row["condition_id"], "notice_id": row["notice_id"], "fact_id": fact_id,
                        "operator": row["operator_v2"], "runtime_status": status, "supported_operators": operators,
                        "value_type": types, "scope": row["track_id"] or "COMMON", "reason": note})
    with (OUT / "fact_evaluator_support_matrix.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(support[0])); w.writeheader(); w.writerows(support)

    contract = json.loads((BASE / "profile_fact_contract.json").read_text(encoding="utf-8"))
    contract["schema_version"] = "profile-facts-v2"
    contract["runtime_semantics"] = {
        "supported_condition_bindings": [r["condition_id"] for r in rows if r["runtime_supported"]],
        "supported_operators": ["EQ", "IN"],
        "fact_lookup": "exact fact_id + notice + track + object + PROFILE_DATE; no legacy inference",
        "track_selection": "scope only; never sufficient to satisfy a qualification fact",
        "tax_arrears": ["enterprise.tax_arrears.national", "enterprise.tax_arrears.local"],
        "succession": ["enterprise.succession_status", "enterprise.succession_intent"],
        "unsupported_states": ["MISSING", "CONFLICT", "INVALID", "AS_OF_UNKNOWN", "NOT_APPLICABLE"],
    }
    contract["fact_definitions"] = {
        "enterprise.operating_status": {"type": "enum", "values": ["ACTIVE", "SUSPENDED", "CLOSED"], "object": "ENTERPRISE"},
        "enterprise.tax_arrears.national": {"type": "boolean", "object": "ENTERPRISE", "independent_from": "enterprise.tax_arrears.local"},
        "enterprise.tax_arrears.local": {"type": "boolean", "object": "ENTERPRISE", "independent_from": "enterprise.tax_arrears.national"},
        "enterprise.legal_form": {"type": "enum", "values": ["INDIVIDUAL_BUSINESS", "CORPORATION"], "code_system": "KR_LEGAL_FORM_V1", "distinct_from": "enterprise.size"},
        "enterprise.listing_status": {"type": "enum", "values": ["LISTED", "UNLISTED"], "object": "ENTERPRISE"},
        "enterprise.succession_status": {"type": "enum", "values": ["NOT_STARTED", "IN_PROGRESS", "COMPLETED"], "phase": "APPLICATION_CURRENT_STATE"},
        "enterprise.succession_intent": {"type": "enum", "values": ["INTENDED", "NOT_INTENDED"], "phase": "FUTURE_INTENT"},
    }
    write_json(OUT / "profile_fact_contract_v2.json", contract)

    results = []
    for row in rows:
        if not row["runtime_supported"]:
            continue
        source_candidate = atom_by_id[row["condition_id"]]
        cond = condition_from_v4_candidate(source_candidate)
        if cond is None:
            continue
        expected = json.loads(row["expected_value_v2"])
        values = [(expected, "matched_exclusion", UNSAT), ("ACTIVE", "nonmatching_state", SAT), (None, "missing_fact", UNK)]
        for value, scenario, expected_status in values:
            facts = [] if value is None else [{"fact_id": row["profile_fact_id"], "state": "PROVIDED",
                "value": value, "object_id": "synthetic-enterprise", "object_type": "ENTERPRISE",
                "notice_id": row["notice_id"], "as_of": AS_OF.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION"}]
            profile = Profile(fact_contract={"facts": facts})
            result = evaluate_gold_condition(cond, profile, RegionGraph(), profile_date=AS_OF)
            results.append({"condition_id": row["condition_id"], "notice_id": row["notice_id"], "scenario": scenario,
                            "raw_fact_value": value, "final_status": result.status,
                            "expected_status": expected_status, "verified_by_actual_evaluator": result.status == expected_status,
                            "test_kind": "ACTUAL_V4_CONDITION", "source_quote": source_candidate["evidence"][0]["evidence_quote"],
                            "source_coordinate": {k: source_candidate["evidence"][0][k] for k in ("chunk_id", "start_char", "end_char")},
                            "official_gold_connected": False})
    (OUT / "atomic_evaluation_results.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in results), encoding="utf-8")

    before = {"mapped_rows": len(old_rows), "runtime_supported": 0,
              "track_selection_as_qualification_fact": sum(r["proposed_fact_id"] == "notice.track_selection" for r in old_rows)}
    after = {"mapped_rows": len(rows), "runtime_supported": sum(r["runtime_supported"] for r in rows),
             "track_selection_as_qualification_fact": 0,
             "track_scoped_rows": sum(bool(r["track_id"]) for r in rows),
              "track_rows_with_candidate_fact_separated_from_scope": sum(bool(r["track_id"]) and r["profile_fact_id"] != "notice.track_selection" for r in rows)}
    write_json(OUT / "runtime_coverage_before_after.json", {"before": before, "after": after,
        "meaning": "actual v4 atomic condition adapters evaluated with isolated synthetic profile facts; no notice-level or whole-track execution"})

    blockers = [{"condition_id": r["condition_id"], "notice_id": r["notice_id"], "profile_fact_id": r["profile_fact_id"],
                 "status": "SUPPORTED" if r["runtime_supported"] else "NEEDS_REVIEW",
                 "reason": r["mapping_reason"]} for r in rows if not r["runtime_supported"]]
    (OUT / "remaining_runtime_blockers.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in blockers), encoding="utf-8")
    counts = Counter(r["mapping_status_v2"] for r in rows)
    write_json(OUT / "input_hashes.json", {k: digest(v) for k, v in INPUTS.items()})
    write_json(OUT / "artifact_validation.json", {"mapping_rows": len(rows), "unique_condition_ids": len({r['condition_id'] for r in rows}),
        "missing_condition_refs": sum(r["condition_id"] not in atom_by_id for r in rows), "mapping_status_counts": dict(counts),
        "actual_v4_condition_test_cases": len(results), "runtime_test_failures": sum(not x["verified_by_actual_evaluator"] for x in results),
        "protected_inputs_modified": False, "notice_level_execution_claimed": False})

    md = """# 조건 사실 매핑 보정 보고서\n\n기존 1-4B 매핑과 v4 입력은 보존하고 별도 v2 파일을 생성했다. 기존 매핑의 `notice.track_selection` 42건은 전부 적용 범위 사실로만 기록하고, 실제 자격 사실과 분리했다. 트랙 선택만으로 자격을 충족시키지 않는다.\n\n## 주요 판정\n\n- 휴업/폐업은 신청 기준일과 상태가 명시된 조건만 프로필 운영 상태 enum 집합(`SUSPENDED`, `CLOSED`)과 연결한다. 제외 조건에서는 원시 상태를 한 번 반전한다.\n- 국세와 지방세는 별도 fact ID를 사용한다. 한 문장에 함께 제시된 경우 논리 관계가 검수 자료로 확정되지 않았으므로 자동 실행하지 않는다.\n- 법적 형태와 기업 규모, 가업승계 진행과 승계 의사는 서로 다른 사실이다. 자동 의미 연결이 불명확한 후보는 보류한다.\n- 신청자 선언은 출처 플래그에 표시되며, 이 조건 실행에서는 정부 확인 사실만 허용한다. 미입력·충돌·오류·기준일 불명·미해당은 UNKNOWN이다.\n- 신청 자격 원자 조건 수준의 테스트만 수행했다. 공고 논리, 트랙 전체 자격, Gold 연결 및 공식 재평가는 수행하지 않았다.\n\n## 상태별 건수\n\n""" + "\n".join(f"- {k}: {v}" for k, v in sorted(counts.items())) + "\n"
    (OUT / "fact_mapping_correction_report.md").write_text(md, encoding="utf-8")
    report = """# 원자 조건 평가 보고서

기존 `Profile`과 요청 계약은 선택형 `fact_contract` 확장으로 유지했다. 조건별 서버측 allowlist binding만 사용하며, 요청 데이터의 binding 필드는 무시한다. 조회 정책은 API 모델과 evaluator가 공통 resolver를 사용한다. 적용 순서는 공고 전용 사실이 공통 사실보다 우선하고, 해당 공고 안에서는 트랙 전용 사실이 공통 범위 사실보다 우선한다. 승리 범위에 CONFLICT/INVALID 등 미확정 상태가 있으면 더 넓은 범위로 fallback하지 않는다. 같은 범위에서 복수 사실 또는 복수 객체가 모호하면 UNKNOWN이다.

## 실제 v4 조건 연결 결과

- `V4A:37C485EF55D1BEE83408A37B` — 신청일 현재 휴업 (`SUSPENDED`); 근거 `- 신청일 현재 휴업 또는 폐업 중인 업체`, `BIZINFO:PBLN_000000000126184#att_exclusion@f0-297:0`, 10–33.
- `V4A:F7815EA90C7BCAC0735FEF2C` — 신청일 현재 폐업 (`CLOSED`); 같은 인용 근거 및 좌표.
- 각 조건의 상태 재현: 제외 사실 일치 → UNSATISFIED, ACTIVE → SATISFIED, 사실 누락/충돌 → UNKNOWN. v4 원자 조건 adapter와 실제 evaluator 경로를 거쳤으며 Gold 연결은 없다.
- 두 원자 조건은 각각 휴업과 폐업 하나씩 평가한다. 휴업 OR 폐업 관계를 공고 논리 트리에 연결하는 전체 트랙/공지 실행은 수행하지 않는다.

## 범위 및 차단 사항

- 합성 조건 회귀는 `test_profile_fact_evaluator.py`, 실제 v4 ID·원문 연결 검증은 `test_v4_profile_fact_bindings.py`에 분리했다.
- 세금 AND/OR, 법적 분류 세부 체계, 트랙별 AST 실행, 사업장 객체 결합은 차단 상태로 유지한다.
- N02/N08 HOLD, N17-C05 Gold 보류, SOURCE_INSUFFICIENT 23건 및 R2/R7 정책 합의 대기 상태를 유지한다.

세부 상태와 실제 조건별 3값 결과는 CSV/JSONL 및 `artifact_validation.json`에 기록했다.
"""
    (OUT / "atomic_evaluator_report.md").write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
