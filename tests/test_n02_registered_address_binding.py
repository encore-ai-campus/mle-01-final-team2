from datetime import date

from api.schemas.eligibility import ApplicantProfile, ProfileFact, ProfileFactContract
from api.services.eligibility import EngineEligibilityService


NOTICE_ID = "BIZINFO:PBLN_000000000120964"
CONDITION_ID = "GOLD:HXW6HYKQAZ7PP3RDTYZVVJVO"
AS_OF = date(2026, 12, 4)


def _service():
    return EngineEligibilityService(
        use_cleaned=True,
        live=False,
        as_of=AS_OF,
        include_development_gold=False,
    )


def _profile(registered_address=None):
    profile = {
        # This is only the legacy general site location. It must not stand in
        # for a registered address, even when it is outside Gyeongju.
        "region": "REGION:4711000000",
        "applicant_type": "일반기업",
        "business_start_date": "2014-09-22",
        "pre_founder": False,
    }
    if registered_address is not None:
        profile["fact_contract"] = ProfileFactContract(
            facts=[
                ProfileFact(
                    fact_id="business_site.registered_address",
                    state="PROVIDED",
                    value=registered_address,
                    object_id="application-site-1",
                    object_type="OTHER",
                    notice_id=NOTICE_ID,
                    as_of=AS_OF,
                    source="reviewed registration-address fact",
                    source_kind="APPLICANT_DECLARATION",
                )
            ]
        )
    return ApplicantProfile(**profile)


def _condition(profile):
    response = _service().judge_notice(NOTICE_ID, profile).model_dump(mode="json")
    result = next(row for row in response["results"] if row.get("notice_id") == NOTICE_ID)
    condition = next(row for row in result["conditions"] if row.get("cond_id") == CONDITION_ID)
    return result, condition


def test_general_site_region_does_not_substitute_for_registered_address():
    result, condition = _condition(_profile())

    assert condition["status"] == "UNKNOWN"
    assert "profile_fact_missing_or_ambiguous" in condition["flags"]  # 사업장 지역으로 본점 주소를 대신하지 않았다
    assert result["verdict"] == "NEEDS_CHECK"


def test_registered_gyeongju_address_satisfies_the_approved_condition():
    _, condition = _condition(_profile("REGISTERED|REGION:4713000000"))

    assert condition["status"] == "SATISFIED"


def test_registered_address_outside_gyeongju_is_a_hard_failure():
    result, condition = _condition(_profile("REGISTERED|REGION:4711000000"))

    assert condition["status"] == "UNSATISFIED"
    assert result["verdict"] == "NOT_ELIGIBLE"


def test_explicitly_unregistered_site_is_a_hard_failure():
    result, condition = _condition(_profile("UNREGISTERED"))

    assert condition["status"] == "UNSATISFIED"
    assert result["verdict"] == "NOT_ELIGIBLE"
