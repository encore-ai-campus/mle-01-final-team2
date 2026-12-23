import json
from pathlib import Path

from tools.graphrag.gold_bridge import load_service


def test_service_loader_does_not_apply_unreviewed_logic_on_verified_conditions(tmp_path: Path):
    service = tmp_path / "service"
    service.mkdir()
    notice_id = "KSTARTUP:SYNTHETIC"
    condition_id = "GOLD:SYNTHETIC-AGE"
    condition_row = {
        "notice_id": notice_id,
        "source_field": "service.eligibility_sections",
        "gold_conditions": [{
            "gold_condition_id": condition_id,
            "condition_type": "ELIGIBILITY",
            "field": "BUSINESS_AGE",
            "operator": "LTE",
            "value": 7,
            "value_type": "NUMBER",
            "unit": "YEAR",
            "raw_text": "startup age at most 7 years",
            "source_field": "service.eligibility_sections",
            "review_status": "VERIFIED",
            "evaluation_phase": "APPLICATION",
            "fulfillment_phase": "APPLICATION",
            "requirement_kind": "CURRENT_STATE",
            "reference_date": "2026-11-18",
        }, {
            "gold_condition_id": "GOLD:SYNTHETIC-UNCLASSIFIED",
            "condition_type": "UNCLASSIFIED",
            "field": None,
            "operator": None,
            "value": None,
            "value_type": "UNKNOWN",
            "unit": None,
            "raw_text": "legal entity requirement pending classification",
            "source_field": "service.eligibility_sections",
            "review_status": "VERIFIED",
        }],
        "missed_condition_candidates": [],
        "reviewer": "reviewer",
        "reviewed_at": "2026-12-16T08:02:19Z",
        "adjudication_status": "REVIEWED_COMPLETE",
        "whole_notice_conditions_complete": False,
    }
    logic_row = {
        "notice_id": notice_id,
        "gold_logic_roots": [{
            "node_type": "LOGICAL_GROUP",
            "group_id": "GOLD:UNREVIEWED-OR",
            "operator": "OR",
            "review_status": "UNREVIEWED",
            "children": [
                {"node_type": "CONDITION_REF", "condition_id": condition_id},
                {"node_type": "CONDITION_REF", "condition_id": condition_id},
            ],
        }],
    }
    (service / "reviewed_condition_gold.jsonl").write_text(json.dumps(condition_row) + "\n", encoding="utf-8")
    (service / "reviewed_logic_gold.jsonl").write_text(json.dumps(logic_row) + "\n", encoding="utf-8")

    loaded = load_service(service_root=tmp_path)
    record = loaded[notice_id]
    assert record["review"]["logic_reviewed"] is False
    assert record["review"]["unreviewed_logic_present"] is True
    assert record["review"]["eligibility_gate"] is False
    assert {item["logic_basis"] for item in record["requirements"]} == {"single_condition", "unresolved"}
    assert all(item["logic_tree"]["node_type"] != "LOGICAL_GROUP" or
               item["logic_tree"]["operator"] == "UNRESOLVED" for item in record["requirements"])
    assert {condition["cond_id"] for item in record["requirements"] for condition in item["conditions"]} == {
        condition_id, "GOLD:SYNTHETIC-UNCLASSIFIED"}
    assert record["review"]["unconverted_condition_ids"] == ["GOLD:SYNTHETIC-UNCLASSIFIED"]


def test_n19_verified_applicant_type_or_uses_scalar_routes_without_promoting_unknowns():
    from datetime import date

    from tools.graphrag.evaluator import NEEDS_CHECK, SAT, UNK, Profile, evaluate_notice
    from tools.graphrag.regions import RegionGraph

    record = load_service()["KSTARTUP:178990"]
    assert record["review"]["logic_reviewed"] is True
    assert record["review"]["whole_notice_complete"] is False
    assert len(record["requirements"]) == 1
    requirement = record["requirements"][0]
    assert requirement["logic_basis"] == "explicit"
    assert requirement["logic_tree"]["operator"] == "OR"
    assert len(requirement["conditions"]) == 5
    # The approved scope metadata stays in the review source, while the runtime
    # projection connects exact typed predicates to existing profile fields.
    startup = next(c for c in requirement["conditions"] if c["cond_id"] == "GOLD:4U7GY2YWS4GWXNN2HO4E2VJH")
    founder = next(c for c in requirement["conditions"] if c["cond_id"] == "GOLD:ECWPXUUQ76VNWN5CSSF4KTWG")
    assert startup["applicability_scope"] is None and startup["object_scope"] is None
    assert founder["applicability_scope"] == "item-scoped approved condition"
    assert all(c["independently_required"] is False for c in requirement["conditions"])

    notice = {"notice_id": "KSTARTUP:178990", "source": "KSTARTUP", "conditions": [],
              "text_requirements": "reviewed", "gold_requirements": record["requirements"],
              "gold_review": record["review"]}
    # Venture is one satisfied alternative; sole-proprietor and applicant-type
    # alternatives can be false without overriding the reviewed OR.
    matched = evaluate_notice(notice, Profile(applicant_type=["일반기업"], business_types=["벤처기업"]), RegionGraph(),
                              today=date(2026, 12, 4))
    assert matched["requirements"][-1]["status"] == SAT
    assert matched["verdict"] == NEEDS_CHECK  # whole-notice gate stays closed

    no_route = evaluate_notice(notice, Profile(applicant_type=["일반기업"], business_types=["기타"]), RegionGraph(),
                               today=date(2026, 12, 4))
    assert no_route["requirements"][-1]["status"] == UNK  # unknown promotion/founder routes remain unknown
    assert no_route["verdict"] == NEEDS_CHECK

    founder_missing_readiness = evaluate_notice(notice, Profile(applicant_type=["예비창업자"]), RegionGraph(),
                                                today=date(2026, 12, 4))
    founder_result = next(c for c in founder_missing_readiness["conditions"]
                          if c.cond_id == "GOLD:ECWPXUUQ76VNWN5CSSF4KTWG")
    assert founder_result.status == UNK  # launch-readiness is not inferred from applicant type


def test_explicit_pre_founder_fact_matches_existing_applicant_type_exclusion():
    from datetime import date

    from tools.graphrag.evaluator import Profile, UNSAT, evaluate_gold_condition
    from tools.graphrag.gold_bridge import to_condition
    from tools.graphrag.regions import RegionGraph

    gold = {
        "gold_condition_id": "GOLD:SYNTHETIC-APPLICANT-EXCLUSION",
        "condition_type": "EXCLUSION",
        "field": "APPLICANT_TYPE",
        "operator": "IN",
        "value": ["예비창업자", "개인사업자", "법인설립 예정 기업"],
        "raw_text": "예비창업자, 개인사업자 및 법인설립 예정 기업은 신청 불가",
        "source_field": "service.eligibility_sections",
        "review_status": "VERIFIED",
    }
    condition = to_condition(gold, "KSTARTUP:SYNTHETIC", lambda _: (None, None))
    assert condition is not None

    blocked = evaluate_gold_condition(
        condition, Profile(applicant_type="일반인", pre_founder=True), RegionGraph(),
        profile_date=date(2026, 12, 4))
    sole_proprietor = evaluate_gold_condition(
        condition, Profile(applicant_type="개인사업자"), RegionGraph(),
        profile_date=date(2026, 12, 4))
    planned_corporation = evaluate_gold_condition(
        condition, Profile(applicant_type="법인설립 예정 기업"), RegionGraph(),
        profile_date=date(2026, 12, 4))
    allowed_type = evaluate_gold_condition(
        condition, Profile(applicant_type="일반기업", pre_founder=False), RegionGraph(),
        profile_date=date(2026, 12, 4))
    missing = evaluate_gold_condition(
        condition, Profile(), RegionGraph(), profile_date=date(2026, 12, 4))

    assert blocked.status == UNSAT
    assert sole_proprietor.status == UNSAT
    assert planned_corporation.status == UNSAT
    assert allowed_type.status == "UNKNOWN"  # 일반기업도 개인사업자일 수 있는데 화면에는 고를 값이 없다(2026-12-23)
    assert missing.status == "UNKNOWN"


def test_gap_certificate_requirement_uses_existing_certification_fact_values():
    from datetime import date

    from tools.graphrag.evaluator import Profile, SAT, evaluate_gold_condition
    from tools.graphrag.gold_bridge import to_condition
    from tools.graphrag.regions import RegionGraph

    gold = {
        "gold_condition_id": "GOLD:SYNTHETIC-GAP-REQUIRED",
        "condition_type": "ELIGIBILITY",
        "field": "CERTIFICATION",
        "operator": "EXISTS",
        "value": "GAP 인증",
        "raw_text": "신청일 기준으로 GAP 인증을 유지하고 있는 자",
        "source_field": "service.eligibility_sections",
        "review_status": "VERIFIED",
    }
    condition = to_condition(gold, "BIZINFO:SYNTHETIC", lambda _: (None, None))
    assert condition is not None

    has_gap = evaluate_gold_condition(
        condition, Profile(certifications=["GAP 인증"]), RegionGraph(), profile_date=date(2026, 12, 4))
    no_gap = evaluate_gold_condition(
        condition, Profile(certifications=[]), RegionGraph(), profile_date=date(2026, 12, 4))
    missing = evaluate_gold_condition(
        condition, Profile(certifications=None), RegionGraph(), profile_date=date(2026, 12, 4))

    assert has_gap.status == SAT
    assert no_gap.status == "UNKNOWN"  # 화면에 GAP 인증 선택지가 없어 '해당 없음'이 미보유를 뜻하지 않는다(2026-12-23)
    assert missing.status == "UNKNOWN"
