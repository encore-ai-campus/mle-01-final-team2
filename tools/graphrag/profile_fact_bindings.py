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
    # N08 was approved item-by-item on 2026-12-17. Its overall completeness
    # gate remains closed in reviewed_logic_gold.jsonl; these bindings only
    # evaluate the approved atoms and do not waive that gate.
    "GOLD:O6U26VAK3ZOX77LV642OA2YK": {
        "notice_id": "BIZINFO:PBLN_000000000117995",
        "source_evidence_quote": "\uc8fc\ub41c \uc0ac\ubb34\uc18c(\ubcf8\uc0ac)",
        "source_chunk_id": "BIZINFO:PBLN_000000000117995#att_notice",
        "source_start_char": 452, "source_end_char": 462,
        "predicate_text": "\uc8fc\ub41c \uc0ac\ubb34\uc18c(\ubcf8\uc0ac)",
        "domain": "COMMON_REQUIRED", "condition_type": "ELIGIBILITY", "condition_role": "REQUIRED",
        "polarity_contract": "GOLD_POSITIVE", "negate": False, "track_id": None,
        "object_scope": "ENTERPRISE", "applicability_scope": "\ubcf8\uc0ac",
        "evaluation_phase": "APPLICATION", "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE", "fact_id": "business_site.registered_address",
        "fact_object_types": ["HEADQUARTERS"], "operator": "EQ",
        "expected_value": "REGISTERED|REGION:4146000000", "reference_date_basis": "PROFILE_DATE",
        "accepted_source_kinds": ["APPLICANT_DECLARATION", "GOVERNMENT_VERIFICATION"],
    },
    "GOLD:WGR3ADSM74UKPQUKFD4Y7P7M": {
        "notice_id": "BIZINFO:PBLN_000000000117995",
        "source_evidence_quote": "\ub610\ub294 \uc0ac\uc5c5\uc7a5\uc744 \ub454 \uae30\uc5c5",
        "source_chunk_id": "BIZINFO:PBLN_000000000117995#att_notice",
        "source_start_char": 463, "source_end_char": 475,
        "predicate_text": "\ub610\ub294 \uc0ac\uc5c5\uc7a5\uc744 \ub454 \uae30\uc5c5",
        "domain": "COMMON_REQUIRED", "condition_type": "ELIGIBILITY", "condition_role": "REQUIRED",
        "polarity_contract": "GOLD_POSITIVE", "negate": False, "track_id": None,
        "object_scope": "ENTERPRISE", "applicability_scope": "\uc0ac\uc5c5\uc7a5",
        "evaluation_phase": "APPLICATION", "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE", "fact_id": "business_site.registered_address",
        "fact_object_types": ["BRANCH", "FACTORY", "OTHER"], "operator": "EQ",
        "expected_value": "REGISTERED|REGION:4146000000", "reference_date_basis": "PROFILE_DATE",
        "accepted_source_kinds": ["APPLICANT_DECLARATION", "GOVERNMENT_VERIFICATION"],
        "positive_any_site_only": True,
    },
    "GOLD:KBIDA2HHOYVOUOMGQCXGEEVO": {
        "notice_id": "BIZINFO:PBLN_000000000117995",
        "source_evidence_sha256": "8459c834bd1f244e29004a98875970f225d21de1bf8e753dc00394f4baec558f",
        "source_chunk_id": "BIZINFO:PBLN_000000000117995#att_notice",
        "source_start_char": 2640, "source_end_char": 4202,
        "predicate_text_sha256": "8459c834bd1f244e29004a98875970f225d21de1bf8e753dc00394f4baec558f",
        "domain": "COMMON_EXCLUSION", "condition_type": "EXCLUSION", "condition_role": "EXCLUSION",
        "polarity_contract": "GOLD_NEGATE_ONCE", "negate": True, "track_id": None,
        "object_scope": "ENTERPRISE", "applicability_scope": "\ubd99\uc7842 \ucf54\ub4dc\uc640 \uc138\ubd80 \uc5c5\uc885; \uba85\uc2dc \uc608\uc678 \uc6d0\ubb38 \uadf8\ub300\ub85c",
        "evaluation_phase": "APPLICATION", "fulfillment_phase": "APPLICATION",
        "requirement_kind": "CURRENT_STATE", "fact_id": "enterprise.industry_code",
        "operator": "INDUSTRY_IN", "expected_value": [], "reference_date_basis": "PROFILE_DATE",
        "accepted_source_kinds": ["APPLICANT_DECLARATION", "GOVERNMENT_VERIFICATION"],
        "industry_exception_codes": ["41224", "41225", "41226", "66201", "66202"],
        "industry_conditional_codes": ["68112", "682"],
    },
    # N20 12/18 approval: explicit Seoul registered HQ or branch only; generic region is never used.
    'GOLD:IHZZPRRTR6FDUBPVSBXT2A5D': {'notice_id': 'KSTARTUP:178445', 'source_evidence_quote': '본사 또는 지사', 'source_chunk_id': 'KSTARTUP:178445#official_detail.eligibility', 'source_start_char': 51, 'source_end_char': 59, 'predicate_text': '기업 본사 또는 지사의 서울 소재; 일반 지역으로 추정하지 않음.', 'domain': 'COMMON_REQUIRED', 'condition_type': 'ELIGIBILITY', 'condition_role': 'REQUIRED', 'polarity_contract': 'GOLD_POSITIVE', 'negate': False, 'track_id': None, 'object_scope': 'ENTERPRISE', 'applicability_scope': '서울 소재 본사 또는 지사', 'evaluation_phase': 'APPLICATION', 'fulfillment_phase': 'APPLICATION', 'requirement_kind': 'CURRENT_STATE', 'fact_id': 'business_site.registered_address', 'fact_object_types': ['HEADQUARTERS', 'BRANCH'], 'operator': 'EQ', 'expected_value': 'REGISTERED|REGION:1100000000', 'reference_date_basis': 'PROFILE_DATE', 'accepted_source_kinds': ['APPLICANT_DECLARATION', 'GOVERNMENT_VERIFICATION'], 'positive_any_site_only': True},

    # N07: an explicit registered headquarters or factory address is required.
    'GOLD:ZQ466RODIJIY33VZ2GWJR7SB': {
        "source_chunk_id": 'BIZINFO:PBLN_000000000120246#N07_291383051f5abf72',
        "source_start_char": 261,
        "source_end_char": 277,
        "domain": 'COMMON_REQUIRED',
        "condition_type": 'ELIGIBILITY',
        "condition_role": 'REQUIRED',
        "polarity_contract": 'GOLD_POSITIVE',
        "object_scope": 'ENTERPRISE',
        "applicability_scope": '충남 소재 본사 또는 공장',
        "evaluation_phase": 'APPLICATION',
        "fulfillment_phase": 'APPLICATION',
        "requirement_kind": 'CURRENT_STATE',
        "notice_id": 'BIZINFO:PBLN_000000000120246',
        "source_evidence_quote": '충남에 본사 또는 공장이 소재',
        "predicate_text": '충남에 본사 또는 공장이 소재',
        "negate": False,
        "track_id": None,
        "fact_id": 'business_site.registered_address',
        "fact_object_types": ['HEADQUARTERS', 'FACTORY'],
        "operator": 'EQ',
        "expected_value": 'REGISTERED|REGION:4400000000',
        "reference_date_basis": 'PROFILE_DATE',
        "accepted_source_kinds": ['APPLICANT_DECLARATION', 'GOVERNMENT_VERIFICATION'],
        "positive_any_site_only": True,
    },

}


def reviewed_binding_for_condition(condition: dict) -> dict | None:
    """Return a binding only if all immutable reviewed condition metadata matches."""
    condition_id = condition.get("cond_id") or condition.get("condition_id")
    approved = PROFILE_FACT_BINDINGS.get(condition_id)
    if approved is None:
        return None
    evidence = condition.get("source_evidence_quote", condition.get("evidence"))
    if approved.get("source_evidence_sha256"):
        import hashlib
        if not isinstance(evidence, str) or hashlib.sha256(evidence.encode("utf-8")).hexdigest() != approved["source_evidence_sha256"]:
            return None
    if approved.get("predicate_text_sha256"):
        import hashlib
        if not isinstance(condition.get("predicate_text"), str) or hashlib.sha256(condition["predicate_text"].encode("utf-8")).hexdigest() != approved["predicate_text_sha256"]:
            return None
    for key in (
        "notice_id", "source_evidence_quote", "domain", "condition_type", "condition_role",
        "predicate_text", "polarity_contract", "negate", "track_id", "object_scope", "evaluation_phase",
        "applicability_scope", "fulfillment_phase", "requirement_kind", "source_chunk_id", "source_start_char", "source_end_char",
    ):
        if key == "source_evidence_quote" and approved.get("source_evidence_sha256"):
            continue
        if key == "predicate_text" and approved.get("predicate_text_sha256"):
            continue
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
