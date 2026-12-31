"""질문 속 기관 줄임말을 그래프의 정식 이름으로 맞춘다(2026-12-28).

새 질문으로 재니 그래프 질의가 가장 많이 틀린 까닭이 기관 이름이었다(코트라 → 다른 기관, 경기TP → 그대로 찾아 0건).
기관은 1,200개가 넘어 지시문에 다 적을 수 없다. 두 곳에서 코드로 맞춘다.
  ① find_orgs: 질문의 줄임말을 찾아 정식 이름을 모델에 알려 준다.
  ② OrgNames.resolve: 모델이 쓴 이름이 그래프에 없으면 줄임말 표와 '(재)' 같은 표기 차이로만 맞춘다. 비슷한 이름을 추측하지 않는다.
"""
from __future__ import annotations

import logging
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("jiwongak.org_names")
PATH = Path(__file__).resolve().parents[2] / "config" / "org_short_names.yaml"
NAMES_TTL_S = 3600
RETRY_S = 60
NAMES_QUERY = "MATCH (o:Organization) RETURN o.name AS name"

SIDO = {
    "서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시", "인천": "인천광역시", "대전": "대전광역시", "울산": "울산광역시",
    "세종": "세종특별자치시", "경기": "경기도", "강원": "강원특별자치도", "충북": "충청북도", "충남": "충청남도", "전북": "전북특별자치도",
    "경북": "경상북도", "경남": "경상남도", "제주": "제주특별자치도", "광주": None, "전남": None,
}
_AREA = "|".join(SIDO) + "|포항"
# 지역 + 기관 종류. 이름은 그래프에 실제로 있는 꼴이다(광주테크노파크는 '(재)'가 붙어 있어 resolve가 맞춘다)
_REGIONAL = re.compile(rf"(?P<area>{_AREA})\s*(?:(?P<tp>TP|티피|테크노파크)|(?P<ccei>창경센터|창경|창조경제혁신센터|창조경제센터)|(?P<sinbo>신보|신용보증재단))",
                       re.IGNORECASE)
_KIND = {"tp": "테크노파크", "ccei": "창조경제혁신센터", "sinbo": "신용보증재단"}
# 표에 없는 기관도 이름 끝말로 알아본다(의도 분류에만 쓴다. 이름을 바꾸지는 않는다)
_BY_SUFFIX = re.compile(r"[가-힣A-Za-zⅠ-Ⅹ]{2,}대학교?\s[가-힣A-Za-z0-9·]{0,14}(?:센터|산학협력단|사업단|지원단|대학원)|"  # 한라대학교 창업보육센터
                        r"[가-힣A-Za-z0-9·]{2,}(?:진흥원|진흥공단|진흥재단|공단|공사|재단|테크노파크|혁신센터|지원센터|권익센터|진흥회|협회|중앙회|"
                        r"산학협력단|기술원|표준원|상공회의소|시청|구청|군청|도청|"
                        # 2026-12-29: 열린 공고의 기관 389곳 중 169곳을 못 알아봤다. 그 이름들의 끝말을 더한다
                        r"사업단|추진단|연구원|시험원|평가원|개발원|보호원|융합원|투자원|인증원|금융원|위원회|협의회|연합회|보증기금|생산성본부|지원본부|지역본부|"
                        r"재산센터|보육센터|일하기센터|개발센터|기술센터|혁신성장센터|진흥센터|해냄센터|드림센터|대학교|산업은행|농협은행|기업은행)|국세청|특허청|조달청|방위사업청|산림청|농촌진흥청|기상청|질병관리청"
                        # '(주)○○', '○○ 주식회사', '○○대학 창업보육센터'
                        r"|\((?:재|사|주|유)\)\s?[가-힣A-Za-z0-9·]{2,}?(?=에서|\s|$)|주식회사\s[가-힣A-Za-z0-9·]{2,}?(?=에서|\s|$)|[가-힣A-Za-z0-9·]{2,}\s주식회사")
# 기관 이름이 아니라 시설·조건을 부르는 말("창업보육센터 입주 사업", "대학교 지원사업")
_NOT_ORG = re.compile(r"(기업)?부설연구원|(대학교?\s*)?창업보육센터|비즈니스센터|(국립|사립|전문|지역|우리)대학교|심사위원회|평가위원회")
_PROVINCE = re.compile(rf"(?P<area>{'|'.join(k for k, v in SIDO.items() if v)})(?:도청|시청|도|시)")
# 시도 이름은 지역 조건으로도 쓰이므로, 공고를 냈다고 분명히 말할 때만 기관으로 본다
ISSUED = re.compile(r"\s*(이|가|에서|에서는|측에서)?\s*(\S+\s+)?(낸|내놓은|올린|공고한|발표한|게시한)(?=\s|$)")
# 줄임말 뒤에 올 수 있는 말. '산업부문', '기보유'처럼 다른 낱말의 앞부분인 경우를 거른다
_AFTER = (r"(?=$|[^가-힣A-Za-z0-9]|(?:이랑|랑|이나|나|에서|에서는|에서만|에|의|이|가|은|는|을|를|과|와|도|로|으로|쪽|측|발|거|것|공고|사업|주관|수행|소관)"
          r"(?:$|[^가-힣]|[가-힣]))")
_BEFORE = r"(?<![가-힣A-Za-z0-9])"
_LEGAL = re.compile(r"^\s*(?:\((?:재|사|주|유)\)|㈜|재단법인|사단법인|주식회사)\s*|\s*(?:\((?:주|유)\)|㈜|주식회사)\s*$")


@lru_cache(maxsize=1)
def short_names() -> dict[str, str]:
    """줄임말(소문자) → 정식 이름."""
    data = yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}
    return {str(a).lower(): formal for formal, aliases in (data.get("names") or {}).items() for a in aliases}


@lru_cache(maxsize=1)
def _short_re() -> re.Pattern[str]:
    words = sorted(short_names(), key=len, reverse=True)
    return re.compile(_BEFORE + "(" + "|".join(map(re.escape, words)) + ")" + _AFTER, re.IGNORECASE)


def _regional(m: re.Match[str]) -> str:
    return m["area"] + next(v for k, v in _KIND.items() if m[k])


def find_orgs(question: str) -> dict[str, str]:
    """질문에 나온 줄임말 → 정식 이름. 이미 정식 이름이면 넣지 않는다."""
    q, out = question or "", {}
    for m in _REGIONAL.finditer(q):
        if _regional(m) != m.group(0):
            out[m.group(0)] = _regional(m)
    for m in _short_re().finditer(q):
        out.setdefault(m.group(1), short_names()[m.group(1).lower()])
    for start, end in province_spans(q):  # '강원도가 낸 공고'의 강원도는 지역 조건이 아니라 공고 기관이다
        if ISSUED.match(q[end:end + 30]):
            out[q[start:end]] = expand(q[start:end])
    return out


def org_spans(question: str) -> list[tuple[int, int]]:
    """질문에서 줄임말이나 정식 이름으로 기관을 부른 자리(의도 분류가 쓴다)."""
    q = question or ""
    spans = [m.span() for m in _REGIONAL.finditer(q)] + [m.span(1) for m in _short_re().finditer(q)]
    spans += [m.span() for m in _BY_SUFFIX.finditer(q) if not _NOT_ORG.fullmatch(m.group(0))]
    for name in set(short_names().values()):
        spans += [m.span() for m in re.finditer(re.escape(name), q)]
    return sorted(set(spans))


def province_spans(question: str) -> list[tuple[int, int]]:
    """시도를 부른 자리. 지역 조건인지 공고 기관인지는 부르는 쪽이 뒤의 말로 가른다."""
    names = "|".join(sorted((v for v in SIDO.values() if v), key=len, reverse=True))
    return [m.span() for m in re.finditer(rf"{names}|{_PROVINCE.pattern}", question or "")]


def _plain(name: str) -> str:
    prev, s = None, name
    while prev != s:
        prev, s = s, _LEGAL.sub("", s)
    return re.sub(r"\s+", "", s).lower()


def expand(name: str) -> str:
    """이름 전체가 줄임말일 때만 정식 이름으로 바꾼다."""
    s = name.strip()
    if (formal := short_names().get(s.lower())):
        return formal
    if (m := _REGIONAL.fullmatch(s)):
        return _regional(m)
    if (m := _PROVINCE.fullmatch(s)):
        return SIDO[m["area"]] or s
    return s


def _variants(name: str) -> list[str]:
    """이름 앞부분만 다르게 부른 꼴: 발명진흥회 → 한국발명진흥회, 경북경제진흥원 → 경상북도경제진흥원."""
    out = [name, "한국" + name]
    for short, formal in SIDO.items():
        if formal and name.startswith(short) and not name.startswith(formal):
            out.append(formal + name[len(short):])
    return out


class OrgNames:
    """그래프의 기관 이름 목록(1시간 보관). 읽지 못하면 줄임말만 바꾼다."""

    def __init__(self, graph: Any, clock=time.monotonic):
        self._graph, self._clock = graph, clock
        self._names: frozenset[str] = frozenset()
        self._plain: dict[str, set[str]] = {}
        self._until = float("-inf")

    def _load(self) -> None:
        if self._clock() < self._until:
            return
        try:
            rows = self._graph.read_cypher(NAMES_QUERY, {}, max_rows=5000)
            names = frozenset(r["name"] for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str))
        except Exception as e:  # noqa: BLE001 - 이름 맞추기는 보조라 조회 실패가 답을 막지 않는다
            log.warning("org names load failed: %s", type(e).__name__)
            self._until = self._clock() + RETRY_S
            return
        plain: dict[str, set[str]] = {}
        for n in names:
            plain.setdefault(_plain(n), set()).add(n)
        self._names, self._plain, self._until = names, plain, self._clock() + NAMES_TTL_S

    def resolve(self, name: str) -> str:
        self._load()
        if name in self._names:
            return name
        full = expand(name)
        if full in self._names:
            return full
        found: set[str] = set()
        for cand in _variants(full):
            found |= self._plain.get(_plain(cand), set())
        return next(iter(found)) if len(found) == 1 else full
