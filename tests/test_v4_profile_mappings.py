"""Generic v4 profile mappings and three-valued boundary regressions."""
from datetime import date
import hashlib

import pytest

from tools.graphrag.evaluator import Profile, SAT, UNK, UNSAT
from tools.graphrag.regions import RegionGraph
from tools.graphrag.v4_track_runner import _adapt_reviewed_scalar, _evaluate_with_source_trust
from api.schemas.eligibility import ApplicantProfile
from api.services.eligibility import _profile_for_engine

TODAY = date(2026, 12, 17)


def reviewed_atom(field, operator, value, *, scope="기업 신청자"):
    text = f"Reviewed requirement: {field} {operator} {value}"
    digest = hashlib.sha256(text.encode()).hexdigest()
    return ({
        "condition_id": f"SYN:{field}",
        "notice_id": "SYN:GENERIC",
        "field": field,
        "operator": operator,
        "value": value,
        "domain": "COMMON_REQUIRED",
        "condition_role": "REQUIRED",
        "strength": "hard",
        "strength_basis": "REVIEWED_EXPLICIT",
        "assessment": "REVIEW_CANDIDATE",
        "profile_mapping": "profile-mapping-v1",
        "execution_blockers": [],
        "engine_scalar_supported": True,
        "applicability_scope": scope,
        "evaluation_phase": "APPLICATION",
        "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE",
        "provenance": [{"namespace": "FINAL_REVIEW"}],
        "evidence": [{
            "chunk_id": "SYN:SOURCE",
            "start_char": 0,
            "end_char": len(text),
            "evidence_quote": text,
            "text_sha256": digest,
            "coordinate_basis": "SECTION_UNICODE_CODE_POINT_END_EXCLUSIVE",
        }],
    }, {"SYN:SOURCE": {"notice_id": "SYN:GENERIC", "text": text, "content_hash": digest}})


def run(atom, evidence, profile):
    condition, blocker = _adapt_reviewed_scalar(atom, selected_track="SYN:TRACK",
                                                negate=False, evidence_index=evidence)
    assert blocker is None
    return _evaluate_with_source_trust(condition, profile, RegionGraph(), TODAY).status


@pytest.mark.parametrize(("sectors", "expected"), [
    (["IT"], SAT),
    (["생명공학"], SAT),
    (["OTHER"], UNSAT),
    (None, UNK),
    (["전자부품 제조업"], UNK),
])
def test_industry_mapping_requires_explicit_recognized_sector(sectors, expected):
    atom, evidence = reviewed_atom("INDUSTRY", "IN", ["정보통신 IT", "생명공학 BT"])
    profile = Profile(industry_sectors=sectors)
    assert run(atom, evidence, profile) == expected


def test_api_profile_exposes_industry_sector_to_the_engine():
    profile = _profile_for_engine(ApplicantProfile(industry_sectors=["IT"]))
    assert profile.industry_sectors == ["IT"]


@pytest.mark.parametrize(("origin", "expected"), [
    ("FOREIGN", SAT),
    ("DOMESTIC", UNSAT),
    (None, UNK),
])
def test_global_applicant_origin_mapping_keeps_missing_distinct(origin, expected):
    atom, evidence = reviewed_atom("APPLICANT_ORIGIN", "EQ", "FOREIGN", scope="global applicants")
    assert run(atom, evidence, Profile(applicant_origin=origin)) == expected


@pytest.mark.parametrize(("intent", "expected"), [
    (True, SAT),
    (False, UNSAT),
    (None, UNK),
])
def test_market_entry_intent_mapping_keeps_missing_distinct(intent, expected):
    atom, evidence = reviewed_atom("MARKET_ENTRY_INTENT", "EQ", True, scope="global applicants")
    assert run(atom, evidence, Profile(market_entry_intent=intent)) == expected


@pytest.mark.parametrize(("types", "expected"), [
    (["벤처기업"], SAT),
    (["기타"], UNSAT),
    (None, UNK),
])
def test_business_type_mapping_uses_explicit_profile_values(types, expected):
    atom, evidence = reviewed_atom("BUSINESS_TYPE", "EQ", "벤처기업")
    assert run(atom, evidence, Profile(business_types=types)) == expected


@pytest.mark.parametrize(("applicant_type", "expected"), [
    ("예비창업자", SAT),
    ("일반기업", UNSAT),
    (None, UNK),
])
def test_applicant_type_mapping_preserves_missing_and_explicit_mismatch(applicant_type, expected):
    atom, evidence = reviewed_atom("APPLICANT_TYPE", "EQ", "예비창업자", scope="창업 신청 트랙")
    assert run(atom, evidence, Profile(applicant_type=applicant_type)) == expected


@pytest.mark.parametrize(("age", "expected"), [
    (6.4, SAT),
    (6.75, UNK),
    (7.0, UNK),
    (7.5, UNSAT),
    (None, UNK),
])
def test_business_age_mapping_keeps_three_valued_threshold_boundary(age, expected):
    atom, evidence = reviewed_atom("BUSINESS_AGE", "LT", 7, scope="startup company track")
    assert run(atom, evidence, Profile(business_age_years=age, pre_founder=False)) == expected


@pytest.mark.parametrize(("career", "expected"), [
    (4.99, SAT), (5.0, UNSAT), (5.01, UNSAT), (None, UNK),
])
def test_individual_career_mapping_is_separate_from_enterprise_age(career, expected):
    atom, evidence = reviewed_atom("PERSON_CAREER_YEARS", "LT", 5, scope="individual applicant")
    profile = Profile(individual_career_years=career, business_age_years=1)
    assert run(atom, evidence, profile) == expected


def test_personal_career_mapping_rejects_enterprise_scope():
    atom, evidence = reviewed_atom("PERSON_CAREER_YEARS", "GTE", 5, scope="기업")
    condition, blocker = _adapt_reviewed_scalar(atom, selected_track="SYN:TRACK", negate=False,
                                                evidence_index=evidence)
    assert blocker == "personal-career condition lacks individual scope"
    assert condition["attribute"] == "v4_unsupported"


def support_atom(*, program_types=("EQUITY_VALUATION",), event_types=("RECEIVED",), years=3,
                 recipient_scope="ENTERPRISE"):
    atom, evidence = reviewed_atom("PRIOR_SUPPORT_HISTORY", "MATCHES_WITHIN_YEARS", True,
                                   scope="enterprise support history")
    atom["history_mapping"] = {
        "program_types": list(program_types), "event_types": list(event_types),
        "lookback_years": years, "recipient_scope": recipient_scope,
    }
    return atom, evidence


@pytest.mark.parametrize(("complete", "rows", "negate", "expected"), [
    (True, [{"program_type": "EQUITY_VALUATION", "recipient_scope": "ENTERPRISE",
             "event_type": "RECEIVED", "event_date": date(2023, 12, 17)}], True, UNSAT),
    (True, [{"program_type": "OTHER", "recipient_scope": "ENTERPRISE",
             "event_type": "RECEIVED", "event_date": date(2025, 1, 1)}], True, SAT),
    (True, [], True, SAT),
    (None, None, True, UNK),
    (False, [], True, UNK),
])
def test_support_history_respects_program_scope_completeness_and_window(complete, rows, negate, expected):
    atom, evidence = support_atom()
    condition, blocker = _adapt_reviewed_scalar(atom, selected_track="SYN:TRACK", negate=negate,
                                                evidence_index=evidence)
    assert blocker is None
    result = _evaluate_with_source_trust(
        condition, Profile(support_history_complete=complete, support_history=rows),
        RegionGraph(), TODAY)
    assert result.status == expected


def test_support_history_window_boundary_is_inclusive_and_future_events_are_ignored():
    atom, evidence = support_atom()
    condition, blocker = _adapt_reviewed_scalar(atom, selected_track="SYN:TRACK", negate=False,
                                                evidence_index=evidence)
    assert blocker is None
    for event_date, expected in ((date(2023, 12, 16), UNSAT),
                                 (date(2023, 12, 17), SAT),
                                 (date(2026, 12, 18), UNSAT)):
        profile = Profile(support_history_complete=True, support_history=[{
            "program_type": "EQUITY_VALUATION", "recipient_scope": "ENTERPRISE",
            "event_type": "RECEIVED", "event_date": event_date,
        }])
        assert _evaluate_with_source_trust(condition, profile, RegionGraph(), TODAY).status == expected


def test_support_history_requires_reference_date_and_valid_event_records():
    atom, evidence = support_atom()
    condition, blocker = _adapt_reviewed_scalar(atom, selected_track="SYN:TRACK", negate=False,
                                                evidence_index=evidence)
    assert blocker is None
    complete_empty = Profile(support_history_complete=True, support_history=[])
    assert _evaluate_with_source_trust(condition, complete_empty, RegionGraph(), None).status == UNK
    malformed = Profile(support_history_complete=True, support_history=[{
        "program_type": "EQUITY_VALUATION", "recipient_scope": "ENTERPRISE",
        "event_type": "RECEIVED", "event_date": "unknown",
    }])
    assert _evaluate_with_source_trust(condition, malformed, RegionGraph(), TODAY).status == UNK


def test_api_profile_keeps_personal_career_and_support_history_explicit():
    profile = ApplicantProfile(individual_career_years=5, business_age_years=1,
                               support_history_complete=True, support_history=[])
    engine_profile = _profile_for_engine(profile)
    assert engine_profile.individual_career_years == 5
    assert engine_profile.business_age_years == 1
    assert engine_profile.support_history_complete is True


def test_synthetic_history_and_career_mapping_decisionability_gain():
    career_atom, career_evidence = reviewed_atom("PERSON_CAREER_YEARS", "LT", 5,
                                                 scope="individual applicant")
    support, support_evidence = support_atom()
    support_condition, blocker = _adapt_reviewed_scalar(
        support, selected_track="SYN:TRACK", negate=True, evidence_index=support_evidence)
    assert blocker is None
    profiles = [
        Profile(individual_career_years=4.99),
        Profile(individual_career_years=5),
        Profile(individual_career_years=5.01),
        Profile(),
        Profile(support_history_complete=True, support_history=[{
            "program_type": "EQUITY_VALUATION", "recipient_scope": "ENTERPRISE",
            "event_type": "RECEIVED", "event_date": date(2025, 1, 1)}]),
        Profile(support_history_complete=True, support_history=[{
            "program_type": "OTHER", "recipient_scope": "ENTERPRISE",
            "event_type": "RECEIVED", "event_date": date(2025, 1, 1)}]),
        Profile(support_history_complete=True, support_history=[]),
        Profile(support_history_complete=True, support_history=[{
            "program_type": "EQUITY_VALUATION", "recipient_scope": "ENTERPRISE",
            "event_type": "RECEIVED", "event_date": date(2023, 12, 17)}]),
        Profile(support_history_complete=True, support_history=[{
            "program_type": "EQUITY_VALUATION", "recipient_scope": "ENTERPRISE",
            "event_type": "RECEIVED", "event_date": date(2023, 12, 16)}]),
        Profile(support_history_complete=None, support_history=None),
    ]
    after = [
        run(career_atom, career_evidence, profiles[0]),
        run(career_atom, career_evidence, profiles[1]),
        run(career_atom, career_evidence, profiles[2]),
        run(career_atom, career_evidence, profiles[3]),
        *[_evaluate_with_source_trust(support_condition, profile, RegionGraph(), TODAY).status
          for profile in profiles[4:]],
    ]
    career_disabled = dict(career_atom)
    career_disabled.pop("profile_mapping")
    career_before_condition, _ = _adapt_reviewed_scalar(
        career_disabled, selected_track="SYN:TRACK", negate=False, evidence_index=career_evidence)
    career_before = [_evaluate_with_source_trust(career_before_condition, profile, RegionGraph(), TODAY).status
                     for profile in profiles[:4]]
    support_disabled = dict(support)
    support_disabled.pop("profile_mapping")
    support_disabled_condition, blocker = _adapt_reviewed_scalar(
        support_disabled, selected_track="SYN:TRACK", negate=True, evidence_index=support_evidence)
    assert blocker == "application scope is not covered by the field adapter"
    support_before = [_evaluate_with_source_trust(support_disabled_condition, profile, RegionGraph(), TODAY).status
                      for profile in profiles[4:]]
    before = career_before + support_before
    assert before == [UNK] * 10
    assert after == [SAT, UNSAT, UNSAT, UNK, UNSAT, SAT, SAT, UNSAT, SAT, UNK]
    assert sum(status != UNK for status in after) == 8


def test_n18_style_age_or_pre_founder_exception_is_combined_as_reviewed():
    from tools.graphrag.evaluator import evaluate_tree

    applicant, applicant_evidence = reviewed_atom(
        "APPLICANT_TYPE", "EQ", "예비창업자", scope="startup application track")
    age, age_evidence = reviewed_atom("BUSINESS_AGE", "LT", 7, scope="startup company track")
    applicant_condition, applicant_blocker = _adapt_reviewed_scalar(
        applicant, selected_track="SYN:TRACK", negate=False, evidence_index=applicant_evidence)
    age_condition, age_blocker = _adapt_reviewed_scalar(
        age, selected_track="SYN:TRACK", negate=False, evidence_index=age_evidence)
    assert applicant_blocker is age_blocker is None
    root = {"node_type": "LOGICAL_GROUP", "operator": "OR", "children": [
        {"node_type": "CONDITION_REF", "condition_id": applicant["condition_id"]},
        {"node_type": "CONDITION_REF", "condition_id": age["condition_id"]},
    ]}

    def verdict(profile):
        statuses = {
            applicant["condition_id"]: _evaluate_with_source_trust(
                applicant_condition, profile, RegionGraph(), TODAY).status,
            age["condition_id"]: _evaluate_with_source_trust(
                age_condition, profile, RegionGraph(), TODAY).status,
        }
        return evaluate_tree(root, statuses)

    assert verdict(Profile(applicant_type="일반기업", business_age_years=6, pre_founder=False)) == SAT
    assert verdict(Profile(applicant_type="일반기업", business_age_years=None, pre_founder=False)) == UNK
    assert verdict(Profile(applicant_type="일반기업", business_age_years=12, pre_founder=False)) == UNSAT
    assert verdict(Profile(applicant_type="예비창업자", business_age_years=12, pre_founder=True)) == SAT
