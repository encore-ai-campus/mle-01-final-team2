"""쉬운 용어 풀이집(config/plain_terms.yaml). 법령 용어 사전에 없는 '업력·자부담·바우처' 같은 말을 모델 없이 풀어 준다.

공고 원문에는 이런 말이 조건으로만 쓰여, 공고에서 뜻을 찾으면 보류되거나 한 공고의 조건을 뜻처럼 답했다(2026-12-27 확인).
- asked(): 질문 전체가 용어 뜻만 묻는가. 규칙 라우팅에 쓰므로 좁게 본다("바우처 신청 방법이 뭐야"는 아니다).
- find(): 이미 정의 에이전트로 온 질문에서 용어를 찾는다. 낱말 경계를 지켜 '보증금'을 '보증'으로 보지 않는다.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "config" / "plain_terms.yaml"
FOOTER = "일반적인 뜻을 쉽게 풀어 쓴 것이며 법령 정의가 아닙니다. 정확한 기준은 신청하려는 공고문에서 확인해 주세요."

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
_DIFF = rf"(?:의|은|는|이|가)?\s*(?:차이(?:점)?|다른\s*점|(?:뭐가|무엇이|어떻게)\s*(?:달라|다른|다르))\S{{0,4}}\s*(?:{_WHAT})?\s*(?:{_TELL})?"
_AFTER = r"(?=$|[^가-힣A-Za-z0-9]|이|가|은|는|을|를|의|란|라|랑|과|와|하고|도)"


def _loose(name: str) -> str:
    """띄어쓰기를 가리지 않는 정규식('상시근로자' = '상시 근로자')."""
    return r"\s*".join(re.escape(c) for c in re.sub(r"\s+", "", name))


@lru_cache(maxsize=1)
def load_plain_terms() -> dict[str, dict]:
    """용어·별칭(공백 없이, 소문자) → 항목."""
    import yaml

    out: dict[str, dict] = {}
    for e in yaml.safe_load(PATH.read_text(encoding="utf-8"))["terms"]:
        for name in (e["term"], *e.get("aliases", [])):
            out[re.sub(r"\s+", "", name).lower()] = e
    return out


@lru_cache(maxsize=1)
def _patterns() -> tuple[re.Pattern, re.Pattern, re.Pattern]:
    t = "|".join(_loose(n) for n in sorted(load_plain_terms(), key=len, reverse=True))
    one = re.compile(rf"{_LEAD}[\"'‘“]?(?P<a>{t})[\"'’”]?\s*(?:{_JOSA}\s*{_ASK}|이?란)", re.IGNORECASE)
    two = re.compile(rf"{_LEAD}(?P<a>{t})\s*(?:이랑|랑|하고|과|와)\s*(?P<b>{t})\s*{_DIFF}", re.IGNORECASE)
    return one, two, re.compile(rf"(?<![가-힣A-Za-z0-9])(?:{t}){_AFTER}", re.IGNORECASE)


def _entry(text: str) -> dict:
    return load_plain_terms()[re.sub(r"\s+", "", text).lower()]


def asked(question: str) -> list[dict]:
    """질문 전체가 풀이집 용어의 뜻(또는 두 용어의 차이)만 물으면 그 항목들. 아니면 빈 목록."""
    q = re.sub(r"[\s?!.~]+$", "", (question or "").strip())
    one, two, _ = _patterns()
    m = one.fullmatch(q)
    if m:
        return [_entry(m["a"])]
    m = two.fullmatch(q)
    if m:
        a, b = _entry(m["a"]), _entry(m["b"])
        return [a] if a is b else [a, b]
    return []


def find(question: str) -> list[dict]:
    """질문 속 풀이집 용어 가운데 가장 긴 것 하나."""
    hits = [m.group(0) for m in _patterns()[2].finditer(question or "")]
    return [_entry(max(hits, key=len))] if hits else []


def render(entries: list[dict]) -> str:
    parts = [e["text"] + (f" {e['note']}" if e.get("note") else "") for e in entries]
    return "\n\n".join([*parts, FOOTER])
