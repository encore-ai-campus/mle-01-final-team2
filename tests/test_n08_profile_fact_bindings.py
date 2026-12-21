from datetime import date
from pathlib import Path

from tools.graphrag.profile_fact_bindings import PROFILE_FACT_BINDINGS
from tools.graphrag.evaluator import Profile, SAT, UNSAT, UNK, evaluate_gold_condition, evaluate_profile_fact_binding
from tools.graphrag.gold_bridge import load
from tools.graphrag.label_eval import resolve_region
from tools.graphrag.regions import RegionGraph


AS_OF = date(2026, 12, 18)
NOTICE_ID = "BIZINFO:PBLN_000000000117995"
N20_NOTICE_ID = "KSTARTUP:178445"
HQ_ID = "GOLD:O6U26VAK3ZOX77LV642OA2YK"
SITE_ID = "GOLD:WGR3ADSM74UKPQUKFD4Y7P7M"
INDUSTRY_ID = "GOLD:KBIDA2HHOYVOUOMGQCXGEEVO"
N20_SITE_ID = "GOLD:IHZZPRRTR6FDUBPVSBXT2A5D"


def _conditions():
    loaded = load(Path("data/reviews/requirements"), splits=("service",), resolve_region=resolve_region)
    conditions = {}
    for requirement in loaded[NOTICE_ID]["requirements"]:
        for condition in requirement["conditions"]:
            if condition["cond_id"] in {HQ_ID, SITE_ID, INDUSTRY_ID}:
                conditions[condition["cond_id"]] = condition
    return conditions


def _n20_condition():
    loaded = load(Path("data/reviews/requirements"), splits=("service",), resolve_region=resolve_region)
    for requirement in loaded[N20_NOTICE_ID]["requirements"]:
        for condition in requirement["conditions"]:
            if condition["cond_id"] == N20_SITE_ID:
                return condition
    raise AssertionError(f"N20 condition {N20_SITE_ID} was not loaded")


def _fact_profile(fact_id, value, *, object_type="ENTERPRISE", object_id="enterprise-1", code_system=None,
                  industry_sectors=None, sme_status=None, notice_id=NOTICE_ID):
    fact = {
        "fact_id": fact_id, "state": "PROVIDED", "value": value,
        "object_id": object_id, "object_type": object_type, "notice_id": notice_id,
        "as_of": AS_OF.isoformat(), "source_kind": "APPLICANT_DECLARATION",
    }
    if code_system:
        fact["code_system"] = code_system
    return Profile(fact_contract={"facts": [fact]}, industry_sectors=industry_sectors, sme_status=sme_status)


def test_industry_code_matching_is_hierarchical_and_fail_closed():
    conditions = _conditions()
    cond = conditions[INDUSTRY_ID]

    def status(code, sectors=None):
        profile = _fact_profile("enterprise.industry_code", code, code_system="KSIC", industry_sectors=sectors)
        return evaluate_profile_fact_binding(cond, profile, AS_OF)[0]

    assert status("46331") == SAT
    assert status("G46") == UNK
    assert status("C26") == UNSAT
    assert status("334") == UNK
    assert status("33402") == UNK
    assert status("33402", ["불건전 영상게임기 제조업"]) == SAT
    assert status("33402", ["일반 영상게임기 제조업"]) == UNK
    assert status("47859") == UNK
    assert status("47859", ["성인용품 판매점"]) == SAT
    assert status("41225") == UNSAT
    assert status("66") == UNK
    assert status("94") == UNK
    assert evaluate_profile_fact_binding(
        cond, _fact_profile("enterprise.industry_code", "46331", code_system="OTHER"), AS_OF
    )[0] == UNK


def test_industry_exclusion_keeps_single_gold_negation():
    cond = _conditions()[INDUSTRY_ID]
    excluded = _fact_profile("enterprise.industry_code", "46331", code_system="KSIC")
    allowed = _fact_profile("enterprise.industry_code", "C26", code_system="KSIC")

    assert evaluate_gold_condition(cond, excluded, RegionGraph(), profile_date=AS_OF).status == UNSAT
    assert evaluate_gold_condition(cond, allowed, RegionGraph(), profile_date=AS_OF).status == SAT


def test_hq_and_business_site_are_typed_separate_or_branches():
    conditions = _conditions()
    hq = conditions[HQ_ID]
    site = conditions[SITE_ID]

    def address_profile(object_type, address, object_id):
        return _fact_profile("business_site.registered_address", address, object_type=object_type, object_id=object_id)

    assert evaluate_profile_fact_binding(
        hq, address_profile("HEADQUARTERS", "REGISTERED|REGION:4146000000", "hq-1"), AS_OF
    )[0] == SAT
    assert evaluate_profile_fact_binding(
        hq, address_profile("BRANCH", "REGISTERED|REGION:4146000000", "branch-1"), AS_OF
    )[0] == UNK
    assert evaluate_profile_fact_binding(
        site, address_profile("FACTORY", "REGISTERED|REGION:4146000000", "factory-1"), AS_OF
    )[0] == SAT
    assert evaluate_profile_fact_binding(
        site, address_profile("BRANCH", "REGISTERED|REGION:4111000000", "branch-1"), AS_OF
    )[0] == UNK


def test_general_region_does_not_create_a_headquarters_or_site_fact():
    condition = _conditions()[SITE_ID]
    profile = Profile(region="REGION:4146000000")
    assert evaluate_profile_fact_binding(condition, profile, AS_OF)[0] == UNK


def test_n20_registered_seoul_headquarters_or_branch_uses_typed_site_fact():
    condition = _n20_condition()
    binding = PROFILE_FACT_BINDINGS[N20_SITE_ID]
    assert binding["expected_value"] == "REGISTERED|REGION:1100000000"
    assert binding["fact_id"] == "business_site.registered_address"
    assert binding["fact_object_types"] == ["HEADQUARTERS", "BRANCH"]

    for object_type in ("HEADQUARTERS", "BRANCH"):
        profile = _fact_profile(
            "business_site.registered_address", "REGISTERED|REGION:1100000000",
            object_type=object_type, object_id=f"n20-{object_type.lower()}", notice_id=N20_NOTICE_ID,
        )
        assert evaluate_profile_fact_binding(condition, profile, AS_OF)[0] == SAT

    unregistered_fact = _fact_profile(
        "business_site.address", "REGISTERED|REGION:1100000000",
        object_type="HEADQUARTERS", notice_id=N20_NOTICE_ID,
    )
    assert evaluate_profile_fact_binding(condition, unregistered_fact, AS_OF)[0] == UNK


def test_n20_general_region_alone_stays_unknown():
    condition = _n20_condition()
    profile = Profile(region="REGION:1100000000")
    assert evaluate_profile_fact_binding(condition, profile, AS_OF)[0] == UNK
