import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from api.schemas.eligibility import ApplicantProfile
from api.services.eligibility import _profile_for_engine
from tools.graphrag.evaluator import SAT, UNK, UNSAT, evaluate_gold_condition
from tools.graphrag.profile_fact_bindings import condition_from_v4_candidate
from tools.graphrag.regions import RegionGraph
from tests.local_data import skip_unless

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / "outputs/v4_condition_integration_20261208/v4_atomic_conditions.jsonl"
AS_OF = date(2026, 12, 8)
SUPPORTED_IDS = {"V4A:37C485EF55D1BEE83408A37B", "V4A:F7815EA90C7BCAC0735FEF2C"}


def supported_candidates():
    skip_unless(V4)
    rows = [json.loads(line) for line in V4.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {row["condition_id"]: row for row in rows if row["condition_id"] in SUPPORTED_IDS}


@pytest.mark.parametrize("condition_id,excluded_value", [
    ("V4A:37C485EF55D1BEE83408A37B", "SUSPENDED"),
    ("V4A:F7815EA90C7BCAC0735FEF2C", "CLOSED"),
])
@pytest.mark.parametrize("scenario,raw_value,expected", [
    ("matching_exclusion", "__MATCH__", UNSAT),
    ("nonmatching_status", "ACTIVE", SAT),
    ("missing_fact", None, UNK),
])
def test_actual_v4_atomic_conditions_evaluate_three_valued(
    condition_id, excluded_value, scenario, raw_value, expected
):
    candidate = supported_candidates()[condition_id]
    condition = condition_from_v4_candidate(candidate)
    assert condition is not None
    value = excluded_value if raw_value == "__MATCH__" else raw_value
    facts = [] if scenario == "missing_fact" else [{
        "fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": value,
        "object_id": "company-A", "object_type": "ENTERPRISE", "notice_id": candidate["notice_id"],
        "as_of": AS_OF.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION",
    }]
    from tools.graphrag.evaluator import Profile
    result = evaluate_gold_condition(condition, Profile(fact_contract={"facts": facts}, verified_fact_hashes=frozenset(hashlib.sha256(json.dumps(f,sort_keys=True,default=str).encode()).hexdigest() for f in facts)), RegionGraph(), profile_date=AS_OF)
    assert result.status == expected


def test_actual_binding_rejects_tampered_metadata_and_unreviewed_payload_binding():
    condition = condition_from_v4_candidate(supported_candidates()["V4A:37C485EF55D1BEE83408A37B"])
    assert condition is not None
    tampered = {**condition, "source_evidence_quote": "different quote"}
    tampered["profile_fact_binding"] = {"runtime_supported": True, "condition_id": tampered["cond_id"],
                                        "fact_id": "enterprise.operating_status", "operator": "EQ",
                                        "expected_value": "SUSPENDED"}
    from tools.graphrag.evaluator import Profile
    result = evaluate_gold_condition(tampered, Profile(), RegionGraph(), profile_date=AS_OF)
    assert result.status == UNK
    assert "profile_fact_binding_unverified" in result.flags


def test_actual_binding_requires_exact_predicate_domain_and_source_coordinate():
    candidate = supported_candidates()["V4A:37C485EF55D1BEE83408A37B"]
    for changed in (
        {**candidate, "predicate_text": "신청일 현재 폐업"},
        {**candidate, "domain": "COMMON_REQUIRED"},
        {**candidate, "evidence": [{**candidate["evidence"][0], "start_char": 9}]},
    ):
        assert condition_from_v4_candidate(changed) is None


def test_invalid_review_strength_cannot_be_bypassed_by_registered_binding():
    condition = condition_from_v4_candidate(supported_candidates()["V4A:37C485EF55D1BEE83408A37B"])
    assert condition is not None
    condition["strength_basis"] = "INVALID_REVIEW"
    from tools.graphrag.evaluator import Profile
    result = evaluate_gold_condition(condition, Profile(fact_contract={"facts": [{
        "fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": "SUSPENDED",
        "object_id": "company-A", "object_type": "ENTERPRISE", "notice_id": condition["notice_id"],
        "as_of": AS_OF.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION",
    }]}), RegionGraph(), profile_date=AS_OF)
    assert result.status == UNK
    assert "invalid_reviewed_strength" in result.flags


def test_api_fact_contract_is_passed_to_engine_profile():
    applicant = ApplicantProfile(fact_contract={"facts": [{
        "fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": "SUSPENDED",
        "object_id": "company-A", "object_type": "ENTERPRISE", "notice_id": "BIZINFO:PBLN_000000000126184",
        "as_of": AS_OF.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION",
    }]})
    profile = _profile_for_engine(applicant)
    condition = condition_from_v4_candidate(supported_candidates()["V4A:37C485EF55D1BEE83408A37B"])
    result = evaluate_gold_condition(condition, profile, RegionGraph(), profile_date=AS_OF)
    assert result.status == UNK  # API source label is not a server attestation
    assert not profile.verified_fact_hashes
    assert result.strength == "soft"


def test_unresolved_more_specific_fact_shadows_provided_common_fact():
    candidate = supported_candidates()["V4A:37C485EF55D1BEE83408A37B"]
    condition = condition_from_v4_candidate(candidate)
    facts = [
        {"fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": "ACTIVE",
         "object_id": "company-A", "object_type": "ENTERPRISE", "as_of": AS_OF.isoformat(),
         "source_kind": "GOVERNMENT_VERIFICATION"},
        {"fact_id": "enterprise.operating_status", "state": "CONFLICT", "value": None,
         "object_id": "company-A", "object_type": "ENTERPRISE", "notice_id": candidate["notice_id"],
         "as_of": AS_OF.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION"},
    ]
    from tools.graphrag.evaluator import Profile
    result = evaluate_gold_condition(condition, Profile(fact_contract={"facts": facts}, verified_fact_hashes=frozenset(hashlib.sha256(json.dumps(f,sort_keys=True,default=str).encode()).hexdigest() for f in facts)), RegionGraph(), profile_date=AS_OF)
    assert result.status == UNK


@pytest.mark.parametrize("valid_from,valid_until,expected", [
    ("2026-12-08", "2026-12-08", UNSAT),
    ("2026-12-09", None, UNK),
    (None, "2026-12-07", UNK),
    ("not-a-date", None, UNK),
])
def test_actual_fact_validity_boundaries_and_malformed_dates(valid_from, valid_until, expected):
    candidate = supported_candidates()["V4A:37C485EF55D1BEE83408A37B"]
    condition = condition_from_v4_candidate(candidate)
    fact = {"fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": "SUSPENDED",
            "object_id": "company-A", "object_type": "ENTERPRISE", "notice_id": candidate["notice_id"],
            "as_of": AS_OF.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION"}
    if valid_from is not None:
        fact["valid_from"] = valid_from
    if valid_until is not None:
        fact["valid_until"] = valid_until
    from tools.graphrag.evaluator import Profile
    result = evaluate_gold_condition(condition, Profile(fact_contract={"facts": [fact]}, verified_fact_hashes=frozenset([hashlib.sha256(json.dumps(fact,sort_keys=True,default=str).encode()).hexdigest()])), RegionGraph(), profile_date=AS_OF)
    assert result.status == expected


def test_actual_binding_is_unknown_for_wrong_or_missing_reference_date():
    candidate = supported_candidates()["V4A:37C485EF55D1BEE83408A37B"]
    condition = condition_from_v4_candidate(candidate)
    fact = {"fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": "SUSPENDED",
            "object_id": "company-A", "object_type": "ENTERPRISE", "notice_id": candidate["notice_id"],
            "as_of": "2026-12-07", "source_kind": "GOVERNMENT_VERIFICATION"}
    from tools.graphrag.evaluator import Profile
    profile = Profile(fact_contract={"facts": [fact]}, verified_fact_hashes=frozenset([hashlib.sha256(json.dumps(fact,sort_keys=True,default=str).encode()).hexdigest()]))
    assert evaluate_gold_condition(condition, profile, RegionGraph(), profile_date=AS_OF).status == UNK
    assert evaluate_gold_condition(condition, profile, RegionGraph(), profile_date=None).status == UNK
