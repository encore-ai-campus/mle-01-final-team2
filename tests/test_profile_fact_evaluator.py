from datetime import date

import pytest

from tools.graphrag.evaluator import SAT, UNK, UNSAT, Profile, evaluate_gold_condition
from tools.graphrag.regions import RegionGraph

AS_OF = date(2026, 12, 8)
NOTICE = "N-FACT"
TRACK = "support_agency"
CID = "V4A:SYNTHETIC"


def binding(fact_id="enterprise.operating_status", expected="CLOSED", *, track_id=None, object_type="ENTERPRISE"):
    return {"runtime_supported": True, "condition_id": CID, "fact_id": fact_id, "operator": "EQ",
            "expected_value": expected, "object_type": object_type, "object_id": "company-A",
            "reference_date_basis": "PROFILE_DATE", "accepted_source_kinds": ["APPLICANT_DECLARATION", "GOVERNMENT_VERIFICATION"],
            "track_id": track_id, "allowed_track_ids": [TRACK] if track_id else []}


def fact(fact_id="enterprise.operating_status", value="CLOSED", **updates):
    return {"fact_id": fact_id, "state": "PROVIDED", "value": value, "object_id": "company-A",
            "object_type": "ENTERPRISE", "as_of": AS_OF.isoformat(), "source_kind": "APPLICANT_DECLARATION", **updates}


def evaluate(value_fact=None, *, state="PROVIDED", b=None, negate=False, track_id=None, selections=None,
             profile_date=AS_OF, extra_facts=None, trusted=True, strength_basis="REVIEWED_EXPLICIT"):
    from tools.graphrag.profile_fact_bindings import PROFILE_FACT_BINDINGS

    b = b or binding(track_id=track_id)
    domain = "COMMON_EXCLUSION" if negate else "COMMON_REQUIRED"
    row = {"cond_id": CID, "notice_id": NOTICE, "attribute": "profile_fact", "value": {}, "strength": "hard",
           "strength_basis": strength_basis, "condition_type": "EXCLUSION" if negate else "ELIGIBILITY",
           "condition_role": "EXCLUSION" if negate else "REQUIRED", "review_status": "VERIFIED",
           "negate": negate, "track_id": track_id, "profile_fact_binding": b,
           "domain": domain, "predicate_text": "synthetic reviewed predicate",
           "source_evidence_quote": "synthetic reviewed source",
           "source_chunk_id": "synthetic#chunk", "source_start_char": 0, "source_end_char": 1,
           "polarity_contract": "GOLD_NEGATE_ONCE" if negate else "GOLD_POSITIVE",
           "object_scope": b.get("object_type"), "applicability_scope": "기업",
           "evaluation_phase": "APPLICATION", "fulfillment_phase": "APPLICATION",
           "requirement_kind": "CURRENT_STATE"}
    approved = {**b, "notice_id": NOTICE, "source_evidence_quote": row["source_evidence_quote"],
                "source_chunk_id": row["source_chunk_id"], "source_start_char": 0, "source_end_char": 1,
                "domain": domain, "condition_type": row["condition_type"], "condition_role": row["condition_role"],
                "predicate_text": row["predicate_text"], "polarity_contract": row["polarity_contract"],
                "negate": negate, "object_scope": b.get("object_type"), "applicability_scope": "기업",
                "evaluation_phase": "APPLICATION", "fulfillment_phase": "APPLICATION",
                "requirement_kind": "CURRENT_STATE"}
    facts = list(extra_facts or [])
    if value_fact is not None:
        facts.append({**value_fact, "state": state})
    profile_contract = {"facts": facts, "track_selections": selections or []}
    previous = PROFILE_FACT_BINDINGS.get(CID)
    try:
        if trusted:
            PROFILE_FACT_BINDINGS[CID] = approved
        else:
            PROFILE_FACT_BINDINGS.pop(CID, None)
        return evaluate_gold_condition(row, Profile(fact_contract=profile_contract), RegionGraph(), profile_date=profile_date)
    finally:
        if previous is None:
            PROFILE_FACT_BINDINGS.pop(CID, None)
        else:
            PROFILE_FACT_BINDINGS[CID] = previous


def test_operating_status_evaluates_explicit_match_and_mismatch():
    assert evaluate(fact()).status == SAT
    assert evaluate(fact(value="ACTIVE")).status == UNSAT


def test_national_and_local_tax_facts_are_independent_and_false_is_explicit():
    expected_true = binding("enterprise.tax_arrears.national", True)
    assert evaluate(fact("enterprise.tax_arrears.national", True), b=expected_true).status == SAT
    assert evaluate(fact("enterprise.tax_arrears.national", False), b=expected_true).status == UNSAT
    assert evaluate(fact("enterprise.tax_arrears.local", True), b=expected_true).status == UNK


@pytest.mark.parametrize("status", ["MISSING", "CONFLICT", "INVALID", "AS_OF_UNKNOWN", "NOT_APPLICABLE"])
def test_unresolved_fact_states_remain_unknown(status):
    row = fact(value=None)
    row["state"] = status
    assert evaluate(row, state=status).status == UNK


def test_wrong_date_object_or_notice_never_falls_back_to_another_fact():
    assert evaluate(fact(as_of="2026-12-07")).status == UNK
    assert evaluate(fact(object_id="factory-B", object_type="FACTORY")).status == UNK
    assert evaluate(fact(notice_id="OTHER-NOTICE")).status == UNK
    assert evaluate(fact(source_kind="OTHER")).status == UNK
    assert evaluate(fact(), profile_date=None).status == UNK


def test_exclusion_raw_positive_predicate_is_inverted_once():
    tax = binding("enterprise.tax_arrears.national", True)
    has_arrears = fact("enterprise.tax_arrears.national", True)
    no_arrears = fact("enterprise.tax_arrears.national", False)
    assert evaluate(has_arrears, b=tax, negate=True).status == UNSAT
    assert evaluate(no_arrears, b=tax, negate=True).status == SAT


def test_strict_enum_set_comparison_supports_closed_or_suspended_only():
    b = binding()
    b["operator"] = "IN"
    b["expected_value"] = ["SUSPENDED", "CLOSED"]
    assert evaluate(fact(value="CLOSED"), b=b, negate=True).status == UNSAT
    assert evaluate(fact(value="SUSPENDED"), b=b, negate=True).status == UNSAT
    assert evaluate(fact(value="ACTIVE"), b=b, negate=True).status == SAT
    assert evaluate(fact(value=1), b=b).status == UNK
    b["expected_value"] = []
    assert evaluate(fact(), b=b).status == UNK


def test_legal_form_and_succession_progress_are_separate_facts():
    legal = binding("enterprise.legal_form", "CORPORATION")
    assert evaluate(fact("enterprise.legal_form", "CORPORATION", code_system="KR_LEGAL_FORM_V1"), b=legal).status == SAT
    progress = binding("enterprise.succession_status", "IN_PROGRESS")
    intention = fact("enterprise.succession_intent", "INTENDED")
    assert evaluate(fact("enterprise.succession_status", "IN_PROGRESS"), b=progress).status == SAT
    assert evaluate(intention, b=progress).status == UNK


def test_track_choice_is_only_scope_and_fact_is_still_required():
    tracked = binding("enterprise.legal_form", "CORPORATION", track_id=TRACK)
    selected = [{"notice_id": NOTICE, "track_id": TRACK, "state": "PROVIDED"}]
    assert evaluate(None, b=tracked, track_id=TRACK, selections=selected).status == UNK
    assert evaluate(fact("enterprise.legal_form", "CORPORATION", track_id=TRACK), b=tracked,
                    track_id=TRACK, selections=selected).status == SAT
    assert evaluate(fact("enterprise.legal_form", "CORPORATION", track_id=TRACK), b=tracked,
                    track_id=TRACK, selections=[{"notice_id": NOTICE, "track_id": "other", "state": "PROVIDED"}]).status == UNK
    assert evaluate(fact("enterprise.legal_form", "CORPORATION", track_id=TRACK), b=tracked,
                    track_id=TRACK).status == UNK


def test_unverified_or_wrongly_bound_mapping_fails_closed():
    bad = binding()
    bad["runtime_supported"] = False
    assert evaluate(fact(), b=bad, trusted=False).status == UNK
    bad = binding()
    bad["condition_id"] = "OTHER"
    assert evaluate(fact(), b=bad, trusted=False).status == UNK
    bad = binding()
    bad["operator"] = "GT"
    assert evaluate(fact(), b=bad, trusted=False).status == UNK
