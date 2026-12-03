"""기관 이름 비교 키와 기관 노드 묶기(ORG-1). 그래프 내보내기(build.py)와 판정 엔진(engine.py)이 함께 쓴다.

무거운 모듈을 부르지 않는다(engine ↔ build 순환 import를 피하려고 build.py에서 옮김, 2026-12-03).
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

# 기관 이름 비교 키에서 지우는 것: 공백·가운뎃점, 법인 표기. ㈜·㈔는 NFKC 뒤 (주)·(사)가 된다
# 재단·사단·학교·사회복지법인 표기는 2026-12-03 추가(ORG-1, 사용자 결정·팀 검토 전): "(재)서울경제진흥원"·"재단법인 서울경제진흥원"
_ORG_SEP = re.compile(r"[\s·ㆍ・‧ᆞ]+")
_ORG_CORP = re.compile(r"\(주\)|주식회사|\(재\)|\(사\)|재단법인|사단법인|학교법인|사회복지법인")
# 괄호 속 영문은 공식 약칭 사전으로 동일성을 확인한 경우에만 생략한다.
_ORG_ABBR_PAREN = re.compile(r"\([A-Za-z][A-Za-z0-9&\-]{1,14}\)")
_ORG_ALIASES: dict[str, str] | None = None


def _org_aliases() -> dict[str, str]:
    """공식 약칭 표(data/ref/org_aliases_v0.1.json). 이름 전체가 약칭일 때만 정식 이름으로 바꾼다."""
    global _ORG_ALIASES
    if _ORG_ALIASES is None:
        p = Path(__file__).resolve().parents[2] / "data" / "ref" / "org_aliases_v0.1.json"
        raw = json.loads(p.read_text(encoding="utf-8"))["aliases"] if p.exists() else {}
        _ORG_ALIASES = {_org_key_base(k): _org_key_base(v) for k, v in raw.items()}
    return _ORG_ALIASES


def _org_key_base(name: str) -> str:
    t = unicodedata.normalize("NFKC", name)
    return _ORG_CORP.sub("", _ORG_SEP.sub("", t)).lower()


def org_key(name: str) -> str:
    """기관 이름 비교 키. 띄어쓰기·법인 표기만 다른 이름(예: '(주)리벤처스'·'주식회사 리벤처스', '(재)○○'·'재단법인 ○○')을 같은 기관으로 본다."""
    k = _org_key_base(name)
    aliases = _org_aliases()
    if k in aliases:
        return aliases[k]
    # 영문 괄호가 지점·부서 표기일 수도 있다. 사전의 약칭과 본명이 같은 기관일 때만 생략한다.
    normalized = unicodedata.normalize("NFKC", name)
    match = _ORG_ABBR_PAREN.search(normalized)
    if match:
        bare = _org_key_base(normalized[:match.start()] + normalized[match.end():])
        abbreviation = _org_key_base(match.group()[1:-1])
        if aliases.get(abbreviation) == aliases.get(bare, bare):
            return aliases.get(bare, bare)
    return k


def org_index(names: Iterable[str]) -> dict[str, dict]:
    """원문 기관 이름들 -> {원문 이름(strip): {"org_id", "name"(대표 표기), "aliases"(다른 표기)}}.

    같은 비교 키의 이름은 한 기관이다(2026-12-02 정규화 점검 P1, 사용자 결정·팀장 요청).
    끝이 잘린 것으로 보이는 이름도 확인된 별칭이 아니면 별도 기관으로 둔다(길이·빈도만으로 같은 기관이라 할 수 없다, DECISIONS §8.1).
    대표 표기는 가장 많이 쓰인 표기(같으면 짧은 것, 그다음 가나다순)이고, id는 대표 표기의 해시다.
    그래서 표기가 하나뿐인 기관의 id는 예전(원문 이름 해시)과 같고, 중복 묶음만 바뀐다.
    """
    counts = Counter(n.strip() for n in names if n and n.strip())
    groups: dict[str, list[str]] = {}
    for n in counts:
        groups.setdefault(org_key(n), []).append(n)
    out: dict[str, dict] = {}
    for variants in groups.values():
        rep = min(variants, key=lambda v: (-counts[v], len(v), v))
        info = {"org_id": f"ORG:{hashlib.sha1(rep.encode()).hexdigest()[:12]}", "name": rep,
                "aliases": sorted(v for v in variants if v != rep)}
        for v in variants:
            out[v] = info
    return out
