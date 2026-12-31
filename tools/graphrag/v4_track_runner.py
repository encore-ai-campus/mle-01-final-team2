"""Limited, read-only adapter for executing reviewed v4 track roots.

This does not change v4 artifacts or claim whole-notice eligibility. Only
explicitly represented, scalar conditions whose v4 metadata has no execution
blockers are delegated to the existing three-valued Gold evaluator.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
import hashlib
import json

from .evaluator import (Profile, UNK, UNSAT, INVERT, combine, evaluate_condition,
                        evaluate_gold_condition, evaluate_tree)
from .gold_bridge import _refs
from .profile_fact_bindings import condition_from_v4_candidate

REVIEWED_RELATIONS = {"REVIEW_SPECIFIED", "BASELINE_PRESERVED"}
AST_OPERATORS = {"AND", "OR", "NOT", "UNRESOLVED"}


def _validate_ast(node, path="root", _active=None) -> list[str]:
    _active = set() if _active is None else _active
    if not isinstance(node, dict):
        return [f"{path}: node must be an object"]
    if id(node) in _active:
        return [f"{path}: cyclic AST reference"]
    if path.count("/") > 64:
        return [f"{path}: AST nesting limit exceeded"]
    node_type = node.get("node_type")
    if node_type == "CONDITION_REF":
        return [] if isinstance(node.get("condition_id"), str) and node["condition_id"] else [f"{path}: missing condition_id"]
    if node_type != "LOGICAL_GROUP":
        return [f"{path}: unsupported node_type {node_type!r}"]
    operator, children = node.get("operator"), node.get("children")
    if not isinstance(operator, str) or operator not in AST_OPERATORS:
        return [f"{path}: unsupported operator {operator!r}"]
    if not isinstance(children, list) or not children:
        return [f"{path}: children must be a non-empty array"]
    errors = []
    if operator == "NOT" and len(children) != 1:
        errors.append(f"{path}: NOT requires exactly one child")
    _active.add(id(node))
    for i, child in enumerate(children):
        errors.extend(_validate_ast(child, f"{path}/{i}", _active))
    _active.remove(id(node))
    return errors


def _refs_with_not_parity(node: dict, parity: int = 0) -> dict[str, set[int]]:
    if not isinstance(node, dict):
        return {}
    if node.get("node_type") == "CONDITION_REF":
        return {node.get("condition_id"): {parity}}
    if node.get("node_type") != "LOGICAL_GROUP":
        return {}
    child_parity = parity ^ (1 if node.get("operator") == "NOT" else 0)
    out: dict[str, set[int]] = {}
    for child in node.get("children") or []:
        for cid, values in _refs_with_not_parity(child, child_parity).items():
            out.setdefault(cid, set()).update(values)
    return out


def load_evidence_index(path: Path) -> dict[str, dict]:
    """Load an immutable chunk snapshot for coordinate and quote verification."""
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        chunk_id = row.get("chunk_id")
        if not isinstance(chunk_id, str) or not chunk_id:
            raise ValueError("source chunk is missing chunk_id")
        if chunk_id in result:
            raise ValueError(f"duplicate source chunk ID: {chunk_id}")
        result[chunk_id] = row
    return result


def _evidence_is_verified(atom: dict, notice_id: str, evidence_index: dict[str, dict] | None) -> bool:
    evidence = atom.get("evidence") or []
    if not evidence or evidence_index is None:
        return False
    for ref in evidence:
        chunk = evidence_index.get(ref.get("chunk_id"))
        if not chunk or chunk.get("notice_id") != notice_id:
            return False
        start, end = ref.get("start_char"), ref.get("end_char")
        if (type(start) is not int or type(end) is not int or start < 0 or end <= start
                or not isinstance(ref.get("evidence_quote"), str) or not ref["evidence_quote"]):
            return False
        if ref.get("coordinate_basis") != "SECTION_UNICODE_CODE_POINT_END_EXCLUSIVE":
            return False
        source_text = chunk.get("text")
        if not isinstance(source_text, str) or end > len(source_text) or source_text[start:end] != ref.get("evidence_quote"):
            return False
        actual_hash = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
        if chunk.get("content_hash") != actual_hash or ref.get("text_sha256") != actual_hash:
            return False
    return True


def _unknown_condition(atom: dict, *, selected_track: str, negate: bool = False) -> dict:
    return {
        "cond_id": atom.get("condition_id"),
        "notice_id": atom.get("notice_id"),
        "attribute": "v4_unsupported",
        "value": {"unsupported": True},
        "gold": False,
        "domain": atom.get("domain"),
        "track_id": None,  # selection has already been enforced by this runner
        "v4_track_id": selected_track,
        "negate": negate,
        "condition_type": atom.get("condition_role"),
        "condition_role": atom.get("condition_role"),
        "strength": atom.get("strength"),
        "strength_basis": atom.get("strength_basis"),
        "evaluation_phase": atom.get("evaluation_phase"),
        "fulfillment_phase": atom.get("fulfillment_phase"),
        "requirement_kind": atom.get("requirement_kind"),
        "applicability_scope": atom.get("applicability_scope"),
        "evidence": atom.get("evidence"),
        "conversion_status": "V4_UNSUPPORTED_UNKNOWN",
    }


def _adapt_reviewed_scalar(atom: dict, *, selected_track: str, negate: bool,
                           evidence_index: dict[str, dict] | None) -> tuple[dict, str | None]:
    cid = atom.get("condition_id")
    if atom.get("track") not in (None, selected_track):
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "condition track differs from selected track"
    if atom.get("evaluation_phase") != "APPLICATION" or atom.get("fulfillment_phase") != "APPLICATION":
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "not an application-phase condition"
    if atom.get("requirement_kind") in {"UNKNOWN", "FUTURE_FEASIBILITY", "FULFILLMENT_OBLIGATION"}:
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "future/unresolved phase or obligation"
    provenance = atom.get("provenance") or []
    if not any(p.get("namespace") == "FINAL_REVIEW" for p in provenance):
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "no final-review provenance"
    if not _evidence_is_verified(atom, atom.get("notice_id"), evidence_index):
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "unverifiable source evidence coordinates"

    # A server-owned reviewed binding takes precedence over the generic scalar
    # adapter. Its exact metadata and evidence are revalidated by the binding
    # module, and its facts are evaluated by evaluate_gold_condition().
    bound = condition_from_v4_candidate(atom)
    if bound is not None:
        bound["track_id"] = None  # reviewed binding is notice-wide/common
        return bound, None

    if atom.get("assessment") == "MANUAL_ASSESSMENT":
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "manual assessment required"
    field, op, value = atom.get("field"), atom.get("operator"), atom.get("value")
    mapping_enabled = atom.get("profile_mapping") == "profile-mapping-v1"
    blockers = set(atom.get("execution_blockers") or [])
    # These flags mean that a former scalar adapter was missing. The generic
    # profile mappings below now handle these precise field/operator pairs.
    supported_mapping_blockers = {
        "APPLICANT_TYPE": {"ENGINE_FIELD_OPERATOR_UNIT_UNSUPPORTED",
                            "ROLE_OR_UNIT_SCOPE_NOT_REPRESENTABLE_WITHOUT_MAPPING"},
        "BUSINESS_AGE": {"ROLE_OR_UNIT_SCOPE_NOT_REPRESENTABLE_WITHOUT_MAPPING"},
        "INDUSTRY": {"ENGINE_FIELD_OPERATOR_UNIT_UNSUPPORTED", "INDUSTRY_MATCH_UNCONFIRMED",
                      "PROFILE_INDUSTRY_CODE_AND_EXCEPTION_MAPPING_UNCONFIRMED"},
        "APPLICANT_ORIGIN": {"ENGINE_FIELD_OPERATOR_UNIT_UNSUPPORTED",
                             "ROLE_OR_UNIT_SCOPE_NOT_REPRESENTABLE_WITHOUT_MAPPING"},
        "MARKET_ENTRY_INTENT": {"PROFILE_FACT_CONTRACT_MISSING"},
        "PERSON_CAREER_YEARS": {"ENGINE_FIELD_OPERATOR_UNIT_UNSUPPORTED"},
        "PRIOR_SUPPORT_HISTORY": {"ENGINE_FIELD_OPERATOR_UNIT_UNSUPPORTED", "PROFILE_HISTORY_CONTRACT_MISSING"},
    }
    remappable = mapping_enabled and bool(blockers) and blockers <= supported_mapping_blockers.get(field, set())
    if blockers and not remappable:
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "; ".join(sorted(blockers))
    if atom.get("engine_scalar_supported") is not True and not remappable:
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "v4 does not mark scalar evaluator support"
    scope = atom.get("applicability_scope")
    supported_scope = (scope == "기업" or (mapping_enabled and field == "BUSINESS_TYPE" and isinstance(scope, str)
                                            and any(token in scope.casefold() for token in ("기업", "company", "enterprise")))
                       or (field == "APPLICANT_TYPE" and scope == "개인")
                       or (mapping_enabled and field in {"APPLICANT_TYPE", "BUSINESS_AGE", "APPLICANT_ORIGIN",
                                                        "MARKET_ENTRY_INTENT", "PERSON_CAREER_YEARS", "PRIOR_SUPPORT_HISTORY"}
                           and isinstance(scope, str) and bool(scope.strip()))
                       or (mapping_enabled and field == "INDUSTRY" and isinstance(scope, str)
                           and any(token in scope.casefold() for token in ("기업", "company", "enterprise"))))
    if not supported_scope:
        return _unknown_condition(atom, selected_track=selected_track, negate=negate), "application scope is not covered by the field adapter"
    base = {
        "cond_id": cid, "notice_id": atom.get("notice_id"), "gold": False,
        "track_id": None, "v4_track_id": selected_track, "negate": negate,
        "condition_type": atom.get("condition_role"), "condition_role": atom.get("condition_role"),
        "strength": atom.get("strength"), "strength_basis": atom.get("strength_basis"),
        "domain": atom.get("domain"), "v4_reviewed_scope": scope,
        "v4_profile_mapping": mapping_enabled,
        "evaluation_phase": atom.get("evaluation_phase"), "fulfillment_phase": atom.get("fulfillment_phase"),
        "requirement_kind": atom.get("requirement_kind"), "evidence": atom.get("evidence"),
    }
    if field == "BUSINESS_TYPE" and isinstance(op, str) and op in {"EQ", "IN"}:
        if op == "EQ" and not isinstance(value, str) or op == "IN" and not isinstance(value, list):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid EQ/IN business type value shape"
        labels = value if isinstance(value, list) else [value]
        if not labels or not all(isinstance(x, str) and x.strip() for x in labels):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid reviewed business type values"
        return {**base, "attribute": "business_type", "value": {"labels": labels}}, None
    if field == "APPLICANT_TYPE" and isinstance(op, str) and op in {"EQ", "IN"}:
        if op == "EQ" and not isinstance(value, str) or op == "IN" and not isinstance(value, list):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid EQ/IN applicant type value shape"
        labels = value if isinstance(value, list) else [value]
        if not labels or not all(isinstance(x, str) and x.strip() for x in labels):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid reviewed applicant type values"
        return {**base, "attribute": "applicant_type", "value": {"options": labels}}, None
    if field == "INDUSTRY" and isinstance(op, str) and op in {"EQ", "IN"}:
        if op == "EQ" and not isinstance(value, str) or op == "IN" and not isinstance(value, list):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid EQ/IN industry value shape"
        labels = value if isinstance(value, list) else [value]
        if not labels or not all(isinstance(x, str) and x.strip() for x in labels):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid reviewed industry values"
        return {**base, "attribute": "industry", "value": {"labels": labels}}, None
    if field == "BUSINESS_AGE" and op in {"LT", "LTE", "GT", "GTE", "EQ"}:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid business age threshold"
        return {**base, "attribute": "business_age", "value": {"op": op, "value": value}}, None
    if field == "APPLICANT_ORIGIN" and op in {"EQ", "IN"}:
        if op == "EQ" and not isinstance(value, str) or op == "IN" and not isinstance(value, list):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid applicant origin value shape"
        options = value if isinstance(value, list) else [value]
        if not options or not all(x in {"DOMESTIC", "FOREIGN"} for x in options):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "unsupported applicant origin values"
        return {**base, "attribute": "applicant_origin", "value": {"options": options}}, None
    if field == "MARKET_ENTRY_INTENT" and op == "EQ" and type(value) is bool:
        return {**base, "attribute": "market_entry_intent", "value": {"expected": value}}, None
    if field == "PERSON_CAREER_YEARS" and op in {"LT", "LTE", "GT", "GTE", "EQ"}:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "invalid personal-career threshold"
        if not any(token in str(scope).casefold() for token in ("person", "individual", "개인")):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "personal-career condition lacks individual scope"
        return {**base, "attribute": "individual_career_years", "value": {"op": op, "value": value}}, None
    if field == "PRIOR_SUPPORT_HISTORY" and op == "MATCHES_WITHIN_YEARS":
        spec = atom.get("history_mapping")
        if not isinstance(spec, dict):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "support-history dimensions are not explicit"
        program_types, event_types = spec.get("program_types"), spec.get("event_types")
        years, recipient_scope = spec.get("lookback_years"), spec.get("recipient_scope")
        if (not isinstance(program_types, list) or not program_types or not all(isinstance(x, str) and x.strip() for x in program_types)
                or not isinstance(event_types, list) or not event_types or not all(x in {"APPLIED", "AWARDED", "RECEIVED", "DECLINED", "WITHDRAWN"} for x in event_types)
                or isinstance(years, bool) or not isinstance(years, int) or years < 0
                or recipient_scope not in {"ENTERPRISE", "PERSON"}):
            return _unknown_condition(atom, selected_track=selected_track, negate=negate), "support-history dimensions are invalid"
        return {**base, "attribute": "prior_support_history", "value": {
            "program_types": program_types, "event_types": event_types,
            "lookback_years": years, "recipient_scope": recipient_scope,
        }}, None
    return _unknown_condition(atom, selected_track=selected_track, negate=negate), "field/operator is not in the limited v4 adapter"


def _walk_ids(node):
    if not isinstance(node, dict):
        return []
    if node.get("node_type") == "CONDITION_REF":
        return [node.get("condition_id")]
    return [cid for child in node.get("children", []) for cid in _walk_ids(child)]


def index_atoms(atom_rows):
    """Build a strict ID map; never silently overwrite duplicate candidate IDs."""
    result = {}
    for atom in atom_rows:
        cid = atom.get("condition_id")
        if not isinstance(cid, str) or not cid:
            raise ValueError("atomic candidate is missing condition_id")
        if cid in result:
            raise ValueError(f"duplicate atomic condition ID: {cid}")
        result[cid] = atom
    return result


def _evaluate_section_root(entry, atoms_by_id, profile, rg, selected_track, today, evidence_index,
                           *, raw_exclusion=False):
    root = entry.get("root")
    if entry.get("semantic_relation_status") not in REVIEWED_RELATIONS or _validate_ast(root):
        return {"status": UNK, "reason": "section relation or AST is unresolved/invalid", "condition_results": []}
    ids = _walk_ids(root)
    if len(ids) != len(set(ids)):
        return {"status": UNK, "reason": "duplicate condition reference within section root", "condition_results": []}
    by_id, details = {}, []
    for cid in ids:
        atom = atoms_by_id.get(cid)
        if atom is None or atom.get("notice_id") != entry.get("notice_id", atom.get("notice_id")):
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": "missing or cross-notice atom", "reason_codes": []})
            continue
        if atom.get("track") not in (None, selected_track):
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": "malformed cross-track reference", "reason_codes": []})
            continue
        if raw_exclusion and atom.get("domain") not in {"COMMON_EXCLUSION", "TRACK_EXCLUSION"}:
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": "non-exclusion atom in exclusion root", "reason_codes": []})
            continue
        condition, blocked = _adapt_reviewed_scalar(atom, selected_track=selected_track, negate=False,
                                                      evidence_index=evidence_index)
        if blocked:
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": blocked, "strength": "soft", "reason_codes": []})
            continue
        try:
            result = _evaluate_with_source_trust(condition, profile, rg, today)
        except (KeyError, TypeError, ValueError, IndexError):
            result = None
        status = result.status if result else UNK
        if raw_exclusion and condition.get("polarity_contract") == "GOLD_NEGATE_ONCE" and condition.get("negate") is True:
            status = INVERT.get(status, UNK)  # recover the raw predicate from the Gold bridge contract
        by_id[cid] = status
        details.append({"condition_id": cid, "status": status,
                        "reason": blocked or (result.reason if result else "safe evaluator boundary"),
                        "reason_codes": list(result.flags or []) if result else [],
                        "strength": result.strength if result else "soft"})
    try:
        status = evaluate_tree(root, by_id)
    except (KeyError, TypeError, ValueError, IndexError):
        status = UNK
    if raw_exclusion:
        status = INVERT.get(status, UNK)  # negate the composite exclusion exactly once
    strengths = {x.get("strength") for x in details}
    uniform_strength = next(iter(strengths)) if len(strengths) == 1 else None
    return {"status": status,
            "hard_status": status if uniform_strength == "hard" else UNK,
            "soft_status": status if uniform_strength == "soft" else UNK,
            "reason": "composite exclusion inverted once" if raw_exclusion else "reviewed common root",
            "condition_results": details}


def _evaluate_with_source_trust(condition, profile, rg, today):
    """The evaluator uses the shared server-source and validity policy."""
    if (condition.get("attribute") == "applicant_type"
            and (condition.get("v4_track_id") is not None or condition.get("v4_reviewed_scope") == "개인")):
        return evaluate_condition(condition, profile, rg, refs=[today])
    return evaluate_gold_condition(condition, profile, rg, profile_date=today)


def evaluate_v4_common(notice: dict, atoms_by_id: dict[str, dict], profile: Profile, rg,
                       selected_track: str, *, today: date,
                       evidence_index: dict[str, dict] | None = None) -> dict:
    """Evaluate common roots independently; never infer their relation to a track."""
    sections = notice.get("sections") or {}
    output = {}
    for domain in ("COMMON_REQUIRED", "COMMON_EXCLUSION"):
        entries = sections.get(domain) or []
        if not entries:
            output[domain] = {"status": None, "reason": "no common section", "condition_results": []}
        elif len(entries) != 1:
            entry_results = []
            for entry in entries:
                normalized = dict(entry, notice_id=notice.get("notice_id"))
                evaluated = _evaluate_section_root(normalized, atoms_by_id, profile, rg, selected_track, today,
                                                    evidence_index, raw_exclusion=domain == "COMMON_EXCLUSION")
                entry_results.append({"section_id": entry.get("section_id"), **evaluated})
            output[domain] = {"status": UNK, "hard_status": UNK, "soft_status": UNK,
                              "reason": "common roots executed separately; inter-root relation is not encoded",
                              "condition_results": [], "entries": entry_results}
        else:
            entry = dict(entries[0], notice_id=notice.get("notice_id"))
            output[domain] = _evaluate_section_root(entry, atoms_by_id, profile, rg, selected_track, today,
                                                     evidence_index, raw_exclusion=domain == "COMMON_EXCLUSION")
            output[domain]["entries"] = [{"section_id": entries[0].get("section_id"), **output[domain]}]
    output["hard_fail_condition_ids"] = [k for k in ("COMMON_REQUIRED", "COMMON_EXCLUSION")
                                         if output[k].get("hard_status") == UNSAT]
    output["soft_fail_condition_ids"] = [k for k in ("COMMON_REQUIRED", "COMMON_EXCLUSION")
                                         if output[k].get("soft_status") == UNSAT]
    return output


def evaluate_v4_track(notice: dict, atoms_by_id: dict[str, dict], profile: Profile, rg,
                      selected_track: str, *, today: date,
                      evidence_index: dict[str, dict] | None = None) -> dict:
    """Evaluate a selected track root only; common requirements remain separate."""
    track_roots = notice.get("track_roots") or {}
    root = track_roots.get(selected_track)
    if root is None:
        return {"notice_id": notice.get("notice_id"), "selected_track": selected_track,
                "status": UNK, "reason": "selected track is not present in this notice catalog",
                "condition_results": [], "common_status": None, "whole_notice_verdict": None}

    selections = [x for x in (profile.fact_contract or {}).get("track_selections", [])
                  if x.get("notice_id") == notice.get("notice_id")]
    if len(selections) != 1 or selections[0].get("state") != "PROVIDED" or selections[0].get("track_id") != selected_track:
        return {"notice_id": notice.get("notice_id"), "selected_track": selected_track,
                "status": UNK, "reason": "notice-specific selected track fact is missing, conflicted, or mismatched",
                "condition_results": [], "common_status": None, "whole_notice_verdict": None}

    entries = [entry for entry in (notice.get("sections") or {}).get("TRACK_REQUIRED", [])
               if entry.get("track") == selected_track]
    if not entries or any(entry.get("semantic_relation_status") not in REVIEWED_RELATIONS for entry in entries):
        return {"notice_id": notice.get("notice_id"), "selected_track": selected_track,
                "status": UNK, "reason": "selected track relation is unresolved",
                "condition_results": [], "common_status": None, "whole_notice_verdict": None}

    problems = _validate_ast(root, f"{notice.get('notice_label')}#{selected_track}")
    if problems:
        return {"notice_id": notice.get("notice_id"), "selected_track": selected_track,
                "status": UNK, "reason": "invalid AST: " + "; ".join(problems),
                "condition_results": [], "common_status": None, "whole_notice_verdict": None}

    parity_by_id = _refs_with_not_parity(root)
    by_id: dict[str, str] = {}
    details = []
    root_domains = {atoms_by_id.get(cid, {}).get("domain") for cid in _refs(root)}
    if root_domains & {"COMMON_EXCLUSION", "TRACK_EXCLUSION"}:
        return {"notice_id": notice.get("notice_id"), "selected_track": selected_track,
                "status": UNK, "reason": "exclusion conditions must be evaluated as a reviewed composite exclusion root",
                "condition_results": [], "common_status": None, "whole_notice_verdict": None}
    for cid in sorted(set(_refs(root))):
        atom = atoms_by_id.get(cid)
        if atom is None or atom.get("notice_id") != notice.get("notice_id"):
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": "missing atom or notice ID mismatch"})
            continue
        if atom.get("track") not in (None, selected_track):
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": "malformed cross-track reference",
                            "malformed_track_structure": True})
            continue
        if len(parity_by_id.get(cid, {0})) != 1:
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK,
                            "reason": "same condition ID occurs under conflicting logical context"})
            continue
        condition, blocked = _adapt_reviewed_scalar(atom, selected_track=selected_track, negate=False,
                                                    evidence_index=evidence_index)
        if blocked:
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": blocked, "strength": "soft", "reason_codes": []})
            continue
        try:
            result = _evaluate_with_source_trust(condition, profile, rg, today)
            by_id[cid] = result.status
            details.append({"condition_id": cid, "status": result.status,
                            "reason": blocked or result.reason, "strength": result.strength,
                            "flags": result.flags, "track_id": atom.get("track")})
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            by_id[cid] = UNK
            details.append({"condition_id": cid, "status": UNK, "reason": f"safe evaluator boundary: {type(exc).__name__}"})

    try:
        status = evaluate_tree(root, by_id)
    except (KeyError, TypeError, ValueError, IndexError):
        status = UNK
    common = evaluate_v4_common(notice, atoms_by_id, profile, rg, selected_track,
                                today=today, evidence_index=evidence_index)
    common_statuses = [common[k]["status"] for k in ("COMMON_REQUIRED", "COMMON_EXCLUSION")
                       if common[k]["status"] is not None]
    common_status = common_statuses[0] if len(common_statuses) == 1 else (UNK if common_statuses else None)
    explicit_relation = (notice.get("common_track_relation_status") in REVIEWED_RELATIONS
                         and notice.get("common_track_operator") in {"AND", "OR"})
    combined = combine(notice["common_track_operator"], [status, common_status]) if explicit_relation and common_status is not None else None
    track_strengths = {x.get("strength") for x in details}
    track_hard_status = status if track_strengths == {"hard"} else UNK
    track_soft_status = status if track_strengths == {"soft"} else UNK
    has_hard_failure = track_hard_status == UNSAT or bool(common["hard_fail_condition_ids"])
    if combined == UNSAT and not has_hard_failure:
        combined = UNK
    if combined is not None and track_soft_status == UNSAT and not has_hard_failure:
        combined = UNK
    exclusions = []
    for entry in (notice.get("sections") or {}).get("TRACK_EXCLUSION", []):
        if entry.get("track") == selected_track:
            exclusions.append(_evaluate_section_root(dict(entry, notice_id=notice.get("notice_id")), atoms_by_id,
                               profile, rg, selected_track, today, evidence_index, raw_exclusion=True))
    return {"notice_id": notice.get("notice_id"), "selected_track": selected_track,
            "track_exclusion_results": exclusions,
            "status": status, "combined_status": combined,
            "reason": "common roots kept separate unless an explicit reviewed track relation exists",
            "condition_results": details, "common_status": common_status,
            "common_results": common, "common_track_relation_applied": explicit_relation,
            "whole_notice_verdict": None, "ast_problems": []}


def _contains_unresolved(node) -> bool:
    if not isinstance(node, dict):
        return True
    if node.get("node_type") == "LOGICAL_GROUP":
        return node.get("operator") == "UNRESOLVED" or any(_contains_unresolved(c) for c in node.get("children") or [])
    return node.get("node_type") != "CONDITION_REF"
