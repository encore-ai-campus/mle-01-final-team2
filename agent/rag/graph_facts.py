"""공고 질의 답변에 그래프 근거 붙이기(GraphRAG 2단계, 2026-12-14, 팀 검토 전).

자격을 묻는 질문(신청 대상·나이·업력·지역·제외)이면, 근거로 고른 공고의 신청 조건을 Neo4j에서 읽어
원문 청크와 같은 모양의 '근거 구역'으로 만든다. 모델은 원문 청크와 함께 이 구역을 읽고 [id]로 인용한다.

- 구역 하나 = 공고 하나 × 조건 종류 하나. id는 `{공고 id}#graph:{조건 종류}`(원문 청크 id와 같은 꼴이라 인용 가드·화면이 그대로 받는다).
- 글은 조건의 정형 값을 한국어로 옮긴 것과 출처(공고 API 정형 필드 / 공고 본문, 검수 여부), 개념 정의가 인용한 법령 조항이다.
- 판정은 하지 않는다. "이 공고에 등록된 조건은 이렇다"까지만 말한다(판정은 규칙 평가기).
- 원문과 다를 수 있다(K-Startup API 필드와 본문이 엇갈리는 공고가 있다). 프롬프트에 '원문 우선' 규칙을 함께 넣는다(GRAPH_RULE).
- 정보 없는 조건은 근거에 넣지 않는다(informative, 2026-12-14): 검수 전 API 정형 필드 값 중 사실상 제한이 없는 것
  (K-Startup API의 일반 신청자 분류만 있는 신청 대상, 나이·업력 '제한 없음', 지역 '전국'). 공고 본문에서 뽑았거나 사람이 검수한 조건은 늘 넣는다.
  K-Startup API 분류(청소년·대학생·일반인·대학·연구기관·일반기업·1인 창조기업)는 '어떤 종류의 신청자인지'일 뿐이라 본문의 실제 대상과
  자주 엇갈렸다(예: 본문 "국내 모든 대·중·소 기업" ↔ API "일반기업, 1인 창조기업"을 보고 모델이 대기업은 안 된다고 답함, 12-14 반복 측정).
  범위를 분명히 좁히는 값(예비창업자 등)만 남긴다.
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterable

SECTION = "graph_conditions"
SECTION_KO = "등록된 신청 조건(그래프)"
MAX_NOTICES = 3

ATTR_KO = {"applicant_type": "신청 대상", "business_type": "기업 형태", "certification": "인증·지정", "industry": "업종",
           "region": "지역", "founder_age": "대표자 나이", "business_age": "업력"}
ATTRS = tuple(ATTR_KO)
# 질문 의도(notice_qa.detect_intents) → 질문한 조건 종류. 자격 질문이면 이것을 앞에 두고 나머지 조건도 모두 가져온다(wanted_attrs).
INTENT_ATTRS = {"age": ("founder_age",), "region": ("region",), "business_age": ("business_age", "applicant_type"),
                "target": ATTRS, "exclusion": ATTRS}

GRAPH_RULE = """8. <sources>에서 구역이 "등록된 신청 조건(그래프)"인 것은 공고에 등록된 정형 조건이다(원문 문장이 아니다).
   원문 구역과 함께 근거로 쓸 수 있고 인용도 [id]로 같다. 원문 구역과 내용이 다르면 원문을 따르고 "등록된 조건과 원문이 다릅니다"라고 밝힌다.
   출처가 '검수 전'이거나 '참고'라고 적힌 조건만으로 결론을 단정하지 않는다."""

# 자격 질문이면 그래프 근거가 붙지 않은 답에도 넣는다(notice_qa n_answer, 그래프 근거 모드일 때).
# 12-14 채점 감점의 대부분이 '질문한 조건만 답하고 다른 자격 조건을 빠뜨림'이었다.
OTHER_CONDITIONS_RULE = """9. 자격을 묻는 질문은 질문한 조건 하나만 묻더라도, 근거(원문 구역·등록된 조건)에 그 밖의 자격 조건(지역·나이·업력·신청 대상·분야 등)이
   있으면 결론 뒤에 "그 밖에 ~도 충족해야 합니다."처럼 한 문장으로 짧게 덧붙인다. 근거에 없는 조건은 만들지 않는다."""

OP_YEAR = {"LT": "미만", "LTE": "이하", "GT": "초과", "GTE": "이상", "EQ": ""}


def enabled(flag: bool | None = None) -> bool:
    """NOTICE_QA_GRAPH=1이면 켠다(기본 끔)."""
    if flag is not None:
        return flag
    return (os.environ.get("NOTICE_QA_GRAPH") or "").strip().lower() in ("1", "true", "on", "yes")


def wanted_attrs(intents: Iterable[str]) -> list[str]:
    """자격 질문이면 질문한 조건 종류를 앞에, 나머지 조건 종류를 뒤에 둔 전체 목록. 자격 질문이 아니면 [].

    질문한 조건만 가져오면 답이 그 조건만 말하고 다른 자격 조건(지역·나이 등)을 빠뜨렸다(12-14 채점 감점의 대부분).
    나머지 조건도 근거로 주고 규칙 9로 한 문장 덧붙이게 한다."""
    out: list[str] = []
    for it in intents:
        for a in INTENT_ATTRS.get(it, ()):
            if a not in out:
                out.append(a)
    return [*out, *(a for a in ATTRS if a not in out)] if out else []


def _value(raw) -> object:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def _num(x) -> str:
    return str(int(x)) if isinstance(x, (int, float)) and float(x).is_integer() else str(x)


def _ranges(ranges: list[dict]) -> str | None:
    """나이 구간들을 이어 붙여 말로. [0,20)+[20,40)+[40,∞) → 제한 없음, [20,40)+[40,∞) → 만 20세 이상."""
    rs = sorted(((r.get("min"), r.get("max")) for r in ranges if isinstance(r, dict)), key=lambda t: (t[0] is None, t[0] or 0))
    merged: list[list] = []
    for lo, hi in rs:
        if merged and merged[-1][1] is not None and lo == merged[-1][1]:
            merged[-1][1] = hi
        else:
            merged.append([lo, hi])
    parts = []
    for lo, hi in merged:
        if (lo in (None, 0)) and hi is None:
            return "제한 없음"
        if hi is None:
            parts.append(f"만 {_num(lo)}세 이상")
        elif lo in (None, 0):
            parts.append(f"만 {_num(hi)}세 미만")
        else:
            parts.append(f"만 {_num(lo)}세 이상 {_num(hi)}세 미만")
    return ", ".join(parts) or None


def _years(op: str | None, v: dict) -> str | None:
    if v.get("all_options") or op == "ANY":
        return "제한 없음"
    if "value" in v and v["value"] is not None:
        return f"{_num(v['value'])}년 {OP_YEAR.get(op or 'EQ', '')}".strip()
    if v.get("min") is not None or v.get("max") is not None:
        lo, hi = v.get("min"), v.get("max")
        return " ".join(x for x in (f"{_num(lo)}년 이상" if lo is not None else "", f"{_num(hi)}년 미만" if hi is not None else "") if x)
    return None


# K-Startup API의 일반 신청자 분류. 이것만으로 된 신청 대상은 근거로 쓰지 않는다(예비창업자 같은 값은 남김)
KSTARTUP_GENERIC_APPLICANTS = {"청소년", "대학생", "일반인", "대학", "연구기관", "일반기업", "1인 창조기업"}


def informative(row: dict) -> bool:
    """근거로 넣을 만한 조건인가. 검수 전 API 정형 필드에서 사실상 제한이 없는 값은 False."""
    if row.get("evidence_source") != "API" or row.get("reviewed") or row.get("negate"):
        return True
    attr, v = row.get("attribute"), _value(row.get("value"))
    if attr == "applicant_type":
        labels = set(v.get("labels") or []) if isinstance(v, dict) else set()
        return bool(labels - KSTARTUP_GENERIC_APPLICANTS)
    if attr == "region":
        return not (isinstance(v, dict) and v.get("concept_id") == "REGION:NATIONWIDE")
    if attr in ("founder_age", "business_age"):
        return describe(row) != "제한 없음"
    return True


def describe(row: dict) -> str | None:
    """조건 행 하나 → 값 말(예: '3년 미만', '대구광역시'). 옮길 수 없으면 None(근거로 쓰지 않는다)."""
    attr, op, v = row.get("attribute"), row.get("operator"), _value(row.get("value"))
    if attr == "founder_age" and isinstance(v, dict):
        text = _ranges(v.get("ranges") or [])
    elif attr == "business_age" and isinstance(v, dict):
        text = _years(op, v)
    elif attr == "region":
        names = [c for c in row.get("concepts") or [] if c]
        if isinstance(v, dict) and v.get("concept_id") == "REGION:NATIONWIDE":
            names = ["전국"]
        text = ", ".join(names) or (", ".join(v.get("labels") or []) if isinstance(v, dict) else None)
    else:
        labels = v.get("labels") if isinstance(v, dict) else v
        if isinstance(labels, str):
            labels = [labels]
        if not isinstance(labels, list):
            labels = [c for c in row.get("concepts") or [] if c]
        text = ", ".join(str(x) for x in labels if x) or None
    if not text:
        return None
    return f"제외: {text}" if row.get("negate") else text


def source_note(row: dict) -> str:
    src = row.get("evidence_source")
    where = "공고 API 정형 필드" if src == "API" else "공고 본문" if src == "NOTICE_TEXT" else (src or "출처 모름")
    checked = "사람 검수" if row.get("reviewed") else "검수 전"
    soft = ", 참고" if row.get("strength") == "soft" else ""
    return f"{where}, {checked}{soft}"


def basis_lines(rows: list[dict], cap: int = 2) -> list[str]:
    out: list[str] = []
    for r in rows:
        for b in r.get("basis") or []:
            if not b or not b.get("law_name"):
                continue
            art = b.get("article_no") or ""
            art = art if not art or art.startswith(("제", "[")) else f"제{art}조"
            line = f"{b.get('term') or b.get('defined_concept')}: 「{b['law_name']}」 {art}".strip()
            if line not in out:
                out.append(line)
    return out[:cap]


def fact_chunks(rows: list[dict], notice_order: list[str]) -> list[dict]:
    """공고 × 조건 종류마다 근거 구역 하나. 공고는 notice_order 순서, 조건 종류는 ATTRS 순서."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        if r.get("attribute") in ATTR_KO and r.get("notice_id") and informative(r):
            groups.setdefault((r["notice_id"], r["attribute"]), []).append(r)
    rank = {n: i for i, n in enumerate(notice_order)}
    out = []
    for (nid, attr), rs in sorted(groups.items(), key=lambda kv: (rank.get(kv[0][0], 99), ATTRS.index(kv[0][1]))):
        parts = [f"{d} ({source_note(r)})" for r in rs if (d := describe(r))]
        if not parts:
            continue
        text = f"{ATTR_KO[attr]}: " + "; ".join(dict.fromkeys(parts))
        defs = basis_lines(rs)
        if defs:
            text += " / 정의 근거: " + "; ".join(defs)
        out.append({"chunk_id": f"{nid}#graph:{attr}", "notice_id": nid, "section": SECTION, "text": text, "graph": True,
                    "cond_ids": [r.get("cond_id") for r in rs], "basis": [b for r in rs for b in r.get("basis") or [] if b]})
    return out
