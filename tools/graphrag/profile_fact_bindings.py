"""Server-owned, reviewed atomic profile-fact bindings.

Only conditions listed here can enter profile-fact evaluation. User/API payloads
cannot register or override bindings. Update requires review of the condition's
identity, source wording, polarity, scope, and reference-date semantics.
"""

PROFILE_FACT_BINDINGS = {
    # N09's approved Hoengseong rule is evaluated only from an explicit
    # registered headquarters/principal-worksite fact. The generic `region`
    # profile field must never satisfy it.
    "GOLD:EMYJWO5TQBC5OZTHFP3QXBFM": {
        "notice_id": "BIZINFO:PBLN_000000000117630",
        "source_evidence_quote": "기업 본사 또는 주사업장이 소재하여야 함",
        "source_chunk_id": "BIZINFO:PBLN_000000000117630#att_benefit@f0-547:1",
        "source_start_char": 318,
        "source_end_char": 340,
        "predicate_text": "기업 본사 또는 주사업장이 소재하여야 함",
        "domain": "COMMON_REQUIRED",
        "condition_type": "ELIGIBILITY",
        "condition_role": "REQUIRED",
        "polarity_contract": "GOLD_POSITIVE",
        "negate": False,
        "track_id": None,
        "object_scope": "OTHER",
        "applicability_scope": "사업자등록증명 또는 법인등기사항전부증명서 기준 본사 또는 주사업장",
        "evaluation_phase": "APPLICATION",
        "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE",
        "fact_id": "business_site.registered_address",
        "operator": "EQ",
        "expected_value": "REGISTERED|REGION:5173000000",
        "reference_date_basis": "PROFILE_DATE",
        "accepted_source_kinds": ["APPLICANT_DECLARATION", "GOVERNMENT_VERIFICATION"],
    },
    # Service review for N02 treats the applicant's *registered business site*
    # as a single provenance-aware fact. The legacy `region` field describes a
    # general business location and must not satisfy this condition by itself.
    "GOLD:HXW6HYKQAZ7PP3RDTYZVVJVO": {
        "notice_id": "BIZINFO:PBLN_000000000120964",
        "source_evidence_quote": "경주지역에 사업자등록된 사업장",
        "source_chunk_id": "BIZINFO:PBLN_000000000120964#eligibility_api:0",
        "source_start_char": 63,
        "source_end_char": 79,
        "predicate_text": "경주지역에 사업자등록된 사업장",
        "domain": "COMMON_REQUIRED",
        "condition_type": "ELIGIBILITY",
        "condition_role": "REQUIRED",
        "polarity_contract": "GOLD_POSITIVE",
        "negate": False,
        "track_id": None,
        "object_scope": "OTHER",
        "applicability_scope": "사업자등록된 대상 사업장",
        "evaluation_phase": "APPLICATION",
        "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE",
        "fact_id": "business_site.registered_address",
        "operator": "EQ",
        "expected_value": "REGISTERED|REGION:4713000000",
        "reference_date_basis": "PROFILE_DATE",
        "accepted_source_kinds": ["APPLICANT_DECLARATION", "GOVERNMENT_VERIFICATION"],
    },
    "V4A:37C485EF55D1BEE83408A37B": {
        "notice_id": "BIZINFO:PBLN_000000000126184",
        "source_evidence_quote": "- 신청일 현재 휴업 또는 폐업 중인 업체",
        "source_chunk_id": "BIZINFO:PBLN_000000000126184#att_exclusion@f0-297:0",
        "source_start_char": 10,
        "source_end_char": 33,
        "predicate_text": "신청일 현재 휴업",
        "domain": "COMMON_EXCLUSION",
        "condition_type": "EXCLUSION",
        "condition_role": "EXCLUSION",
        "polarity_contract": "GOLD_NEGATE_ONCE",
        "negate": True,
        "track_id": None,
        "object_scope": "ENTERPRISE",
        "applicability_scope": "기업",
        "evaluation_phase": "APPLICATION",
        "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE",
        "fact_id": "enterprise.operating_status",
        "operator": "EQ",
        "expected_value": "SUSPENDED",
        "reference_date_basis": "PROFILE_DATE",
        "accepted_source_kinds": ["GOVERNMENT_VERIFICATION"],
    },
    "V4A:F7815EA90C7BCAC0735FEF2C": {
        "notice_id": "BIZINFO:PBLN_000000000126184",
        "source_evidence_quote": "- 신청일 현재 휴업 또는 폐업 중인 업체",
        "source_chunk_id": "BIZINFO:PBLN_000000000126184#att_exclusion@f0-297:0",
        "source_start_char": 10,
        "source_end_char": 33,
        "predicate_text": "신청일 현재 폐업",
        "domain": "COMMON_EXCLUSION",
        "condition_type": "EXCLUSION",
        "condition_role": "EXCLUSION",
        "polarity_contract": "GOLD_NEGATE_ONCE",
        "negate": True,
        "track_id": None,
        "object_scope": "ENTERPRISE",
        "applicability_scope": "기업",
        "evaluation_phase": "APPLICATION",
        "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE",
        "fact_id": "enterprise.operating_status",
        "operator": "EQ",
        "expected_value": "CLOSED",
        "reference_date_basis": "PROFILE_DATE",
        "accepted_source_kinds": ["GOVERNMENT_VERIFICATION"],
    },
}


def reviewed_binding_for_condition(condition: dict) -> dict | None:
    """Return a binding only if all immutable reviewed condition metadata matches."""
    condition_id = condition.get("cond_id") or condition.get("condition_id")
    approved = PROFILE_FACT_BINDINGS.get(condition_id)
    if approved is None:
        return None
    for key in (
        "notice_id", "source_evidence_quote", "domain", "condition_type", "condition_role",
        "predicate_text", "polarity_contract", "negate", "track_id", "object_scope", "evaluation_phase",
        "applicability_scope", "fulfillment_phase", "requirement_kind", "source_chunk_id", "source_start_char", "source_end_char",
    ):
        actual = condition.get(key)
        if key == "source_evidence_quote":
            actual = condition.get("source_evidence_quote", condition.get("evidence"))
        if key.startswith("source_"):
            actual = condition.get(key)
        if actual != approved[key]:
            return None
    return {**approved, "condition_id": condition_id}


def condition_from_v4_candidate(candidate: dict) -> dict | None:
    """Build a strict evaluator condition from one allow-listed v4 atomic candidate."""
    condition_id = candidate.get("condition_id")
    approved = PROFILE_FACT_BINDINGS.get(condition_id)
    if approved is None:
        return None
    evidence = candidate.get("evidence") or []
    if len(evidence) != 1:
        return None
    ref = evidence[0]
    if (ref.get("evidence_quote") != approved["source_evidence_quote"]
            or ref.get("chunk_id") != "BIZINFO:PBLN_000000000126184#att_exclusion@f0-297:0"
            or ref.get("start_char") != 10 or ref.get("end_char") != 33):
        return None
    condition = {
        "cond_id": condition_id,
        "notice_id": candidate.get("notice_id"),
        "attribute": "profile_fact",
        "value": {},
        "source_evidence_quote": ref["evidence_quote"],
        "source_chunk_id": ref["chunk_id"],
        "source_start_char": ref["start_char"],
        "source_end_char": ref["end_char"],
        "predicate_text": candidate.get("predicate_text"),
        "domain": candidate.get("domain"),
        "condition_type": candidate.get("condition_role"),
        "condition_role": candidate.get("condition_role"),
        "polarity_contract": approved["polarity_contract"],
        "negate": approved["negate"],
        "track_id": candidate.get("track"),
        "object_scope": "ENTERPRISE",
        "applicability_scope": candidate.get("applicability_scope"),
        "evaluation_phase": candidate.get("evaluation_phase"),
        "fulfillment_phase": candidate.get("fulfillment_phase"),
        "requirement_kind": candidate.get("requirement_kind"),
        "review_status": candidate.get("review_status"),
    }
    return condition if reviewed_binding_for_condition(condition) is not None else None
