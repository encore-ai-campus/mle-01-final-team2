"""Experimental Korean context rules; opt-in and separate from frozen v1 output."""
from __future__ import annotations

import re
from bisect import bisect_left
from typing import Any

from tools.extract_condition_candidates import condition, extract_one

ORG_TYPES = ("중소기업", "중견기업", "소상공인", "창업기업", "예비창업기업", "사회적기업", "협동조합")
PERSON_TYPES = ("예비창업자", "창업자", "청년", "여성", "장애인", "대학원생", "대학생")
INDUSTRIES = ("인공지능", "AI", "바이오", "제조업", "정보통신업", "콘텐츠", "반도체", "헬스케어", "기후테크")
CERTIFICATIONS = ("벤처기업확인서", "여성기업확인서", "사회적기업 인증", "가족친화인증", "이노비즈 인증", "메인비즈 인증")
REGION_NAMES = (
    "서울특별시", "서울시", "서울", "부산광역시", "부산시", "부산", "대구광역시", "대구", "인천광역시", "인천",
    "광주광역시", "광주", "대전광역시", "대전", "울산광역시", "울산", "세종특별자치시", "세종", "경기도", "경기",
    "강원특별자치도", "강원도", "강원", "충청북도", "충북", "충청남도", "충남", "전북특별자치도", "전라북도", "전북",
    "전라남도", "전남", "경상북도", "경북", "경상남도", "경남", "제주특별자치도", "제주도", "제주",
)
_AGE_RANGE = re.compile(r"(?P<lo>만\s*)?(?P<low>\d{1,2})\s*세?\s*(?:이상\s*~?\s*|~|∼|부터\s*)(?:만\s*)?(?P<high>\d{1,2})\s*세\s*(?P<upper>이하|미만|까지)")
_AGE_RANGE_ALT = re.compile(r"만\s*(?P<low>\d{1,2})\s*세\s*이상\s*(?:만\s*)?(?P<high>\d{1,2})\s*세\s*(?P<upper>이하|미만)")
_AGE_SINGLE = re.compile(r"만\s*(?P<n>\d{1,2})\s*세\s*(?P<op>이상|이하|미만|초과)")
_BUSINESS_AGE = re.compile(r"창업(?:\s*후)?\s*(?P<n>\d{1,2})\s*년\s*(?P<op>이내|이하|미만|이상|초과)")
_REGION_RE = re.compile("|".join(map(re.escape, sorted(REGION_NAMES, key=len, reverse=True))))
_ELIGIBLE_RE = re.compile(r"신청|지원|대상|자격|참여|가능|제외")
_EXCLUDED_RE = re.compile(r"제외|불가|참여제한")
_INDUSTRY_RE = re.compile(r"분야|업종|산업|기술|영위|주력")
_CERT_RE = re.compile(r"보유|취득|인증|확인서")
_LOCATION_RE = re.compile(r"소재|사업장|본사|지점|거주|주소|주민등록")
_PERSON_LOCATION_RE = re.compile(r"거주|주민등록|신청자.{0,8}(?:주소|거주)|대표자.{0,8}(?:주소|거주)")
_AGE_CONTEXT_RE = re.compile(r"청년|신청자|대표자|연령|나이")
_BOUNDARY_RE = re.compile(r"[\n.;]")
_OP = {"이내": "LTE", "이하": "LTE", "미만": "LT", "이상": "GTE", "초과": "GT"}


def _condition(row: dict[str, Any], field: str, value: Any, start: int, end: int,
               *, operator="EQ", unit=None, value_type="STRING") -> dict[str, Any]:
    text = row["raw_text"]
    return condition(row["notice_id"], row, "ELIGIBILITY", field, field, operator,
                     value, value_type, unit, text[start:end],
                     {"start": start, "end": end, "chunk_ids": []}, confidence=0.62)


def _add(out, seen, row, field, value, start, end, *, operator="EQ", unit=None, value_type="STRING"):
    key = (field, operator, str(value), start, end)
    if key not in seen:
        seen.add(key)
        out.append(_condition(row, field, value, start, end, operator=operator, unit=unit, value_type=value_type))


def _terms(out, seen, row, terms, field):
    text = row["raw_text"]
    for term in sorted(terms, key=len, reverse=True):
        at = 0
        while True:
            at = text.find(term, at)
            if at < 0:
                break
            context = text[max(0, at-32):min(len(text), at+len(term)+32)]
            if _EXCLUDED_RE.search(context):
                at += len(term)
                continue
            if _ELIGIBLE_RE.search(context) and (field != "INDUSTRY" or _INDUSTRY_RE.search(context)):
                _add(out, seen, row, field, term, at, at + len(term))
            at += len(term)


def extract_context_candidates(row: dict[str, Any], *, include_existing=True) -> list[dict[str, Any]]:
    """Preserve legacy predictions and add only evidence-anchored context candidates."""
    base = extract_one(row) if include_existing else []
    out = list(base)
    text = row["raw_text"]
    seen = {(c.get("field"), c.get("operator"), str(c.get("value")),
             c.get("source", {}).get("location", {}).get("start_char"),
             c.get("source", {}).get("location", {}).get("end_char")) for c in base}

    _terms(out, seen, row, ORG_TYPES, "BUSINESS_TYPE")
    _terms(out, seen, row, PERSON_TYPES, "APPLICANT_TYPE")
    _terms(out, seen, row, INDUSTRIES, "INDUSTRY")

    for term in CERTIFICATIONS:
        for m in re.finditer(re.escape(term), text):
            ctx = text[max(0, m.start()-30):min(len(text), m.end()+30)]
            if _CERT_RE.search(ctx):
                _add(out, seen, row, "CERTIFICATION", term, m.start(), m.end())

    # Region matches contain no boundary characters. Reuse clause classification
    # instead of rescanning the same clause for every regional name.
    boundaries = [-1, *(m.start() for m in _BOUNDARY_RE.finditer(text)), len(text)]
    previous_bounds = None
    field = None
    for m in _REGION_RE.finditer(text):
        left = boundaries[bisect_left(boundaries, m.start()) - 1] + 1
        right = boundaries[bisect_left(boundaries, m.end())]
        bounds = (left, right)
        if bounds != previous_bounds:
            context = text[left:right]
            field = None
            if _LOCATION_RE.search(context):
                field = "RESIDENCE" if _PERSON_LOCATION_RE.search(context) else "BUSINESS_LOCATION"
            previous_bounds = bounds
        if field is not None:
            _add(out, seen, row, field, m.group(), m.start(), m.end())

    for m in _BUSINESS_AGE.finditer(text):
        op = _OP[m.group("op")]
        _add(out, seen, row, "BUSINESS_AGE", int(m.group("n")), m.start(), m.end(), operator=op, unit="YEAR", value_type="NUMBER")

    for rx in (_AGE_RANGE_ALT, _AGE_RANGE):
        for m in rx.finditer(text):
            ctx = text[max(0, m.start()-32):min(len(text), m.end()+24)]
            if not _AGE_CONTEXT_RE.search(ctx) and not m.group(0).startswith("만"):
                continue
            value = {"lower": {"value": int(m.group("low")), "inclusive": True},
                     "upper": {"value": int(m.group("high")), "inclusive": m.group("upper") != "미만"}}
            _add(out, seen, row, "APPLICANT_AGE", value, m.start(), m.end(), operator="BETWEEN", unit="YEAR", value_type="RANGE")
    for m in _AGE_SINGLE.finditer(text):
        ctx = text[max(0, m.start()-32):min(len(text), m.end()+24)]
        if not _AGE_CONTEXT_RE.search(ctx):
            continue
        op = _OP[m.group("op")]
        _add(out, seen, row, "APPLICANT_AGE", int(m.group("n")), m.start(), m.end(), operator=op, unit="YEAR", value_type="NUMBER")

    additions = out[len(base):]
    full_ranges = [c["source"]["location"] for c in additions
                   if c.get("field") == "APPLICANT_AGE" and c.get("operator") == "BETWEEN"]
    additions = [c for c in additions if not (
        c.get("field") == "APPLICANT_AGE" and c.get("operator") != "BETWEEN"
        and any(r.get("start_char", 0) <= c["source"]["location"].get("start_char", -1)
                and c["source"]["location"].get("end_char", 0) <= r.get("end_char", -1)
                for r in full_ranges)
    )]
    corrected_spans = {"LOCATION": [], "AGE": []}
    for candidate in additions:
        field = candidate.get("field")
        loc = candidate["source"]["location"]
        if field in {"RESIDENCE", "BUSINESS_LOCATION"}:
            corrected_spans["LOCATION"].append((loc["start_char"], loc["end_char"]))
        if field in {"APPLICANT_AGE", "BUSINESS_AGE"}:
            corrected_spans["AGE"].append((loc["start_char"], loc["end_char"]))
    kept_base = []
    for candidate in base:
        field = candidate.get("field")
        loc = candidate.get("source", {}).get("location", {})
        start, end = loc.get("start_char"), loc.get("end_char")
        if field in {"RESIDENCE", "BUSINESS_LOCATION"}:
            spans = corrected_spans["LOCATION"]
        elif field in {"APPLICANT_AGE", "REPRESENTATIVE_AGE", "BUSINESS_AGE"}:
            spans = corrected_spans["AGE"]
        else:
            spans = ()
        conflict = start is not None and end is not None and any(
            max(start, a) < min(end, b) for a, b in spans
        )
        if not conflict:
            kept_base.append(candidate)
    # Exact duplicate baseline/context candidates collapse; conflicting baseline candidates are
    # replaced only inside this opt-in experimental version, with evidence retained.
    merged = kept_base + additions
    unique = {}
    for candidate in merged:
        loc = candidate.get("source", {}).get("location", {})
        key = (candidate.get("field"), candidate.get("operator"), repr(candidate.get("value")),
               loc.get("start_char"), loc.get("end_char"))
        unique.setdefault(key, candidate)
    return list(unique.values())
