"""E-02 조건별 검증표(명세 §3.6 ConditionCheck, 화면 SCR-02-1).

판정 결과의 조건마다 '내 값'과 값 출처를 붙인다. 값 출처(`my_value.source`):
- INPUT: 사용자가 그 값을 직접 넣었다
- DERIVED: 다른 입력에서 계산했다(사업 개시일 → 업력, 생년월일 → 만 나이, 중소기업 확인서 → 기업 유형)
- MISSING: 입력이 없다. 지금 입력 폼에 없는 속성(인증·서류 등)도 MISSING이다
값 출처는 화면 표시용이다. 판정은 규칙 평가기가 이미 냈고, 여기서 바꾸지 않는다.
"""
from __future__ import annotations

from collections import Counter

# 속성 → (직접 입력 필드, 계산에 쓰는 입력 필드)
FIELDS: dict[str, tuple[str | None, str | None]] = {
    "region": ("region", None),
    "business_age": ("business_age_years", "business_start_date"),
    "founder_age": ("founder_age", "birth_date"),
    "pre_founder": ("pre_founder", None),
    "applicant_type": ("applicant_type", None),
    "business_type": ("business_types", "sme_status"),
    "certification": ("certifications", None),
    "employee_count": ("employees", None),
    "revenue": ("revenue_krw", None),
    "industry": ("industry_sectors", None),
}


EMPTY_MEANS_NONE = {"business_types", "certifications"}  # 빈 목록 = '해당 없음'을 입력함(G-2)


def my_value(attribute: str, profile: dict) -> dict:
    direct, derived_from = FIELDS.get(attribute, (None, None))
    v = profile.get(direct) if direct else None
    if direct and (v not in (None, "", []) or (v == [] and direct in EMPTY_MEANS_NONE)):
        return {"value": profile[direct], "source": "INPUT", "field": direct}
    if derived_from and profile.get(derived_from) not in (None, "", []):
        return {"value": profile[derived_from], "source": "DERIVED", "field": derived_from}
    return {"value": None, "source": "MISSING", "field": direct or derived_from}


def checks(result: dict, profile: dict) -> dict:
    """NoticeVerdict(dict) + 프로필(dict) → 검증표."""
    rows = []
    for c in result.get("conditions", []):
        rows.append({
            "cond_id": c["cond_id"], "attribute": c["attribute"], "strength": c.get("strength"),
            # 요구 값은 공고 근거(구조화 필드 값·조건 문구), 판정 이유는 규칙 평가기 설명이다(명세 §3.6 required·evidence)
            "required": {"label": c.get("evidence") or ""}, "my_value": my_value(c["attribute"], profile),
            "result": c["status"], "reason": c.get("reason") or "", "evidence": {"text": c.get("evidence") or ""},
            "path": c.get("path"), "flags": c.get("flags") or [],
        })
    return {"notice_id": result["notice_id"], "result": result, "checks": rows,
            "by_result": dict(Counter(r["result"] for r in rows)),
            "by_source": dict(Counter(r["my_value"]["source"] for r in rows))}


# 되묻기 질문(E-04 next_questions). 판정을 바꿀 수 있는 값만, 한 번에 3개 이하
QUESTION: dict[str, tuple[str, str, str]] = {  # 속성 → (필드, 화면 문구, 입력 형식)
    "region": ("region", "사업장 소재지", "CONCEPT_REGION"),
    "business_age": ("business_start_date", "사업 개시일(또는 업력)", "DATE"),
    "founder_age": ("birth_date", "대표자 생년월일(또는 만 나이)", "DATE"),
    "pre_founder": ("pre_founder", "예비창업자 여부", "BOOLEAN"),
    "applicant_type": ("applicant_type", "신청 대상 유형", "MULTI_SELECT"),
    "business_type": ("sme_status", "중소기업 여부", "SELECT"),
    "certification": ("certifications", "보유 인증", "MULTI_SELECT"),
    "employee_count": ("employees", "상시 근로자 수", "NUMBER"),
    "revenue": ("revenue_krw", "최근 매출액", "NUMBER"),
}
MAX_QUESTIONS = 3


def next_questions(result: dict, profile: dict) -> list[dict]:
    """모르는(UNKNOWN) 필수 조건 중 내 값이 비어 있고 입력 폼에 있는 속성만 묻는다."""
    out, seen = [], set()
    for c in result.get("conditions", []):
        if c["status"] != "UNKNOWN" or c.get("strength") != "hard" or c["attribute"] not in QUESTION:
            continue
        if my_value(c["attribute"], profile)["source"] != "MISSING" or c["attribute"] in seen:
            continue
        seen.add(c["attribute"])
        f, label, kind = QUESTION[c["attribute"]]
        out.append({"field": f, "label": label, "input": kind, "cond_id": c["cond_id"]})
    return out[:MAX_QUESTIONS]


def reasoning_path(result: dict, profile: dict) -> dict:
    """E-03 추론 과정(명세 §3.7). 규칙 평가기 결과를 5단계로 펼친다. 그래프 노드·간선은 GET /api/graph/path가 준다."""
    conds = result.get("conditions", [])
    inputs = [{"field": k, "value": v} for k, v in profile.items() if v not in (None, "", [], {})]
    concept = [{"cond_id": c["cond_id"], "attribute": c["attribute"], "nodes": c["path"], "hops": max(len(c["path"]) - 1, 0)}
               for c in conds if c.get("path")]
    broken = [c["cond_id"] for c in conds if "CHAIN_BROKEN" in (c.get("flags") or [])]
    region = profile.get("region")
    graph_url = f"/api/graph/path?notice_id={result['notice_id']}" + (f"&region={region}" if region else "")
    return {
        "notice_id": result["notice_id"],
        "steps": [
            {"step": "INPUT", "items": inputs},
            {"step": "CONCEPT", "paths": concept},
            {"step": "DEFINITION_LAW", "chain_status": "BROKEN" if broken else ("GRAPH" if conds else "NOT_NEEDED"),
             "broken": broken, "graph_url": graph_url},
            {"step": "EVALUATE", "conditions": [{"cond_id": c["cond_id"], "attribute": c["attribute"], "strength": c.get("strength"),
                                                 "result": c["status"], "reason": c.get("reason") or ""} for c in conds]},
            {"step": "COMBINE", "verdict": result["verdict"], "reason_codes": result.get("reasons", []),
             "requirements": result.get("requirements", []),
             "rule": "조건을 요건별 AND·OR·예외 규칙에 따라 합친 뒤 필수·참고 강도와 검수 상태를 반영합니다. 최종 판정과 사유를 함께 확인하세요."},
        ],
        "verdict": result["verdict"],
    }
