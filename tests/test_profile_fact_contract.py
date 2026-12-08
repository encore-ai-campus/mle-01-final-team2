from datetime import date

import pytest
from pydantic import ValidationError

from api.schemas.eligibility import ApplicantProfile, ProfileFact, ProfileFactContract, resolve_profile_fact_record
from tools.graphrag.evaluator import Profile


def test_legacy_profile_round_trips_with_absent_fact_contract():
    profile = ApplicantProfile(region="REGION:11")
    assert profile.fact_contract is None
    restored = ApplicantProfile.model_validate(profile.model_dump())
    assert restored.region == "REGION:11"
    assert restored.fact_contract is None
    assert Profile(**restored.model_dump(exclude={"fact_contract"})).fact_contract is None


def test_profile_fact_contract_v2_is_accepted_and_round_trips():
    profile = ApplicantProfile(fact_contract={"schema_version": "profile-facts-v2", "facts": []})
    restored = ApplicantProfile.model_validate(profile.model_dump(mode="json"))
    assert restored.fact_contract.schema_version == "profile-facts-v2"


def test_absent_contract_and_confirmed_empty_fact_list_are_distinct():
    absent = ApplicantProfile()
    unspecified = ApplicantProfile(fact_contract={})
    empty = ApplicantProfile(fact_contract={"facts": []})
    assert absent.fact_contract is None
    assert unspecified.fact_contract.facts is None
    assert empty.fact_contract is not None
    assert empty.fact_contract.facts == []
    assert empty.model_dump(mode="json")["fact_contract"]["facts"] == []


def test_none_false_and_empty_list_keep_distinct_meanings():
    contract = ProfileFactContract(facts=[
        {"fact_id": "enterprise.manual_flag", "state": "PROVIDED", "value": False,
         "object_id": "applicant", "object_type": "ENTERPRISE"},
        {"fact_id": "enterprise.certifications", "state": "PROVIDED", "value": [],
         "object_id": "applicant", "object_type": "ENTERPRISE"},
        {"fact_id": "enterprise.tax_arrears.national", "state": "MISSING",
         "object_id": "applicant", "object_type": "ENTERPRISE"},
    ])
    assert contract.get_fact("enterprise.manual_flag", object_id="applicant").value is False
    assert contract.get_fact("enterprise.certifications", object_id="applicant").value == []
    assert contract.get_fact("enterprise.tax_arrears.national", object_id="applicant").value is None
    assert contract.get_fact("enterprise.tax_arrears.national", object_id="applicant").state == "MISSING"


def test_fact_status_and_numeric_input_validation():
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="enterprise.listed", state="PROVIDED", value=None)
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="enterprise.listed", state="MISSING", value=False)
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="enterprise.count", state="PROVIDED", value=float("nan"))
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="enterprise.certification", state="PROVIDED", value="ISO", valid_from=date(2025, 1, 1),
                    valid_until=date(2024, 12, 31))


def test_object_and_notice_track_scope_are_not_merged():
    contract = ProfileFactContract(facts=[
        {"fact_id": "factory.area", "state": "PROVIDED", "value": 100, "unit": "M2",
         "object_id": "factory-a", "object_type": "FACTORY", "notice_id": "N1", "track_id": "T1"},
        {"fact_id": "factory.building_use", "state": "PROVIDED", "value": "INDUSTRIAL",
         "object_id": "factory-b", "object_type": "FACTORY", "notice_id": "N1", "track_id": "T1"},
        {"fact_id": "certification.issued", "state": "PROVIDED", "value": True, "issuer": "Accreditation Body",
         "object_id": "enterprise", "object_type": "ENTERPRISE", "valid_until": "2026-12-31"},
    ])
    assert contract.get_fact("factory.area", notice_id="N1", track_id="T1", object_id="factory-a").value == 100
    assert contract.get_fact("factory.area", notice_id="N1", track_id="T1", object_id="factory-b") is None
    assert contract.get_fact("factory.building_use", notice_id="N1", track_id="T1", object_id="factory-a") is None
    assert contract.get_fact("certification.issued", object_id="enterprise").valid_until == date(2026, 12, 31)


def test_duplicate_fact_conflict_requires_explicit_conflict_state():
    with pytest.raises(ValidationError):
        ProfileFactContract(facts=[
            {"fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": "ACTIVE"},
            {"fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": "CLOSED"},
        ])
    conflict = ProfileFactContract(facts=[
        {"fact_id": "enterprise.operating_status", "state": "CONFLICT", "object_id": "applicant", "object_type": "ENTERPRISE"},
    ])
    assert conflict.get_fact("enterprise.operating_status", object_id="applicant").state == "CONFLICT"


def test_track_selection_must_be_checked_against_notice_specific_catalog():
    contract = ProfileFactContract(track_selections=[
        {"notice_id": "N1", "track_id": "T1"},
        {"notice_id": "N2", "track_id": "T9"},
        {"notice_id": "N3", "state": "MISSING"},
    ])
    assert contract.validate_track_catalog({"N1": {"T1", "T2"}, "N2": {"T2"}}) == ["N2"]
    assert contract.validate_track_catalog({"N1": {"T1", "T2"}}) == ["N2"]
    with pytest.raises(ValidationError):
        ApplicantProfile(fact_contract={"track_selections": [{"notice_id": "N1", "state": "PROVIDED"}]})


def test_selected_fact_families_enforce_enums_units_and_code_system():
    assert ProfileFact(fact_id="enterprise.operating_status", state="PROVIDED", value="CLOSED",
                       object_id="applicant", object_type="ENTERPRISE").value == "CLOSED"
    assert ProfileFact(fact_id="enterprise.tax_arrears.local", state="PROVIDED", value=False,
                       object_id="applicant", object_type="ENTERPRISE").value is False
    assert ProfileFact(fact_id="enterprise.industry_code", state="PROVIDED", value="10.1", code_system="KSIC",
                       object_id="applicant", object_type="ENTERPRISE").code_system == "KSIC"
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="enterprise.operating_status", state="PROVIDED", value="UNKNOWN",
                    object_id="applicant", object_type="ENTERPRISE")
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="enterprise.tax_arrears.local", state="PROVIDED", value="false",
                    object_id="applicant", object_type="ENTERPRISE")
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="enterprise.industry_code", state="PROVIDED", value="10.1",
                    object_id="applicant", object_type="ENTERPRISE")
    with pytest.raises(ValidationError):
        ProfileFact(fact_id="business_site.area", state="PROVIDED", value=120, unit="KM")


def test_legal_form_tax_status_and_succession_have_separate_typed_codes():
    common = {"state": "PROVIDED", "object_id": "applicant", "object_type": "ENTERPRISE", "as_of": "2026-12-08"}
    legal = ProfileFact(fact_id="enterprise.legal_form", value="CORPORATION", code_system="KR_LEGAL_FORM_V1", **common)
    progress = ProfileFact(fact_id="enterprise.succession_status", value="IN_PROGRESS", **common)
    intent = ProfileFact(fact_id="enterprise.succession_intent", value="INTENDED", **common)
    assert legal.value != "INDIVIDUAL_BUSINESS"
    assert progress.fact_id != intent.fact_id
    for data in (
        {"fact_id": "enterprise.legal_form", "value": "SME", "code_system": "KR_LEGAL_FORM_V1", **common},
        {"fact_id": "enterprise.legal_form", "value": "CORPORATION", "code_system": "UNKNOWN", **common},
        {"fact_id": "enterprise.tax_arrears", "value": True, **common},
        {"fact_id": "enterprise.tax_arrears.national", "value": 1, **common},
        {"fact_id": "enterprise.succession_status", "value": "WILLING", **common},
    ):
        with pytest.raises(ValidationError):
            ProfileFact(**data)


def test_same_fact_may_differ_only_by_explicit_context_key():
    contract = ProfileFactContract(facts=[
        {"fact_id": "enterprise.tax_arrears.national", "state": "PROVIDED", "value": False,
         "object_id": "applicant", "object_type": "ENTERPRISE", "as_of": "2026-12-01", "source": "declaration"},
        {"fact_id": "enterprise.tax_arrears.national", "state": "PROVIDED", "value": True,
         "object_id": "applicant", "object_type": "ENTERPRISE", "as_of": "2026-12-08", "source": "declaration"},
    ])
    assert contract.get_fact("enterprise.tax_arrears.national", object_id="applicant", as_of=date(2026, 12, 1)).value is False
    assert contract.get_fact("enterprise.tax_arrears.national", object_id="applicant", as_of=date(2026, 12, 8)).value is True


def test_shared_fact_resolver_does_not_filter_conflict_behind_provided():
    common = {"fact_id": "enterprise.operating_status", "object_type": "ENTERPRISE",
              "object_id": "company-A", "as_of": "2026-12-08", "track_id": None, "notice_id": "N1"}
    rows = [{**common, "state": "PROVIDED", "value": "ACTIVE"},
            {**common, "state": "CONFLICT", "value": None}]
    assert resolve_profile_fact_record(rows, fact_id=common["fact_id"], notice_id="N1", track_id=None,
                                       object_type="ENTERPRISE", object_id="company-A",
                                       as_of=date(2026, 12, 8)) is None


def test_specific_conflict_shadows_common_fact_and_common_is_used_when_no_override():
    base = {"fact_id": "enterprise.operating_status", "object_type": "ENTERPRISE",
            "object_id": "company-A", "as_of": "2026-12-08", "track_id": None}
    common = {**base, "state": "PROVIDED", "value": "ACTIVE", "notice_id": None}
    specific_conflict = {**base, "state": "CONFLICT", "value": None, "notice_id": "N1"}
    def select(rows, notice):
        return resolve_profile_fact_record(rows, fact_id=base["fact_id"], notice_id=notice, track_id=None,
                                           object_type="ENTERPRISE", object_id="company-A",
                                           as_of=date(2026, 12, 8))
    assert select([common, specific_conflict], "N1") is None
    assert select([common], "N2")["value"] == "ACTIVE"
    contract = ProfileFactContract(facts=[
        {**common, "state": "PROVIDED", "value": "ACTIVE"},
        {**specific_conflict, "state": "CONFLICT", "value": None},
    ])
    assert contract.resolve_fact(base["fact_id"], notice_id="N1", track_id=None, object_type="ENTERPRISE",
                                 object_id="company-A", as_of=date(2026, 12, 8)) is None


def test_multiple_same_scope_facts_and_unspecified_multiple_objects_are_ambiguous():
    base = {"fact_id": "enterprise.operating_status", "object_type": "ENTERPRISE",
            "as_of": "2026-12-08", "notice_id": "N1", "track_id": None,
            "state": "PROVIDED", "value": "ACTIVE"}
    rows = [{**base, "object_id": "company-A"}, {**base, "object_id": "company-B"}]
    assert resolve_profile_fact_record(rows, fact_id=base["fact_id"], notice_id="N1", track_id=None,
                                       object_type="ENTERPRISE", object_id=None,
                                       as_of=date(2026, 12, 8)) is None
    duplicate = [{**base, "object_id": "company-A"}, {**base, "object_id": "company-A", "value": "CLOSED"}]
    assert resolve_profile_fact_record(duplicate, fact_id=base["fact_id"], notice_id="N1", track_id=None,
                                       object_type="ENTERPRISE", object_id="company-A",
                                       as_of=date(2026, 12, 8)) is None
