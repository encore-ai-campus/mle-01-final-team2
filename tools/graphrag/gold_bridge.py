"""사람이 검수한 조건 정답(2-4 정답셋)을 그래프 요건·조건과 평가기 입력으로 옮긴다.

입력은 `tools/ingest_condition_gold_reviews.py`가 만든 `reviewed_condition_gold.jsonl`·`reviewed_logic_gold.jsonl`이다.
검수 도구가 VERIFIED로 반영한 행만 들어 있으므로 이 모듈은 검수 상태를 다시 판단하지 않는다. 조건 하나하나도 `review_status=VERIFIED`인 것만 쓴다.

2026-11-27 팀 결정(`docs/architecture/RULES_판정_정규화_검토목록_v0.1.md` D-1~D-5)대로 옮긴다:
- D-1 ②: 검수 범위가 발췌 문장이면(`whole_notice_conditions_complete=false`) 공고의 `text_requirements`는 `partially_reviewed`이고
  ELIGIBLE을 만들지 않는다(REQ_UNPARSED). 검수 양식의 "자격 조건 전체 확인"이 참인 공고만 `reviewed`로 올린다.
- 명시 검수 강도와 원문 근거가 있으면 그 강도를 보존한다. 없으면 D-2 ③ 속성 기본값(업력만 hard)을 유지한다.
- 우대(PREFERENCE)는 자격 요건이 아니라 옮기지 않는다. 의미를 정하지 못한 조건(UNCLASSIFIED)도 옮기지 않는다.
- 제외(EXCLUSION) 조건은 `negate=True`다. 해당하면(SATISFIED) 요건 불충족이다.
- 기본은 개발용(development) 정답만 쓴다. 평가용(evaluation) 정답을 서비스 그래프에 넣을지는 팀이 정한다.
"""
from __future__ import annotations

import json
import os
import math
import re
from pathlib import Path

from .social_economy import social_economy_field
from .reviewed_strength import strength_error
from .text_guard import fingerprint

# 개발용 정답 v1.1 최종 30건(조건 116개, 2026-11-26 확정). 예전 v1/20261125는 검수 반영 0건이었다
GOLD_ROOT = Path(__file__).resolve().parents[2] / "data" / "goldsets" / "conditions" / "v1.1" / "20261126" / "final30"
# 서비스 검수 큐(tools/requirement_review_queue.py ingest) 결과. 골든셋과 따로 두고 평가 정답으로 쓰지 않는다
SERVICE_ROOT = Path(__file__).resolve().parents[2] / "data" / "reviews" / "requirements"
QUEUE_SOURCE_FIELD = "service.eligibility_sections"  # requirement_review_queue.SOURCE_FIELD와 같다(시험으로 확인)
NUMERIC = {"LT", "LTE", "GT", "GTE", "EQ"}
FIELD_ATTR = {"BUSINESS_AGE": "business_age", "REPRESENTATIVE_AGE": "founder_age", "BUSINESS_LOCATION": "region",
              "BUSINESS_REGISTRATION": "business_registration",
              # G-2(사용자 결정 2026-12-01, 팀 검토 전): 신청자 나이는 대표자 나이로 본다(팀원 나이는 입력이 없다)
              "APPLICANT_AGE": "founder_age", "APPLICANT_TYPE": "applicant_type", "EMPLOYEE_COUNT": "employee_count", "REVENUE": "revenue"}


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


AUTO_FILE = "auto_condition_gold.jsonl"  # tools/auto_review.py·requirement_review_queue.build가 쓴다(사람 검수 없는 자동 확인)


def auto_enabled() -> bool:
    """자동 확인 반영 스위치. 끄려면 AUTO_REVIEW=off(서버 .env)."""
    return os.environ.get("AUTO_REVIEW", "on").strip().lower() not in ("off", "0", "false", "no")


def _rows(root: Path, split: str) -> list[dict]:
    """검수 반영 행. 서비스 폴더면 자동 확인 행도 붙인다. 사람이 검수한 공고가 있으면 그 공고의 자동 확인 행은 쓰지 않는다."""
    rows = _read(root / split / "reviewed_condition_gold.jsonl")
    if split != "service" or not auto_enabled():
        return rows
    human = {r["notice_id"] for r in rows}
    return rows + [r for r in _read(root / split / AUTO_FILE) if r["notice_id"] not in human]


def to_condition(g: dict, notice_id: str, resolve_region) -> dict | None:
    """정답 조건 하나 -> 평가기 조건. 옮기지 않는 조건은 None."""
    if g.get("review_status") != "VERIFIED" or g["condition_type"] not in ("ELIGIBILITY", "EXCLUSION"):
        return None
    op, val = g.get("operator"), g.get("value")
    # 1-2 ①(사용자 결정 2026-12-01, 팀 검토 전): 정답 v1.1이 기업 유형으로 적은 사회적경제 기업은 인증으로 묻는다
    field = social_economy_field(g.get("field") or g.get("category"), val)
    attr = FIELD_ATTR.get(field, (field or "unclassified").lower())
    from .evaluator import gold_strength
    applicability_scope = g.get("applicability_scope")
    object_scope = g.get("object_scope")
    # This review marker records that the atom was approved individually; it is
    # not an additional profile scope. For typed applicant/business values that
    # exactly cover the quoted predicate, use the existing scalar evaluator.
    # Keep richer predicates (for example, a founder who is preparing a product
    # or service launch) scoped and UNKNOWN until their extra fact is available.
    if applicability_scope == "item-scoped approved condition" and attr in {"applicant_type", "business_type"}:
        compact_quote = re.sub(r"[\s,，、·ㆍ;:()]+", "", str(g.get("raw_text") or ""))
        for conjunction in ("및", "또는", "과", "와"):
            compact_quote = compact_quote.replace(conjunction, "")
        labels = val if isinstance(val, list) else [val]
        compact_labels = "".join(re.sub(r"[\s,，、·ㆍ;:()]+", "", str(label)) for label in labels)
        if labels and compact_quote == compact_labels:
            applicability_scope = None
            object_scope = None
    cond = {"cond_id": g["gold_condition_id"], "notice_id": notice_id, "attribute": attr, "strength": gold_strength(attr), "gold": True,
            # Gold v1.1 represents exclusions as positive predicates with one bridge inversion.
            # v4 raw-positive candidates encode polarity in the AST instead.
            "polarity_contract": "GOLD_NEGATE" if g["condition_type"] == "EXCLUSION" else "GOLD_POSITIVE",
            "negate": g["condition_type"] == "EXCLUSION", "operator": op, "unit": g.get("unit"), "raw_value": val,
            "source_field": g["source_field"], "evidence": g["raw_text"], "reference_date_type": g.get("reference_date_type"),
            "reference_date": g.get("reference_date"), "verification_method": g.get("verification_method"),
            "evaluation_phase": g.get("evaluation_phase"), "fulfillment_phase": g.get("fulfillment_phase"),
            "requirement_kind": g.get("requirement_kind"), "applicability_scope": applicability_scope,
            "track_id": g.get("track_id") or g.get("track"), "object_scope": object_scope,
            # Only explicit adjudication provenance may carry an atom-level failure through assumed logic.
            "independently_required": g.get("independently_required") is True or g.get("independent_requirement_confirmed") is True,
            "condition_type": g.get("condition_type"), "condition_role": g.get("condition_role"),
            "review_status": g.get("review_status"),
            "review_comment": g.get("review_comment")}
    between = _between(val) if op == "BETWEEN" else None
    if attr in ("business_age", "founder_age", "employee_count", "revenue") and op in NUMERIC and _num(val):
        cond["value"] = {"op": op, "value": float(val), "unit": g.get("unit") or ("YEAR" if attr in ("business_age", "founder_age") else None)}
    elif attr in ("founder_age", "employee_count", "revenue") and between:
        cond["value"] = {"op": "BETWEEN", **between, "unit": g.get("unit")}
    elif attr == "certification" and op in ("EQ", "IN", "EXISTS") and val:
        labels = val if isinstance(val, list) else [val]
        cond["value"] = {"labels": [str(x).strip() for x in labels]}
    elif attr == "business_type" and op in ("EQ", "IN") and val:
        labels = val if isinstance(val, list) else [val]
        cond["value"] = {"labels": [str(x).strip() for x in labels]}  # 판정 기준이 있는 유형(중소기업)만 평가기가 본다
    elif attr == "industry" and op in ("EQ", "IN", "NOT_IN") and val:
        labels = val if isinstance(val, list) else [val]
        from .evaluator import industry_labels_supported
        normalized_labels = [str(x).strip() for x in labels]
        cond["value"] = ({"labels": normalized_labels, "exclude": op == "NOT_IN"}
                          if industry_labels_supported(normalized_labels) else {"unsupported": True})
    elif attr == "applicant_type" and op in ("EQ", "IN") and val:
        labels = val if isinstance(val, list) else [val]
        cond["value"] = {"options": [str(x).strip() for x in labels]}
    elif attr == "business_registration" and op == "EQ" and val is True:
        cond["value"] = {"registered": True}
    elif attr == "market_entry_intent" and op == "EQ" and type(val) is bool:
        cond["value"] = {"expected": val}
    elif attr == "region" and op in ("EQ", "IN", "NOT_IN") and val:
        labels = val if isinstance(val, list) else [val]
        ids = [resolve_region(str(x))[0] for x in labels]
        cond["value"] = {"concept_ids": [i for i in ids if i], "labels": [str(x) for x in labels], "unresolved": [str(x) for x, i in zip(labels, ids, strict=True) if not i]}
        if op == "NOT_IN":
            cond["value"]["exclude"] = True
    else:
        cond["value"] = {"unsupported": True}  # 평가 규칙이 없거나 값 모양이 다르다 → 평가기에서 UNKNOWN
    if attr in ('business_age', 'founder_age') and str(g.get('unit') or 'YEAR').upper() not in {'YEAR', 'YEARS', '년'}:
        # 월·일을 년으로 읽지 않는다. 달력 단위 환산이 없는 입력은 미확인으로 남긴다.
        cond['value'] = {'unsupported': True}
    if attr == 'employee_count' and str(g.get('unit') or 'PERSON').upper() not in {'PERSON', 'COUNT', '명'}:
        cond['value'] = {'unsupported': True}
    if attr in {'certification', 'business_type'} and not cond['value'].get('unsupported'):
        labels = val if isinstance(val, list) else [val]
        if not all(isinstance(x, str) and x.strip() for x in labels):
            cond['value'] = {'unsupported': True}
    if attr == "revenue" and not cond["value"].get("unsupported"):  # 매출은 원으로 맞춘다. 모르는 단위면 판정하지 않는다
        k = REVENUE_SCALE.get(str(g.get("unit") or "KRW"))
        if k is None:
            cond["value"] = {"unsupported": True}
        else:
            cond["value"] = {**cond["value"], **{x: cond["value"][x] * k for x in ("value", "lo", "hi") if x in cond["value"]}, "unit": "KRW"}
    error = strength_error(g)
    if error:
        cond.update(value={"unsupported": True}, strength_basis="INVALID_REVIEW", strength_error=error)
    elif "strength" in g:
        cond.update(strength=g["strength"], strength_basis="REVIEWED_EXPLICIT", strength_evidence=g["strength_evidence"])
    # A service condition may use an already-defined, server-owned profile-fact
    # binding. Copy its reviewed evidence coordinates onto the evaluator row so
    # the binding validator can fail closed if any source, scope, or polarity
    # metadata differs. In particular, N02's registered address is not the
    # legacy generic `region` fact.
    from .profile_fact_bindings import PROFILE_FACT_BINDINGS
    if g.get("gold_condition_id") in PROFILE_FACT_BINDINGS:
        cond.update({
            "attribute": "profile_fact",
            "profile_fact_binding": True,
            "condition_id": g.get("gold_condition_id"),
            "source_evidence_quote": g.get("raw_text"),
            "source_chunk_id": g.get("source_chunk_id"),
            "source_start_char": g.get("source_start_char"),
            "source_end_char": g.get("source_end_char"),
            "predicate_text": g.get("predicate_text") or g.get("raw_text"),
            "domain": g.get("domain"),
            "condition_role": g.get("condition_role"),
            "polarity_contract": g.get("polarity_contract") or cond["polarity_contract"],
            "negate": cond["negate"],
            "track_id": g.get("track_id") or g.get("track"),
            "object_scope": g.get("object_scope"),
        })
    return cond


REVENUE_SCALE = {"KRW": 1, "원": 1, "천원": 1e3, "만원": 1e4, "백만원": 1e6, "억원": 1e8}


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _between(val) -> dict | None:
    """BETWEEN 값 두 모양: [19, 39] 또는 {"lower": {"value", "inclusive"}, "upper": {...}}."""
    if isinstance(val, list) and len(val) == 2 and all(_num(x) for x in val) and val[0] <= val[1]:
        return {"lo": float(val[0]), "hi": float(val[1]), "lo_inc": True, "hi_inc": True}
    if isinstance(val, dict) and isinstance(val.get("lower"), dict) and isinstance(val.get("upper"), dict):
        lo, hi = val["lower"], val["upper"]
        if _num(lo.get("value")) and _num(hi.get("value")) and lo['value'] <= hi['value']:
            return {"lo": float(lo["value"]), "hi": float(hi["value"]), "lo_inc": lo.get("inclusive", True) is not False,
                    "hi_inc": hi.get("inclusive", True) is not False}
    return None


def _prune(node: dict, known: set[str], excluded: set[str] | None = None) -> dict | None:
    """명시적으로 비자격인 종류만 제거하고, 미변환 참조는 UNKNOWN 평가를 위해 보존한다."""
    excluded = excluded or set()
    if node["node_type"] == "CONDITION_REF":
        if node["condition_id"] in excluded:
            return None
        return dict(node)
    children = [x for x in (_prune(c, known, excluded) for c in node.get("children", [])) if x is not None]
    if not children:
        return None
    if node.get("operator") in ("AND", "OR") and len(children) == 1:
        return children[0]
    return {**node, "children": children}


LOGIC_OPERATORS = {"AND", "OR", "NOT", "UNRESOLVED"}


def logic_tree_problems(node: dict, path: str = "root") -> list[str]:
    """정답 논리 트리 모양 점검. 문제 설명 목록(없으면 빈 목록)을 돌려준다.

    평가기(evaluator.evaluate_tree)는 NOT의 첫 자식만 보므로, 자식이 둘 이상인 NOT은 나머지 자식이 소리 없이 무시된다.
    그래서 NOT은 자식이 정확히 하나여야 한다(검수 반영 도구 ingest_condition_gold_reviews의 규칙과 같다).
    모르는 연산자와 자식 없는 묶음도 판정이 UNKNOWN으로 새거나 오류가 나므로 함께 알린다.
    """
    if node.get("node_type") == "CONDITION_REF":
        return []
    op, kids = node.get("operator"), node.get("children") or []
    where = f"{path}({node.get('group_id') or op})"
    out = []
    if op not in LOGIC_OPERATORS:
        out.append(f"{where}: 모르는 연산자 {op!r}")
    if op == "NOT" and len(kids) != 1:
        out.append(f"{where}: NOT 자식 {len(kids)}개(정확히 1개여야 함)")
    elif not kids:
        out.append(f"{where}: 자식 없는 묶음")
    for i, k in enumerate(kids):
        out += logic_tree_problems(k, f"{where}/{i}")
    return out


def _logic_tree_reviewed(node: dict, inherited_review: bool = False) -> bool:
    """Only accept a relation whose full logical group path was explicitly reviewed.

    Condition references inherit authorization from their enclosing reviewed group. A
    group marked UNREVIEWED always blocks its subtree, even if a legacy record claims
    the whole logic row was verified.
    """
    if node.get("node_type") == "CONDITION_REF":
        return bool(node.get("condition_id"))
    if node.get("node_type") != "LOGICAL_GROUP":
        return False
    status = node.get("review_status")
    if status == "UNREVIEWED":
        return False
    reviewed = status == "VERIFIED" or inherited_review
    children = node.get("children") or []
    if not reviewed or not children:
        return False
    if node.get("operator") == "NOT" and len(children) != 1:
        return False
    if node.get("operator") in {"AND", "OR"} and len(children) < 2:
        return False
    if node.get("operator") not in LOGIC_OPERATORS:
        return False
    return all(_logic_tree_reviewed(child, reviewed) for child in children)


def load(root: Path = GOLD_ROOT, splits: tuple[str, ...] = ("development",), resolve_region=None,
         strict: bool = False) -> dict[str, dict]:
    """공고별 {"requirements": [{req_id, logic_tree, logic_basis, conditions}], "review": {...}}.

    논리 트리 모양이 틀리면(logic_tree_problems) strict=True일 때 ValueError로 거부하고, 아니면 review["logic_problems"]에 적어 둔다.
    """
    if resolve_region is None:
        from .label_eval import resolve_region
    out: dict[str, dict] = {}
    for split in splits:
        logic = {r["notice_id"]: r for r in _read(root / split / "reviewed_logic_gold.jsonl")}
        for row in _rows(root, split):
            nid = row["notice_id"]
            source_conds = row["gold_conditions"] + row["missed_condition_candidates"]
            conds = [c for c in (to_condition(g, nid, resolve_region) for g in source_conds) if c]
            by_id = {c["cond_id"]: c for c in conds}
            source_by_id = {g["gold_condition_id"]: g for g in source_conds}
            # Unverified required candidates are retained as unknown facts instead of disappearing.
            for source in source_conds:
                cid = source.get("gold_condition_id")
                if (cid and cid not in by_id
                        and source.get("condition_type") in ("ELIGIBILITY", "EXCLUSION", "UNCLASSIFIED")):
                    by_id[cid] = {"cond_id": cid, "notice_id": nid, "attribute": "unclassified", "strength": "soft",
                                  "gold": True, "negate": False, "polarity_contract": "UNKNOWN", "operator": None,
                                  "value": {"unsupported": True}, "raw_value": source.get("value"),
                                  "source_field": source.get("source_field"), "evidence": source.get("raw_text", ""),
                                  "evaluation_phase": source.get("evaluation_phase"), "fulfillment_phase": source.get("fulfillment_phase"),
                                  "requirement_kind": source.get("requirement_kind"), "applicability_scope": source.get("applicability_scope"),
                                  "track_id": source.get("track_id"), "object_scope": source.get("object_scope"),
                                  "conversion_status": "UNCONVERTED_UNKNOWN"}
            reqs = []
            lg = logic.get(nid)
            if row.get("verification_method") == "AUTO":  # 자동 처리(tools/auto_close.py)는 논리를 같은 행에 담는다
                lg = {"review_status": "VERIFIED", "gold_logic_roots": row.get("gold_logic_roots") or []}
            logic_record_reviewed = bool(lg and lg.get("review_status") == "VERIFIED")
            source_roots = (lg or {}).get("gold_logic_roots", [])
            reviewed_roots = [tree for tree in source_roots
                              if _logic_tree_reviewed(tree, logic_record_reviewed)]
            unreviewed_logic_present = bool(source_roots) and len(reviewed_roots) != len(source_roots)
            usable_roots = [] if unreviewed_logic_present else reviewed_roots
            problems = [p for i, x in enumerate((lg or {}).get("gold_logic_roots", []), 1) for p in logic_tree_problems(x, f"{nid}#R{i}")]
            if problems and strict:
                raise ValueError("정답 논리 트리 모양 오류: " + "; ".join(problems))
            if usable_roots:
                excluded_ids = {g["gold_condition_id"] for g in source_conds if g.get("condition_type") == "PREFERENCE"}
                roots = [r for r in (_prune(x, set(by_id), excluded_ids) for x in usable_roots) if r is not None]
                # A reviewed explicit tree is the authoritative relationship
                # between its atoms. An atom-level independent-failure flag may
                # carry a failure only when relation is assumed or unresolved;
                # applying it inside an explicit OR would turn alternatives into
                # mandatory conditions and defeat the reviewed relation.
                explicitly_grouped_ids = {cid for tree in roots for cid in _refs(tree)}
                for cid in explicitly_grouped_ids:
                    if cid in by_id and by_id[cid].get("independently_required") is True:
                        by_id[cid] = {**by_id[cid], "independently_required": False}
                polarity_conflicts = set()
                for tree in roots:
                    odd_not, even_not = _not_refs(tree)
                    for cid in odd_not:
                        if source_by_id.get(cid, {}).get("condition_type") == "EXCLUSION":
                            polarity_conflicts.add(cid)
                    polarity_conflicts.update(odd_not & even_not)
                for cid in polarity_conflicts:
                    if cid in by_id:
                        by_id[cid] = {**by_id[cid], "negate": False, "value": {"unsupported": True},
                                      "polarity_contract": "POLARITY_CONFLICT_UNKNOWN", "conversion_status": "POLARITY_CONFLICT_UNKNOWN"}
                if polarity_conflicts:
                    problems += [f"{nid}: EXCLUSION/AST NOT 극성 계약 미확정: {cid}" for cid in sorted(polarity_conflicts)]
                # Preserve dangling references as explicit UNKNOWN placeholders.
                for tree in roots:
                    for cid in _refs(tree):
                        if cid not in by_id:
                            source = source_by_id.get(cid, {})
                            by_id[cid] = {"cond_id": cid, "notice_id": nid, "attribute": "unclassified", "strength": "soft",
                                          "gold": True, "negate": False, "polarity_contract": "UNKNOWN", "operator": None,
                                          "value": {"unsupported": True}, "raw_value": source.get("value"),
                                          "source_field": source.get("source_field"), "evidence": source.get("raw_text", ""),
                                          "evaluation_phase": source.get("evaluation_phase"), "fulfillment_phase": source.get("fulfillment_phase"),
                                          "requirement_kind": source.get("requirement_kind"), "applicability_scope": source.get("applicability_scope"),
                                          "track_id": source.get("track_id"), "object_scope": source.get("object_scope"),
                                          "conversion_status": "UNCONVERTED_UNKNOWN"}
                for i, tree in enumerate(roots, 1):
                    ids = list(dict.fromkeys(_refs(tree)))  # 트리 안 여러 가지가 같은 조건을 가리킬 수 있다(v1.1 118182). 조건 목록은 한 번씩
                    reqs.append({"req_id": f"{nid}#G{i}", "logic_tree": tree, "logic_basis": "explicit", "conditions": [by_id[x] for x in ids]})
                rest = [c for c in conds if c["cond_id"] not in {x for r in reqs for x in _refs(r["logic_tree"])}]
            else:
                rest = conds
            if rest:
                if len(rest) == 1:
                    # A single atom needs no inferred relation. Completeness still depends on review metadata.
                    tree = {"node_type": "CONDITION_REF", "condition_id": rest[0]["cond_id"]}
                    basis = "single_condition"
                else:
                    # Preserve all refs without asserting an AND relation.
                    tree = {"node_type": "LOGICAL_GROUP", "group_id": f"{nid}#G-unresolved", "operator": "UNRESOLVED",
                            "children": [{"node_type": "CONDITION_REF", "condition_id": c["cond_id"]} for c in rest]}
                    basis = "unresolved"
                reqs.append({"req_id": f"{nid}#G{len(reqs) + 1}", "logic_tree": tree, "logic_basis": basis, "conditions": rest})
            # Unconverted required atoms that have no logic reference still need a visible UNKNOWN
            # requirement. Keep each separate; never infer an AND relation for them.
            referenced_ids = {cid for req in reqs for cid in _refs(req["logic_tree"])}
            for cid, candidate in by_id.items():
                if candidate.get("conversion_status") == "UNCONVERTED_UNKNOWN" and cid not in referenced_ids:
                    reqs.append({"req_id": f"{nid}#UNRESOLVED:{cid}", "logic_tree": {"node_type": "CONDITION_REF", "condition_id": cid},
                                 "logic_basis": "unresolved", "conditions": [candidate]})
            # 조건 사이 관계를 정할 것이 없으면(검수 조건이 하나뿐이면) 논리 검수가 따로 필요 없다.
            # 검수 화면은 자격 조건이 2개 이상일 때만 AND/OR를 저장하므로(api/routers/reviews.py logic_roots),
            # 이 경우까지 명시 논리를 요구하면 조건 1개 공고는 검수해도 충족이 나올 수 없었다.
            logic_reviewed = (bool(usable_roots)
                              or (not unreviewed_logic_present and not source_roots and bool(reqs)
                                  and all(r["logic_basis"] == "single_condition" for r in reqs)))
            out[nid] = {"requirements": reqs, "review": {"split": split.upper(), "reviewer": row["reviewer"], "reviewed_at": row["reviewed_at"],
                                                         "verification_method": row.get("verification_method") or "HUMAN",
                                                         "adjudication_status": row["adjudication_status"], "source_field": row["source_field"],
                                                         "logic_reviewed": logic_reviewed, "whole_notice_complete": row["whole_notice_conditions_complete"] is True,
                                                         "unreviewed_logic_present": unreviewed_logic_present,
                                                         "eligibility_gate": row["whole_notice_conditions_complete"] is True and logic_reviewed and not problems
                                                            and not any(c.get("conversion_status") == "UNCONVERTED_UNKNOWN" for c in by_id.values()),
                                                         "unconverted_condition_ids": sorted(c["cond_id"] for c in by_id.values() if c.get("conversion_status") == "UNCONVERTED_UNKNOWN"),
                                                         "source_sha256": fingerprint(row.get("source_text"))}}
            has_attachment_citation = any(c.get("source_artifact_ref") for c in source_conds)
            if row.get("source_artifacts") or has_attachment_citation:
                from .source_provenance import validate_official_source_review
                out[nid]["review"].update({
                    "source_validation_mode": "OFFICIAL_ATTACHMENT",
                    "source_manifest": row.get("source_manifest"),
                    "source_artifacts": row.get("source_artifacts"),
                    "source_provenance": validate_official_source_review(row),
                })
            if problems:  # 문제가 없으면 키를 만들지 않는다(지금 정답 v1.1은 0건이라 결과가 그대로다)
                out[nid]["review"]["logic_problems"] = problems
    return out


def load_all(resolve_region=None, service_root: Path = SERVICE_ROOT) -> dict[str, dict]:
    """개발용 정답 + 서비스 검수 결과. 같은 공고가 둘 다 있으면 정답(합의 검수)을 쓴다. 임시 기본값(2026-11-28, 팀 검토 전, docs/architecture/DESIGN_요건검수큐_v0.1.md Q-4)."""
    service = load(service_root, ("service",), resolve_region)
    return {**service, **load(resolve_region=resolve_region)}


def load_service(service_root: Path = SERVICE_ROOT, resolve_region=None) -> dict[str, dict]:
    """Load only reviewed operational records; exclude development/evaluation Gold."""
    return load(service_root, ("service",), resolve_region)


def _refs(node: dict) -> list[str]:
    if node["node_type"] == "CONDITION_REF":
        return [node["condition_id"]]
    return [x for c in node["children"] for x in _refs(c)]


def _not_refs(node: dict, inverted: bool = False) -> tuple[set[str], set[str]]:
    """Condition IDs occurring under odd and even AST NOT parity."""
    if node["node_type"] == "CONDITION_REF":
        return ({node["condition_id"]}, set()) if inverted else (set(), {node["condition_id"]})
    odd, even = set(), set()
    for child in node.get("children", []):
        child_odd, child_even = _not_refs(child, inverted ^ (node.get("operator") == "NOT"))
        odd.update(child_odd)
        even.update(child_even)
    return odd, even


def queue_source_hashes(gold: dict[str, dict], chunks: list[dict]) -> dict[str, str]:
    """검수 큐에서 검수한 공고마다 지금 청크로 원문(자격 + 첨부 자격·제외 구역)을 다시 이어 만든 지문.

    검수 화면은 이 글 전체를 보여 주므로, 자격 문구만의 지문과 견주면 첨부가 있는 공고는 바뀌지 않아도 늘 다르다(2026-12-23)."""
    want = {nid for nid, g in gold.items() if g["review"].get("source_field") == QUEUE_SOURCE_FIELD}
    by: dict[str, list[dict]] = {}
    for c in chunks if want else ():
        if c.get("notice_id") in want:
            by.setdefault(c["notice_id"], []).append(c)
    if not by:
        return {}
    try:
        from tools.requirement_review_queue import compose_source
    except ModuleNotFoundError:  # tools/만 경로에 있을 때(graphrag.…로 불러온 경우)
        from requirement_review_queue import compose_source
    out = {nid: fingerprint(compose_source(cs)[0]) for nid, cs in by.items()}
    return {nid: h for nid, h in out.items() if h}


def attach(notices: list[dict], gold: dict[str, dict], chunks: list[dict] | None = None) -> int:
    """정답이 있는 공고에 `gold_requirements`를 붙인다. 공고 전체 검수가 아니므로 text_requirements는 partially_reviewed다.

    검수 당시 원문 지문(review.source_sha256)과 지금 공고의 자격 문구 지문(eligibility_sha256)이 둘 다 있고 다르면
    공고가 바뀐 것이라 붙이지 않고 `review_stale`만 남긴다(판정 사유 REVIEW_STALE). 어느 쪽이든 지문이 없으면 비교하지 않는다.
    검수 큐의 원문은 첨부 구역까지 이은 글이다. chunks를 주면 같은 방법으로 다시 이은 글과도 견주고, 같으면 붙인다.
    """
    n = 0
    queue_now = queue_source_hashes(gold, chunks or [])
    for notice in notices:
        g = gold.get(notice["notice_id"])
        if not g:
            continue
        reviewed, current = g["review"].get("source_sha256"), notice.get("eligibility_sha256")
        if g["review"].get("source_validation_mode") == "OFFICIAL_ATTACHMENT":
            provenance = g["review"].get("source_provenance") or {}
            if not provenance.get("valid"):
                notice["review_stale"] = {"reviewed_sha256": reviewed, "current_sha256": current,
                                           "reviewed_at": g["review"].get("reviewed_at"),
                                           "reason": provenance.get("reason", "official attachment verification failed")}
                continue
            # A reviewed official attachment is a separate source object from
            # the operation summary. Keep both hashes visible; never overwrite
            # either fingerprint, and require the attachment citations to pass.
            g["review"]["summary_sha256_at_load"] = current
            g["review"]["summary_matches_review_text"] = not (reviewed and current and reviewed != current)
        elif reviewed and current and reviewed not in (current, queue_now.get(notice["notice_id"])):
            notice["review_stale"] = {"reviewed_sha256": reviewed, "current_sha256": current, "reviewed_at": g["review"].get("reviewed_at")}
            continue
        notice.setdefault("_text_requirements_base", notice.get("text_requirements", "unparsed"))  # detach()가 되돌릴 값
        notice["gold_requirements"] = g["requirements"]
        notice["gold_review"] = g["review"]
        if notice.get("text_requirements") != "reviewed":
            notice["text_requirements"] = "reviewed" if g["review"]["whole_notice_complete"] else "partially_reviewed"
        n += 1
    return n


def detach(notices: list[dict]) -> int:
    """attach()가 붙인 검수 요건을 떼고 text_requirements를 붙이기 전 값으로 되돌린다. 다시 읽기(reload) 전에 쓴다."""
    n = 0
    for notice in notices:
        notice.pop("review_stale", None)
        if "_text_requirements_base" not in notice:
            continue
        notice.pop("gold_requirements", None)
        notice.pop("gold_review", None)
        notice["text_requirements"] = notice.pop("_text_requirements_base")
        n += 1
    return n
