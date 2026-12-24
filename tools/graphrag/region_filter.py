"""공고 지역 검색 필터(결정 C-6 ②: 기업마당 소관 기관 시도는 자격 조건이 아니라 "검색 필터로만").

판정(verdict)은 바꾸지 않는다. 사용자 지역의 시도와 공고의 시도(소관 기관 시도·기업마당 지역 태그·K-Startup 지원 지역)를
견주어, 공고가 **다른 특정 시도** 공고일 때만 목록에서 뺀다. 전국 공고·지역을 모르는 공고는 늘 남긴다.

- 공고 시도: `region_concept_ids`(소관 기관 시도 또는 supt_regin) ∪ `region_tags_hint`(기업마당 지역 태그).
  `region_scope_hint=ALL_SIDO_TAGGED`(전 시도 태그)이거나 전국 개념이 있으면 전국으로 본다.
  단, 제목 앞 머리표가 시도 약칭으로만 되어 있으면(`[광주] …`, `[대구ㆍ경북] …`) 그 시도를 쓴다(화면에 보이는 지역과 맞춘다).
- 사용자 시도: 프로필 지역(시군구 등)의 행정·묶음 상위 중 SIDO 단계 개념. 시도를 못 찾으면 거르지 않는다.
"""
from __future__ import annotations

import re
from typing import NamedTuple

from .regions import NATIONWIDE, RegionGraph

NATIONAL, SIDO, UNKNOWN = "NATIONWIDE", "SIDO", "UNKNOWN"


def sido_of(rid: str | None, rg: RegionGraph) -> set[str]:
    """개념의 시도(자기 자신이 시도면 자신). 묶음(광주(구) 등)은 상위 시도로 올라간다. 모르면 빈 집합."""
    if not rid or rid == NATIONWIDE:
        return set()
    if rg.nodes.get(rid, {}).get("level") == "SIDO":
        return {rid}
    return {a for a in rg.ancestors(rid, max_hops=4) if rg.nodes.get(a, {}).get("level") == "SIDO"}


TITLE_TAG = re.compile(r"^\s*\[([^\]]{1,40})\]")


def title_sidos(title: str | None, rg: RegionGraph) -> set[str]:
    """제목 머리표 `[경북]`·`[대구ㆍ경북]`의 시도. 머리표 낱말이 모두 시도 약칭일 때만(`[호남권]`·`[한양대학교]`는 빈 집합)."""
    m = TITLE_TAG.match(title or "")
    if not m:
        return set()
    out: set[str] = set()
    for tok in re.split(r"[ㆍ·,/\s]+", m.group(1).strip()):
        rid = rg.resolve_abbr(tok) if tok else None
        if not rid or rid == NATIONWIDE:
            return set()
        out |= sido_of(rid, rg)
    return out


def notice_region(n: dict, rg: RegionGraph) -> tuple[str, set[str]]:
    """공고 지역 범위: (NATIONWIDE, ∅) / (SIDO, 시도 ID 집합) / (UNKNOWN, ∅)."""
    by_title = title_sidos(n.get("title"), rg)
    if by_title:
        return SIDO, by_title
    ids = list(n.get("region_concept_ids") or [])
    if not ids:  # 원본 파서 층(region_concept_ids 없음)은 조건에서 지역을 읽는다
        ids = [c["value"]["concept_id"] for c in n.get("conditions", [])
               if c.get("attribute") == "region" and isinstance(c.get("value"), dict) and c["value"].get("concept_id")]
    if NATIONWIDE in ids or n.get("region_scope_hint") == "ALL_SIDO_TAGGED":
        return NATIONAL, set()
    sidos: set[str] = set()
    for rid in ids:
        sidos |= sido_of(rid, rg)
    for tag in n.get("region_tags_hint") or []:
        rid = rg.resolve_abbr(tag)
        if rid == NATIONWIDE:
            return NATIONAL, set()
        sidos |= sido_of(rid, rg)
    return (SIDO, sidos) if sidos else (UNKNOWN, set())


def short_name(rid: str, rg: RegionGraph) -> str:
    """시도 약칭(서울·경북 …). 약칭이 없으면 정식 이름."""
    inv = getattr(rg, "_sido_short", None)
    if inv is None:
        inv = {v: k for k, v in rg.sido_abbr.items()}
        rg._sido_short = inv
    return inv.get(rid) or rg.name(rid)


def region_label(n: dict, rg: RegionGraph) -> tuple[str, str | None, list[str]]:
    """목록 카드용 (범위, 표시 이름, 시도 ID 목록). 예: (SIDO, "대구·경북", [...]), (NATIONWIDE, "전국", []), (UNKNOWN, None, [])."""
    scope, sidos = notice_region(n, rg)
    if scope == NATIONAL:
        return scope, "전국", []
    if scope == UNKNOWN:
        return scope, None, []
    ids = sorted(sidos)
    return scope, "·".join(short_name(s, rg) for s in ids), ids


# 질문 문장의 시도(챗봇, 2026-12-02 사용자 결정·팀 검토 전). 이름 뒤에는 행정 단위·조사만 올 수 있다
# ("서울대"·"부산대학교"·"대전환"은 시도가 아니다). "경기"는 "경기 침체"처럼 흔한 낱말이라 "경기도"·"경기에서" 등 꼬리가 있을 때만 본다.
_UNIT = "특별자치시|특별자치도|특별시|광역시|도|시"
_TAIL = "에서|에|의|은|는|이|가|지역|권|소재|쪽|으로|로|과|와|만|및|이나|나"
_OLD_NAMES = {"강원도": "REGION:5100000000", "전라북도": "REGION:5200000000", "전라남도": "REGION:1200000000",
              "광주광역시": "REGION:1200000000", "제주도": "REGION:5000000000"}


def _text_patterns(rg: RegionGraph) -> list[tuple[re.Pattern, str]]:
    pats = getattr(rg, "_text_sido_patterns", None)
    if pats is not None:
        return pats
    names: dict[str, str] = {}
    for k, rid in {**rg.legacy_abbr, **rg.sido_abbr}.items():
        for s in sido_of(rid, rg):
            names[k] = s
    for rid, n in rg.nodes.items():
        if n.get("level") == "SIDO":
            names[n["name"]] = rid
    names.update(_OLD_NAMES)
    pats = []
    centers = []
    for name, rid in sorted(names.items(), key=lambda x: -len(x[0])):
        tail = rf"(?:{_UNIT})(?:{_TAIL})?|(?:{_TAIL})" if name == "경기" else rf"(?:{_UNIT})?(?:{_TAIL})?"
        pats.append((re.compile(rf"(?<![가-힣]){re.escape(name)}(?:{tail})(?![가-힣])"), rid))
        centers.append((re.compile(rf"(?<![가-힣]){re.escape(name)}(?:{_UNIT})?창조경제혁신센터"), rid))
    rg._text_sido_patterns = pats
    rg._center_sido_patterns = centers
    return pats


def _title_sidos(title: str | None, rg: RegionGraph) -> set[str]:
    """공고 제목의 시도. 지역명 낱말에 더해 "대전창조경제혁신센터"처럼 시도별 창조경제혁신센터 이름도 그 시도로 본다
    (테크노파크·진흥원은 전국 대상 사업도 많아 넣지 않는다, 2026-12-02)."""
    out = sidos_in_text(title, rg)
    _text_patterns(rg)
    for pat, rid in rg._center_sido_patterns:
        if pat.search(title or ""):
            out.add(rid)
    return out


def sidos_in_text(text: str | None, rg: RegionGraph) -> set[str]:
    """문장에 나온 시도 ID 집합("서울에서 …" → {서울}). "전국"은 넣지 않는다. 판정·거르기에 쓸지는 부르는 쪽이 정한다."""
    out: set[str] = set()
    for pat, rid in _text_patterns(rg):
        if pat.search(text or ""):
            out.add(rid)
    return out


# 지역이 '누가 신청하나'가 아니라 '어디서 하는 사업이냐'인 공고(2026-12-17 사용자 결정·팀 검토 전, 384건 대조에서 틀린 유형):
# 그 지역으로 손님을 데려오는 전국 여행사 지원, 다른 지역 기업도 들어올 수 있는 시설 입주 모집. 빼거나 미충족으로 두지 않고 '⚠ 지역 확인'.
# 제목에 도내·관내 등이 있으면(예: "도내 여행사 대상") 그 지역 업체 한정이라 예외가 아니다
VENUE_TITLE_RE = re.compile(r"관광객\s?유치|단체\s?관광|숙박\s?관광|여행사|입주\s?(기업|자|업체)\s?(모집|선정)")
LOCAL_TITLE_RE = re.compile(r"도내|관내|시내|군내|구내")


def is_venue_notice(n: dict) -> bool:
    title = n.get("title") or ""
    return bool(VENUE_TITLE_RE.search(title)) and not LOCAL_TITLE_RE.search(title)


class RegionFacts(NamedTuple):
    """공고 하나의 지역 정보. 사용자와 상관없는 값이라 공고마다 한 번만 계산해 질문마다 다시 쓴다(Engine.region_facts)."""
    scope: str
    sidos: frozenset[str]
    venue: bool
    maybe: frozenset[str]  # maybe_regional_sidos

    def is_other(self, user_sidos: set[str]) -> bool:
        """사용자 시도와 겹치지 않는 특정 시도 공고(is_other_region)."""
        return bool(user_sidos) and self.scope == SIDO and not (self.sidos & user_sidos) and not self.venue

    def is_maybe_other(self, user_sidos: set[str]) -> bool:
        """다른 지역 사업일 수 있는 공고(is_maybe_other_region)."""
        return bool(user_sidos) and bool(self.maybe) and not (self.maybe & user_sidos)

    def is_local(self, user_sidos: set[str]) -> bool:
        """사용자 시도 전용 공고."""
        return self.scope == SIDO and bool(self.sidos & user_sidos)


def region_facts(n: dict, rg: RegionGraph) -> RegionFacts:
    scope, sidos = notice_region(n, rg)
    return RegionFacts(scope, frozenset(sidos), is_venue_notice(n), frozenset(maybe_regional_sidos(n, rg)))


def is_other_region(n: dict, user_sidos: set[str], rg: RegionGraph) -> bool:
    """사용자 시도와 겹치지 않는 특정 시도 공고면 True. 사용자 시도를 모르면 늘 False(거르지 않음).
    사업 장소만 그 지역인 공고(is_venue_notice)는 False이고 is_maybe_other_region으로 표시한다."""
    if not user_sidos:
        return False
    scope, sidos = notice_region(n, rg)
    return RegionFacts(scope, frozenset(sidos), is_venue_notice(n), frozenset()).is_other(user_sidos)


def maybe_regional_sidos(n: dict, rg: RegionGraph) -> set[str]:
    """전 시도 태그(전국으로 보는) 공고 중 '그 지역 사업일 수 있는' 공고의 시도. 아니면 빈 집합.

    조건: 기업마당이 16개 시도를 모두 태그했고(ALL_SIDO_TAGGED), 제목에 시도 이름이 있고, 주관 기관 시도가 있으면 제목 시도가
    그 안에 든다(예: "청년창업가 정주여건 지원(대구 AI 활용 …)", 주관 대구). 주관 기관 시도를 모르면(중기부 등 중앙부처) 제목 시도만
    본다(예: "2026년 전남 창업BuS 프로그램", 2026-12-02 넓힘). 제목 지역명이 '누가 신청하나'가 아니라 '어디서 하는 사업이냐'일
    수 있어(제주 로케이션 영상 지원 등) 빼지 않고 뒤로 보내며 표시만 한다. 사용자 결정(2026-12-02, 팀 검토 전).

    K-Startup은 지원 지역이 "전국"인 공고(전국으로 보는 것)에서 제목 시도만 본다(예: "대전 팁스타운 …", 2026-12-02 넓힘).
    주관 기관 이름은 보지 않는다(서울과학기술대학교·서울올림픽기념국민체육진흥공단처럼 전국 대상 기관이 많다)."""
    scope, sidos = notice_region(n, rg)
    if scope == SIDO and is_venue_notice(n):  # 사업 장소만 그 지역(관광 유치·시설 입주 모집)
        return sidos
    if scope != NATIONAL:
        return set()
    ids = list(n.get("region_concept_ids") or [])
    if str(n.get("notice_id", "")).startswith("KSTARTUP:") or n.get("source") == "KSTARTUP":
        return _title_sidos(n.get("title"), rg) if NATIONWIDE in ids else set()
    if n.get("region_scope_hint") != "ALL_SIDO_TAGGED" or NATIONWIDE in ids:
        return set()
    org: set[str] = set()
    for rid in ids:
        org |= sido_of(rid, rg)
    in_title = _title_sidos(n.get("title"), rg)
    if not in_title:
        return set()
    return in_title if (not org or in_title <= org) else set()


def is_maybe_other_region(n: dict, user_sidos: set[str], rg: RegionGraph) -> bool:
    """사용자 시도와 다른 '지역 사업일 수 있는' 전 시도 태그 공고면 True(뒤로 보내고 표시). 사용자 시도를 모르면 False."""
    return bool(user_sidos) and region_facts(n, rg).is_maybe_other(user_sidos)
