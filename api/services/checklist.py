"""'확인 필요'(REQ_UNPARSED) 공고의 직접 확인할 항목(규칙 기반, 모델 없음).

자동으로 해석하지 못한 자격·제외 원문 구역에서 나이·지역·업력·업종·기업 규모·제외 대상 문장을 골라 항목으로 보여 준다.
**판정은 바꾸지 않는다.** 사용자가 원문을 보며 직접 확인하도록 돕는 목록일 뿐이며, 내 값과 견주어 충족 여부를 정하지 않는다
(user_value_hint는 사용자가 입력한 값을 옆에 보여 줄 뿐이다).
항목 모양: {kind, label, text, source_chunk_id, section, profile_field, user_value_hint, parsed}
"""
from __future__ import annotations

import re

SECTIONS = ("eligibility_api", "att_eligibility", "att_exclusion")  # unparsed_excerpts와 같은 구역
MAX_ITEMS = 12
MAX_PER_KIND = 3
MAX_TEXT = 200

LABEL = {"age": "나이", "region": "지역(소재지·거주지)", "business_age": "업력", "industry": "업종",
         "company_size": "기업 규모·유형", "exclusion": "신청 제외 대상"}
PROFILE_FIELD = {"age": "founder_age", "region": "region", "business_age": "business_age_years", "industry": "sme_facts",
                 "company_size": "sme_status", "exclusion": None}

_N = r"(\d{1,3})\s*세"
AGE_RANGE = re.compile(r"(?:만\s*)?(\d{1,2})\s*세?\s*(이상|초과)?\s*[~∼～\-–]\s*(?:만\s*)?" + _N + r"\s*(이하|미만)?")
AGE_ONE = re.compile(r"만\s*" + _N + r"\s*(이상|이하|미만|초과)")
REGION = re.compile(r"관내|소재(?:지|한|하는|하고)?|거주(?:지|하는|하고|자)?|주민등록|본점|본사|사업장\s*(?:주소|소재)|주소지|지역\s*내")
BIZ_AGE = re.compile(r"업력|창업\s*(?:후\s*)?\d+\s*년|설립\s*(?:후\s*)?\d+\s*년|개업\s*(?:후\s*)?\d+\s*년|"
                     r"사업자\s*등록[^.\n]{0,20}\d+\s*년|경력\s*\d+\s*년|\d+\s*년\s*(?:이내|미만|이하)")
INDUSTRY = re.compile(r"업종|제조업|업태|표준산업분류|KSIC|서비스업|도소매업|음식점업|숙박업|정보통신업")
SIZE = re.compile(r"중소기업|소상공인|중견기업|소기업|벤처기업|예비창업자|1인\s*창조기업|사회적기업|협동조합")
EXCLUDE = re.compile(r"제외|지원\s*불가|신청\s*불가|참여\s*불가|지원하지\s*않|신청할\s*수\s*없|참여할\s*수\s*없|제한")


HEADER = re.compile(r"^[<\[〈【(].*[>\]〉】)]$|^(?:(?:\d{1,2}|[가-하])[.)]\s*)?(?:지원\s*|신청\s*|참여\s*)?제외\s*(?:대상|업종|기준)?\s*[:：]?$")
FORM = re.compile(r"기재|\(\s*\)|☐")
# 목차 줄: "8. 지원대상 제외 등 유의사항 11"처럼 번호로 시작해 쪽 번호로 끝나는 짧은 줄
TOC = re.compile(r"^(?:\d{1,2}|[가-하]|[IVX]{1,4})[.)]\s*(?!.*(?:\d\s*세|이상|이하|미만|초과|[()]))\S.{0,40}?\s\d{1,3}$")


def _clean(raw: str) -> str:
    """표 줄(| 칸 | 칸 |)은 빈 칸·구분선을 빼고 ' · '로 잇고, <br>·제목 표시(#)를 지운다."""
    s = re.sub(r"<br\s*/?>", " ", raw, flags=re.I)
    if s.lstrip().startswith("|"):
        cells = [c.strip() for c in s.strip().strip("|").split("|")]
        s = " · ".join(dict.fromkeys(c for c in cells if c and not re.fullmatch(r"[-:\s]+", c)))
    return re.sub(r"^#+\s*", "", s.strip())


def _lines(text: str) -> list[str]:
    """구역 원문 → 문장(줄) 목록. 글머리표·공백을 정리하고, 제목줄(`<지원제외>`)·서식 칸·너무 짧은 줄은 버린다."""
    out = []
    for raw in re.split(r"[\n\r]+|(?<=[다음함됨])\.\s+", text or ""):
        s = re.sub(r"\s+", " ", _clean(raw)).strip(" -·•❍○◦▪■□※*ㆍ\t")
        if len(re.sub(r"\s", "", s)) < 8 or HEADER.match(s) or FORM.search(s) or TOC.match(s):
            continue
        out.append(s if len(s) <= MAX_TEXT else s[:MAX_TEXT].rstrip() + "…")
    return out


def _key(line: str) -> str:
    """같은 문장 판별용: 번호(1. 가. ① ㅇ)와 앞머리 이름표('연 령 :')를 지운다."""
    line = re.sub(r"^(?:(?:\d{1,2}|[가-하])[.)]|[ㅇ①-⑳]|[oO](?=\s))?\s*(?:[^:：]{1,8}[:：])?", "", line)
    return re.sub(r"[\W_ㆍ]", "", line)[:60]  # 공백·문장부호(ㆍ와 ·의 차이 등)를 지운다


def parse_age(line: str) -> dict | None:
    """'만 18세 이상 ~ 만 50세 미만' → {min, min_inclusive, max, max_inclusive}. 못 읽으면 None."""
    m = AGE_RANGE.search(line)
    if m:
        lo, lo_op, hi, hi_op = int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)
        if 10 <= lo < hi <= 100:
            return {"min": lo, "min_inclusive": lo_op != "초과", "max": hi, "max_inclusive": hi_op != "미만"}
    m = AGE_ONE.search(line)
    if m:
        v, op = int(m.group(1)), m.group(2)
        if 10 <= v <= 100:
            return ({"min": v, "min_inclusive": op == "이상"} if op in ("이상", "초과")
                    else {"max": v, "max_inclusive": op == "이하"})
    return None


def classify(line: str, section: str) -> list[tuple[str, dict | None]]:
    """한 줄이 해당하는 항목 종류들(앞이 대표 종류). 제외 구역의 줄은 모두 제외 대상이다."""
    kinds: list[tuple[str, dict | None]] = []
    age = parse_age(line)
    if age:
        kinds.append(("age", age))
    bare = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", line)  # 괄호 안의 '(맨손어업 제외)'는 제외 대상 문장이 아니다
    if section == "att_exclusion" or EXCLUDE.search(bare):
        kinds.append(("exclusion", None))
        return kinds  # 제외 문장은 다른 종류(업종·규모)로 겹쳐 세지 않는다
    if REGION.search(line):
        kinds.append(("region", None))
    if BIZ_AGE.search(line):
        kinds.append(("business_age", None))
    if SIZE.search(line):
        kinds.append(("company_size", None))
    if INDUSTRY.search(line):
        kinds.append(("industry", None))
    return kinds


def user_value_hint(kind: str, profile: dict | None, region_name=None) -> str | None:
    """입력한 값을 그대로 보여 준다(충족 여부는 말하지 않는다). 입력이 없으면 입력 안내."""
    p = profile or {}
    if kind == "age":
        if p.get("founder_age") is not None:
            return f"입력한 대표자 나이: 만 {p['founder_age']}세"
        if p.get("birth_date"):
            return f"입력한 생년월일: {p['birth_date']}"
        return "대표자 나이를 입력하지 않았습니다"
    if kind == "region":
        if p.get("region"):
            return f"입력한 소재지: {region_name(p['region']) if region_name else p['region']}"
        return "소재지를 입력하지 않았습니다"
    if kind == "business_age":
        if p.get("business_start_date"):
            return f"입력한 사업 개시일: {p['business_start_date']}"
        if p.get("business_age_years") is not None:
            return f"입력한 업력: {p['business_age_years']}년"
        if p.get("pre_founder"):
            return "예비창업자로 입력했습니다"
        return "업력을 입력하지 않았습니다"
    if kind == "company_size":
        if p.get("sme_status"):
            if p["sme_status"] == "certified" and p.get("sme_cert_valid_until"):
                return f"중소기업확인서 보유(유효기간 {p['sme_cert_valid_until']}까지)로 입력했습니다"
            return {"certified": "중소기업확인서 보유로 입력했습니다", "expected": "중소기업 예정으로 입력했습니다"}.get(p["sme_status"])
        if p.get("applicant_type"):
            t = p["applicant_type"]
            return "입력한 신청 대상: " + (", ".join(t) if isinstance(t, list) else str(t))
        return None
    if kind == "industry":
        code = (p.get("sme_facts") or {}).get("industry_code") if isinstance(p.get("sme_facts"), dict) else None
        return f"입력한 업종 코드: {code}" if code else None
    return None


def checklist(chunks: list[dict], profile: dict | None = None, region_name=None) -> list[dict]:
    """한 공고의 청크 → 직접 확인할 항목 목록(구역 순서·원문 순서). 한 문장은 항목 하나(대표 종류 kind, 나머지는 also).
    같은 문장(공백·이름표만 다른 것 포함)은 한 번만, 종류마다 MAX_PER_KIND개, 모두 MAX_ITEMS개까지."""
    items: list[dict] = []
    seen: set[str] = set()
    per_kind: dict[str, int] = {}
    for sec in SECTIONS:
        for c in chunks:
            section = c.get("section", "")
            if section.split("@")[0] != sec:
                continue
            for line in _lines(c.get("text", "")):
                kinds = classify(line, sec)
                key = _key(line)
                if not kinds or key in seen:
                    continue
                pick = next(((k, p) for k, p in kinds if per_kind.get(k, 0) < MAX_PER_KIND), None)
                if pick is None:
                    continue
                kind, parsed = pick
                seen.add(key)
                per_kind[kind] = per_kind.get(kind, 0) + 1
                items.append({"kind": kind, "label": LABEL[kind], "text": line, "source_chunk_id": c["chunk_id"],
                              "section": section, "profile_field": PROFILE_FIELD[kind],
                              "user_value_hint": user_value_hint(kind, profile, region_name), "parsed": parsed,
                              "also": [k for k, _ in kinds if k != kind]})
                if len(items) >= MAX_ITEMS:
                    return items
    return items
