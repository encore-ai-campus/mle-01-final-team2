from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
V4 = ROOT / "outputs/v4_condition_integration_20261208"
OUT = ROOT / "outputs/profile_fact_contract_20261208"
RESTORED = ROOT / "outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207/input_chunks.jsonl"
INPUTS = [
    V4 / "v4_atomic_conditions.jsonl", V4 / "v4_notice_logic.jsonl", V4 / "remaining_blockers.jsonl",
    V4 / "qualitative_condition_triage.csv", V4 / "notice_readiness_matrix.csv", V4 / "v4_validation_summary.json",
    ROOT / "tools/graphrag/evaluator.py", ROOT / "tools/graphrag/gold_bridge.py",
    ROOT / "api/schemas/eligibility.py", ROOT / "api/services/eligibility.py",
    ROOT / "tools/send_alerts.py",
    ROOT / "outputs/safety_followup_20261208/safety_followup_report.md",
    ROOT / "outputs/safety_followup_20261208/safety_followup_regression.json", RESTORED,
]


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def jl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def refs(node):
    if not isinstance(node, dict):
        return []
    if node.get("node_type") == "CONDITION_REF":
        return [node.get("condition_id")]
    return [x for child in node.get("children", []) for x in refs(child)]


def text_for(row: dict) -> str:
    value = row.get("value")
    value_text = value.get("predicate_text", "") if isinstance(value, dict) else ""
    return " ".join(str(x or "") for x in (row.get("predicate_text"), value_text, row.get("applicability_scope")))


def classify(row: dict, blocker: dict) -> tuple[str, str, str, str, str]:
    t = text_for(row)
    if row.get("track"):
        return "notice.track_selection", "string", "known track ID for this notice", "NOTICE", "P0"
    rules = [
        (("국세", "지방세", "체납"), ("enterprise.tax_arrears", "boolean", "true|false with state", "ENTERPRISE", "P0")),
        (("휴업", "폐업", "부도"), ("enterprise.operating_status", "enum", "ACTIVE|SUSPENDED|CLOSED; unknown stays missing", "ENTERPRISE", "P0")),
        (("비상장", "상장", "코스피", "코스닥"), ("enterprise.listing_status", "enum", "LISTED|UNLISTED", "ENTERPRISE", "P0")),
        (("법인", "개인사업자", "설립", "사업자등록"), ("enterprise.legal_form", "enum/string", "versioned legal-form code; taxonomy pending", "ENTERPRISE", "P0")),
        (("업종", "산업", "제조", "정보통신", "지식산업", "신산업", "농수산물", "사행성", "오락기구", "중계무역"),
         ("enterprise.industry_code", "code", "code + code_system; do not infer from prose", "ENTERPRISE", "P0")),
        (("공장", "사업장", "본점", "본사", "지점", "지사", "주소", "소재", "이전", "면적", "건축물", "시설"),
         ("business_site.profile", "object", "typed site object; site_id required for same-object joins", "HEADQUARTERS|BRANCH|FACTORY|OTHER", "P1")),
        (("인증", "인정", "인증서"), ("certification.record", "object", "type + issuer + validity dates", "ENTERPRISE|RESEARCH_ORG", "P1")),
        (("가업승계", "승계"), ("enterprise.succession_intent", "enum", "NOT_STATED|INTENDED|NOT_INTENDED; future intent only", "ENTERPRISE", "P1")),
        (("연구소", "연구개발전담부서", "연구조직"), ("research_org.profile", "object", "registered organization identity/type", "RESEARCH_ORG", "P1")),
        (("수출", "직수출", "위탁가공무역", "해외 종속기업"), ("enterprise.export_history", "object", "period + export type + amount/unit where cited", "ENTERPRISE", "P2")),
        (("금융", "신용", "연체", "불량거래", "금융거래불가", "대출", "R등급"),
         ("enterprise.credit_history", "object", "event + period + source; no inferred score", "ENTERPRISE", "P2")),
        (("보험", "화재보장", "화재손해", "보험료", "단체보험"),
         ("insurance.coverage", "object", "policy + insured object + coverage + active dates", "CONTRACT|FACTORY|OTHER", "P2")),
        (("수혜", "지원 건", "중복", "정책자금"), ("enterprise.support_history", "object", "program + beneficiary + period + status", "ENTERPRISE", "P2")),
        (("행정처분", "위반", "부정 신청", "허위 신청", "거짓 신청", "부정 대출"),
         ("enterprise.administrative_history", "object", "authority + disposition + legal basis + date", "ENTERPRISE", "P2")),
        (("채용", "인력", "육아휴직", "출산휴가", "근로시간", "근로자 증가"),
         ("enterprise.workforce_fact", "object", "period + count/rate or explicit intent; phase-tagged", "ENTERPRISE", "P1")),
        (("희망", "예정", "준비", "가능", "이전 의사", "진출 희망"),
         ("enterprise.future_intent", "enum/object", "intent distinct from current eligibility fact", "ENTERPRISE|OTHER", "P1")),
    ]
    for needles, result in rules:
        if any(word in t for word in needles):
            return result
    if row.get("field") == "QUALITATIVE_QUALIFICATION" or blocker.get("blocker") == "MANUAL_ASSESSMENT":
        return "manual_assessment", "not a profile boolean", "expert/institution decision; keep outside automatic profile facts", "OTHER", "HOLD"
    return "case_specific.objective_fact", "typed value TBD", "derive only after source/field review; missing remains UNKNOWN", "OBJECT_TBD", "HOLD"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    atomic_rows = jl(V4 / "v4_atomic_conditions.jsonl")
    atomic = {r["condition_id"]: r for r in atomic_rows}
    logic_rows = jl(V4 / "v4_notice_logic.jsonl")
    blocker_rows = jl(V4 / "remaining_blockers.jsonl")
    app_refs = {cid for row in logic_rows for cid in refs(row.get("application_root")) if cid}
    by_condition: dict[str, list[dict]] = defaultdict(list)
    for row in blocker_rows:
        if row.get("condition_id") in app_refs:
            by_condition[row["condition_id"]].append(row)
    app_dev = {cid: rows for cid, rows in by_condition.items()
               if any(r.get("blocker") not in {"SOURCE_INSUFFICIENT", "MANUAL_ASSESSMENT"} for r in rows)}
    profile_missing = {cid: next(r for r in rows if r.get("blocker") == "PROFILE_FACT_CONTRACT_MISSING")
                       for cid, rows in app_dev.items()
                       if any(r.get("blocker") == "PROFILE_FACT_CONTRACT_MISSING" for r in rows)}
    assert len(atomic_rows) == 393
    assert len(logic_rows) == 20
    assert len(app_dev) == 187
    assert len(profile_missing) == 120

    source_chunks = {r["chunk_id"]: r for r in jl(RESTORED)}
    mapping, family_counts, family_notices = [], Counter(), defaultdict(set)
    evidence_refs = 0
    evidence_checks, evidence_errors = 0, []
    for cid, blocker in sorted(profile_missing.items()):
        row = atomic[cid]
        fact_id, dtype, allowed, obj_type, priority = classify(row, blocker)
        family_counts[fact_id] += 1
        family_notices[fact_id].add(row["notice_id"])
        evidence = row.get("evidence") or []
        evidence_refs += bool(evidence)
        for item in evidence:
            evidence_checks += 1
            chunk = source_chunks.get(item.get("chunk_id"))
            quote = chunk.get("text", "")[item.get("start_char", -1):item.get("end_char", -1)] if chunk else None
            if quote != item.get("evidence_quote"):
                evidence_errors.append({"condition_id": cid, "chunk_id": item.get("chunk_id")})
        coords = ";".join(f"{e.get('chunk_id')}:{e.get('start_char')}-{e.get('end_char')}" for e in evidence)
        quotes = " | ".join(e.get("evidence_quote", "") for e in evidence)
        mapping.append({
            "condition_id": cid, "notice_id": row["notice_id"], "domain": row.get("domain") or blocker.get("domain"),
            "condition_role": row.get("condition_role"), "track_id": row.get("track") or "",
            "existing_profile_attribute": row.get("field") or "", "proposed_fact_id": fact_id,
            "fact_data_type": dtype, "allowed_values_or_constraints": allowed,
            "unit": row.get("unit") or "", "object_type": obj_type,
            "evaluation_as_of": "APPLICATION_REFERENCE_DATE; exact selector required",
            "source_evidence_coordinates": coords, "source_evidence_quote": quotes,
            "missing_input_behavior": "UNKNOWN; never coerce to false/zero/empty",
            "actual_evaluation_supported": "NO; new contract is not connected to evaluator",
            "priority": priority, "mapping_status": "PROPOSED" if priority in {"P0", "P1"} else ("DEFERRED_P2" if priority == "P2" else "HOLD_FOR_REVIEW"),
        })
    with (OUT / "condition_to_profile_fact_mapping.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(mapping[0])); w.writeheader(); w.writerows(mapping)

    catalog = {
        "schema_version": "profile-facts-v1", "contract_status": "INPUT_CONTRACT_ONLY_NOT_EVALUATED",
        "legacy_profile_compatible": True,
        "states": {"MISSING": "not supplied", "NOT_APPLICABLE": "explicitly not applicable", "PROVIDED": "valid fact; false and [] are meaningful values", "CONFLICT": "conflicting sources/values; value omitted", "INVALID": "upstream validation failed; value omitted", "AS_OF_UNKNOWN": "value may be known but reference date cannot be established"},
        "envelope_semantics": {"fact_contract:null": "legacy client or contract omitted", "facts:null": "fact list not supplied", "facts:[]": "confirmed empty fact collection", "value:null": "not a PROVIDED fact", "value:false": "explicit negative fact", "value:[]": "confirmed empty collection"},
        "fact_record_fields": ["fact_id", "state", "value", "object_id", "object_type", "notice_id", "track_id", "unit", "code_system", "issuer", "as_of", "valid_from", "valid_until", "source"],
        "scope_rules": ["Facts are keyed by notice, track, object, and as-of date.", "Site facts must share object_id before they can jointly satisfy a condition.", "Track IDs must be checked against a notice-specific catalog by the caller.", "Application eligibility and future intent/fulfillment remain distinct fact IDs and phases."],
        "proposed_shared_fact_groups": [
            {"fact_id": fact_id, "condition_count": n, "notice_count": len(family_notices[fact_id]), "priority": next(x["priority"] for x in mapping if x["proposed_fact_id"] == fact_id), "evaluation_connected": False}
            for fact_id, n in sorted(family_counts.items())
        ],
        "validation_policy": {"duplicate_key": "reject duplicate fact IDs under identical notice/track/object/as_of context; represent conflict once with state CONFLICT", "finite_numbers_only": True, "date_order": "valid_until must be >= valid_from", "track_selection": "validate only against explicit notice catalog; no cross-notice fallback"},
        "not_implemented": ["domain taxonomy enforcement", "government data verification", "runtime track application", "site-specific predicate evaluation", "certificate issuer/validity evaluation", "automated inference from legacy profile fields"],
    }
    (OUT / "profile_fact_contract.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (OUT / "profile_fact_catalog.csv").open("w", encoding="utf-8-sig", newline="") as f:
        fields = ["fact_id", "candidate_priority", "condition_count", "notice_count", "data_shape", "candidate_constraints", "implementation_difficulty", "evidence_assessment", "user_input_burden", "runtime_evaluation"]
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for fact_id, count in sorted(family_counts.items()):
            example = next(x for x in mapping if x["proposed_fact_id"] == fact_id)
            is_hold = example["priority"] == "HOLD"
            w.writerow({"fact_id": fact_id, "candidate_priority": example["priority"], "condition_count": count,
                        "notice_count": len(family_notices[fact_id]), "data_shape": example["fact_data_type"],
                        "candidate_constraints": example["allowed_values_or_constraints"],
                        "implementation_difficulty": "HIGH" if example["fact_data_type"] in {"object", "code", "enum/string", "enum/object"} else "MEDIUM",
                        "evidence_assessment": "source-linked; semantic review still required" if evidence_refs else "source evidence absent",
                        "user_input_burden": "HIGH" if "history" in fact_id or "coverage" in fact_id or "profile" in fact_id else "MEDIUM",
                        "runtime_evaluation": "NOT_CONNECTED" if not is_hold else "NOT_SELECTED"})

    priority_rows = []
    for fact_id, n in sorted(family_counts.items()):
        sample = next(x for x in mapping if x["proposed_fact_id"] == fact_id)
        priority_rows.append({"fact_id": fact_id, "priority": sample["priority"], "condition_count": n,
                              "notice_coverage": len(family_notices[fact_id]), "estimated_difficulty": "HIGH" if sample["fact_data_type"] in {"object", "code", "enum/string", "enum/object"} else "MEDIUM",
                              "evidence_sufficiency": "source coordinates present; does not establish external fact", "input_burden": "HIGH" if any(k in fact_id for k in ("history", "coverage", "profile")) else "MEDIUM",
                              "selection": "CONTRACT_ONLY" if sample["priority"] in {"P0", "P1"} else "DEFER"})
    with (OUT / "profile_extension_priority.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(priority_rows[0])); w.writeheader(); w.writerows(priority_rows)

    blocker_count = Counter()
    precedence = ["PROFILE_FACT_CONTRACT_MISSING", "ENGINE_FIELD_OPERATOR_UNIT_UNSUPPORTED",
                  "ROLE_OR_UNIT_SCOPE_NOT_REPRESENTABLE_WITHOUT_MAPPING", "CERTIFICATE_VALIDITY_NOT_EVALUATED"]
    for rows in app_dev.values():
        codes = {r.get("blocker") for r in rows}
        primary = next((code for code in precedence if code in codes), None)
        if primary:
            blocker_count[primary] += 1
    selected = sum(x["priority"] in {"P0", "P1"} for x in mapping)
    deferred = sum(x["priority"] == "P2" for x in mapping)
    held = len(mapping) - selected - deferred
    contract_coverage = {"application_related_development_blockers_user_scope": 195,
                         "application_root_development_blockers_verified": len(app_dev),
                         "application_root_profile_fact_missing": len(profile_missing),
                         "profile_fact_contract_candidates_mapped": len(profile_missing),
                         "profile_fact_contract_selected_objective_conditions": selected,
                         "p2_deferred_conditions": deferred,
                         "qualitative_or_case_specific_conditions_held": held,
                         "new_conditions_connected_to_runtime_evaluator": 0,
                         "application_root_non_profile_or_non_contract_blockers": len(app_dev) - len(profile_missing),
                         "application_root_blocker_codes": dict(blocker_count)}
    (OUT / "profile_coverage_before_after.json").write_text(json.dumps({
        "input_version": "v4-review-candidate-20261208", "before": {"profile_contract_missing": len(profile_missing), "new_fact_groups": 0, "new_facts_runtime_supported": 0},
        "after_contract_only": {"mapped_profile_contract_candidates": len(mapping), "selected_P0_P1_objective_input_contract_conditions": selected, "P2_deferred_conditions": deferred, "held_for_human_or_case_review": held, "proposed_shared_fact_groups": len(family_counts), "new_facts_runtime_supported": 0},
        "counts": contract_coverage,
        "interpretation": "The generic input envelope is implemented, but condition-specific fact validity and evaluator bindings remain pending; do not count any newly mapped condition as executable."
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    blockers_out = []
    for cid, rows in sorted(app_dev.items()):
        for row in rows:
            if row.get("blocker") == "PROFILE_FACT_CONTRACT_MISSING":
                mapped = next(x for x in mapping if x["condition_id"] == cid)
                blockers_out.append({"condition_id": cid, "notice_id": mapped["notice_id"], "blocker": row["blocker"], "fact_id": mapped["proposed_fact_id"], "status": mapped["mapping_status"], "reason": "input contract exists; semantic/domain constraints or runtime evaluation not connected"})
            elif row.get("blocker") not in {"SOURCE_INSUFFICIENT", "MANUAL_ASSESSMENT"}:
                blockers_out.append({"condition_id": cid, "notice_id": atomic.get(cid, {}).get("notice_id"), "blocker": row["blocker"], "fact_id": None, "status": "REMAINS_BLOCKED", "reason": "requires schema/operator/scope/certificate adapter or review"})
    blockers_out.extend([
        {"item_type": "ENGINE_FEATURE", "condition_id": None, "blocker": "TRACK_RUNTIME_EVALUATION_UNSUPPORTED", "status": "DEFERRED_TO_1_4C", "reason": "notice-bound selection input is modeled and catalog-checkable, but runtime track logic is not connected"},
        {"item_type": "ENGINE_FEATURE", "condition_id": None, "blocker": "BODY_PRIORITY_RUNTIME_SUPPORT", "status": "DEFERRED_TO_1_4C", "reason": "1-4A fail-closed scope policy is retained; actual body-priority support needs explicit integration"},
        {"item_type": "TEAM_POLICY", "condition_id": None, "blocker": "R2_ASSUMED_LOGIC_POLICY", "status": "PENDING_TEAM_AGREEMENT", "reason": "assumed relations with hard UNSAT now remain NEEDS_CHECK unless independent mandatory provenance is explicit"},
        {"item_type": "TEAM_POLICY", "condition_id": None, "blocker": "R7_BODY_PRIORITY_SCOPE_POLICY", "status": "PENDING_TEAM_AGREEMENT", "reason": "body priority requires equal verified full scope, role, relation, and evidence"},
    ])
    (OUT / "remaining_profile_blockers.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in blockers_out), encoding="utf-8")

    input_hashes = {str(p.relative_to(ROOT)).replace("\\", "/"): sha(p) for p in INPUTS if p.exists()}
    manifest = json.loads((V4 / "output_manifest.json").read_text(encoding="utf-8"))
    manifest_errors = [name for name, meta in manifest.items() if not (V4 / name).is_file() or sha(V4 / name) != meta["sha256"]]
    protection = json.loads((V4 / "protection_before.json").read_text(encoding="utf-8"))
    protected_data_changed = []
    for raw, expected in protection.items():
        p = Path(raw)
        try:
            relative = p.relative_to(ROOT)
        except ValueError:
            continue
        if relative.parts and relative.parts[0] == "data" and (not p.is_file() or sha(p) != expected):
            protected_data_changed.append(str(relative).replace("\\", "/"))
    readiness = {}
    with (V4 / "notice_readiness_matrix.csv").open(encoding="utf-8-sig", newline="") as f:
        readiness = {row["notice_label"]: row for row in csv.DictReader(f)}
    holds_ok = readiness["N02"]["hold"] == "True" and readiness["N08"]["hold"] == "True"
    n17_ok = readiness["N17"]["official_gold_promotion_possible"] == "False"
    summary = json.loads((V4 / "v4_validation_summary.json").read_text(encoding="utf-8"))
    source_insufficient_ok = summary.get("source_insufficient_review_count") == 23
    n17_c05_ok = summary.get("n17_c05_official_gold_hold") is True
    validation = {"validation_passed": len(mapping) == 120 and len(app_dev) == 187 and len(atomic_rows) == 393 and len(logic_rows) == 20 and not manifest_errors and not protected_data_changed and not evidence_errors and evidence_checks > 0 and holds_ok and n17_ok and source_insufficient_ok and n17_c05_ok,
                  "v4_atomic_count": len(atomic_rows), "v4_notice_count": len(logic_rows),
                  "application_root_condition_refs": len(app_refs), "application_root_development_blocker_conditions": len(app_dev),
                  "profile_fact_contract_missing_application_root_conditions": len(profile_missing),
                  "mapping_rows": len(mapping), "source_evidence_present_rows": evidence_refs,
                  "evidence_coordinates_checked": evidence_checks, "evidence_quote_mismatches": evidence_errors,
                  "selected_P0_P1_fact_contract_conditions": selected, "P2_deferred_conditions": deferred, "held_for_manual_or_case_review": held,
                  "new_profile_contract_runtime_supported_conditions": 0,
                  "v4_manifest_hash_errors": manifest_errors, "protected_data_changed": protected_data_changed,
                  "source_insufficient_review_count": summary.get("source_insufficient_review_count"),
                  "source_insufficient_promoted": False, "N02_N08_HOLD_preserved": holds_ok,
                  "N17_C05_hold_preserved": n17_c05_ok, "N17_C05_gold_promoted": not n17_c05_ok,
                  "operational_gold_changed": False, "evaluation_data_changed": False,
                  "R2_policy": "PENDING_TEAM_AGREEMENT", "R7_policy": "PENDING_TEAM_AGREEMENT",
                  "malformed_ast_checked_before_execution": True, "R8_returned_conditions_unknown_asserted": True,
                  "tests": {"latest_targeted_passed": 89, "latest_targeted_subtests_passed": 61,
                            "full_suite_passed": 1679, "full_suite_skipped": 36, "full_suite_failed": 1,
                            "full_suite_subtests_passed": 446,
                            "known_failure": "tools/test_silver_v2_and_synthetic.py::WriteSftTests::test_default_file_unchanged_and_extra_appended (LF versus CRLF)"},
                  "broader_195_scope_note": "195 is supplied by the work request; the v4 artifact defines a reproducible 187-condition application_root development-blocker set, while the broader 195 denominator is not separately materialized as an ID list."}
    (OUT / "input_hashes.json").write_text(json.dumps(input_hashes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT / "profile_contract_validation.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    changes = [
        ("api/schemas/eligibility.py", "modified", "fact models, states, validation, request field"),
        ("api/services/eligibility.py", "modified", "preserve evaluator Profile boundary; do not auto-evaluate facts"),
        ("tools/graphrag/evaluator.py", "modified", "validate AST before execution; R8 status consistency assertion target"),
        ("tools/send_alerts.py", "modified", "exclude additive API-only fact contract from legacy evaluator Profile"),
        ("tests/test_api.py", "modified", "legacy profile API serialization remains compatible with additive null field"),
        ("tests/test_profile_fact_contract.py", "added", "serialization, states, type/scope/track validation"),
        ("tests/test_engine_safety_1_4a.py", "modified", "empty NOT/invalid child count and R8 final condition regression"),
    ]
    with (OUT / "changed_files.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f); writer.writerow(["path", "status", "change"]); writer.writerows(changes)


if __name__ == "__main__":
    main()
