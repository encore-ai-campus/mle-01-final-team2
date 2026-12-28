"""쉬운 용어 풀이집(config/plain_terms.yaml). '업력·자부담·바우처' 같은 말과 법령 용어 23개를 모델 없이 풀어 준다.

공고 원문에는 이런 말이 조건으로만 쓰여, 공고에서 뜻을 찾으면 보류되거나 한 공고의 조건을 뜻처럼 답했다(2026-12-27 확인).
- asked(): 질문 전체가 용어 뜻만 묻는가. 규칙 라우팅에 쓰므로 좁게 본다("바우처 신청 방법이 뭐야"는 아니다).
- 법령 용어는 원문 카드와 함께 보인다. 원문이 풀이를 쓸 때와 달라졌으면(fresh) 풀이를 쓰지 않고 모델이 원문으로 설명한다.
- find(): 이미 정의 에이전트로 온 질문에서 용어를 찾는다. 낱말 경계를 지켜 '보증금'을 '보증'으로 보지 않는다.
"""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "config" / "plain_terms.yaml"
FOOTER = "일반적인 뜻을 쉽게 풀어 쓴 것이며 법령 정의가 아닙니다. 정확한 기준은 신청하려는 공고문에서 확인해 주세요."
LAW_FOOTER = "법령 원문을 쉽게 풀어 쓴 안내입니다. 해당 여부는 판단하지 않으며, 신청하려는 공고문과 주관 기관에서 확인해 주세요."

# 앞에 붙는 군말. 특정 공고를 가리키는 말("이 공고에서")은 넣지 않는다: 그 공고의 기준을 묻는 질문이다
_LEAD = r"(?:(?:그럼|그러면|그런데|근데|혹시|여기서|공고에서|공고에|공고문에서|공고문에|지원\s*사업에서|지원\s*사업에)\s+)*(?:(?:말하는|나오는|쓰는|적힌)\s+)?"
_JOSA = r"(?:이?라는\s*(?:말|용어|단어|게|건|것)(?:이|은|는)?|이?란|의|이|가|은|는)?"
_WHAT = (r"(?:뭐(?:야|예요|에요|죠|지|냐|니|임|인가요|인가|인지|인데)?|뭔(?:가요|가|지|데요|데)?|"
         r"무엇(?:인가요|인가|인지|이야|이에요|입니까|일까요|일까)?)")
_TELL = r"(?:(?:좀|쉽게|자세히)\s*)*(?:알려|설명|풀이|궁금|모르)\S{0,5}(?:\s*(?:줘|주세요|줘요|줄래|줄래요|주실래요))?"
# '바우처 알려줘'는 사업을 찾는 말일 수 있어 뜻으로 보지 않는다. '설명해줘'만 받는다
_EXPLAIN = r"(?:(?:좀|쉽게|자세히)\s*)*(?:설명|풀이)\S{0,4}(?:\s*(?:줘|주세요|줘요|줄래|줄래요|주실래요))?"
_MEAN = r"(?:(?:무슨|어떤)\s*(?:뜻|말|의미)|뜻|의미|정의|개념)(?:이야|이에요|인가요|인가|인지|이죠|이지|입니까|이|은|는|을|를)?"
_ASK = rf"(?:(?:정확한|정확히|대체|도대체|쉽게)\s*)?(?:{_MEAN}\s*(?:{_WHAT})?\s*(?:{_TELL})?|{_WHAT}\s*(?:{_TELL})?|{_EXPLAIN})"
_HOW = r"(?:(?:법적으로|법률상|법으로|정확히|정확하게|구체적으로|서로|대체|도대체)\s*)*"
_DIFF = rf"(?:의|은|는|이|가)?\s*{_HOW}(?:차이(?:점)?|다른\s*점|(?:뭐가|무엇이|어떻게)\s*{_HOW}(?:달라|다른|다르))\S{{0,4}}\s*(?:{_WHAT})?\s*(?:{_TELL})?"
_AFTER = r"(?=$|[^가-힣A-Za-z0-9]|이|가|은|는|을|를|의|란|라|랑|과|와|하고|도)"


def _loose(name: str) -> str:
    """띄어쓰기를 가리지 않는 정규식('상시근로자' = '상시 근로자')."""
    return r"\s*".join(re.escape(c) for c in re.sub(r"\s+", "", name))


@lru_cache(maxsize=1)
def load_plain_terms() -> dict[str, dict]:
    """용어·별칭(공백 없이, 소문자) → 항목."""
    import yaml

    out: dict[str, dict] = {}
    d = yaml.safe_load(PATH.read_text(encoding="utf-8"))
    for e in [*d["terms"], *({**x, "law": True} for x in d["law_terms"])]:
        for name in (e["term"], *e.get("aliases", [])):
            out[re.sub(r"\s+", "", name).lower()] = e
    return out


@lru_cache(maxsize=1)
def _patterns() -> tuple[re.Pattern, re.Pattern, re.Pattern, re.Pattern]:
    table = load_plain_terms()

    def names(keep) -> str:
        return "|".join(_loose(n) for n in sorted((n for n, e in table.items() if keep(e)), key=len, reverse=True))

    t, law, common = names(lambda e: True), names(lambda e: e.get("law")), names(lambda e: not e.get("law"))
    one = re.compile(rf"{_LEAD}[\"'‘“]?(?P<a>{t})[\"'’”]?\s*(?:{_JOSA}\s*{_ASK}|이?란)", re.IGNORECASE)
    two = re.compile(rf"{_LEAD}(?P<a>{t})\s*(?:이랑|랑|하고|과|와)\s*(?P<b>{t})\s*{_DIFF}", re.IGNORECASE)
    # 법령 용어는 '기준·범위'를 물어도 뜻이다("중소기업 기준이 뭐야"). 흔한 말의 기준("매출액 기준")은 공고마다 달라 받지 않는다
    std = re.compile(rf"{_LEAD}(?P<a>{law})\s*(?:의|은|는)?\s*(?:기준|범위)(?:이|가|은|는|을|를)?\s*(?:{_WHAT})?\s*(?:{_TELL})?", re.IGNORECASE)
    return one, two, std, re.compile(rf"(?<![가-힣A-Za-z0-9])(?:{common}){_AFTER}", re.IGNORECASE)


def _entry(text: str) -> dict:
    return load_plain_terms()[re.sub(r"\s+", "", text).lower()]


def asked(question: str) -> list[dict]:
    """질문 전체가 풀이집 용어의 뜻(또는 두 용어의 차이)만 물으면 그 항목들. 아니면 빈 목록."""
    q = re.sub(r"[\s?!.~]+$", "", (question or "").strip())
    one, two, std, _ = _patterns()
    m = one.fullmatch(q) or std.fullmatch(q)
    if m:
        return [_entry(m["a"])]
    m = two.fullmatch(q)
    if m:
        a, b = _entry(m["a"]), _entry(m["b"])
        return [a] if a is b else [a, b]
    return []


def find(question: str) -> list[dict]:
    """질문 속 흔한 말(법령 용어 제외) 가운데 가장 긴 것 하나."""
    hits = [m.group(0) for m in _patterns()[3].finditer(question or "")]
    return [_entry(max(hits, key=len))] if hits else []


def compared(question: str) -> list[dict]:
    """정의 에이전트로 온 질문이 풀이집 용어 둘의 차이를 물으면 그 두 항목. 아니면 빈 목록.

    한 용어의 원문만 주고 모델에 맡기면 다른 용어의 법 이름을 지어냈다(2026-12-28).
    """
    if not re.search(r"차이|다르|다른|달라|구분|구별|비교", question or ""):
        return []
    names = "|".join(_loose(n) for n in sorted(load_plain_terms(), key=len, reverse=True))
    found = {}
    for m in re.finditer(rf"(?<![가-힣A-Za-z0-9])({names}){_AFTER}", question, re.IGNORECASE):
        e = _entry(m[1])
        found[e["term"]] = e
    return list(found.values()) if len(found) == 2 else []


def render(entries: list[dict]) -> str:
    parts = [e["text"] + (f" {e['note']}" if e.get("note") else "") for e in entries]
    return "\n\n".join([*parts, LAW_FOOTER if any(e.get("law") for e in entries) else FOOTER])


def text_hash(text: str) -> str:
    """법령 원문의 지문(공백은 무시)."""
    return hashlib.sha256(re.sub(r"\s+", "", text or "").encode("utf-8")).hexdigest()[:12]


def fresh(entries: list[dict], laws: dict[str, dict]) -> bool:
    """법령 용어 풀이가 지금 원문을 보고 쓴 것인가. 사전에 없거나 원문이 바뀌었으면 False."""
    return all(e["term"] in laws and text_hash(laws[e["term"]]["text"]) == e["text_hash"] for e in entries if e.get("law"))


if __name__ == "__main__":  # 원문이 바뀐 용어와 새 지문을 찍는다
    from agent.agents.definition import load_terms

    for name, d in load_terms().items():
        e = load_plain_terms().get(re.sub(r"\s+", "", name).lower(), {})
        print(name, text_hash(d["text"]), "같음" if e.get("text_hash") == text_hash(d["text"]) else "다름: 풀이를 다시 확인")
