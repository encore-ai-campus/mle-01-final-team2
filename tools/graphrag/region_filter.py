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


def is_other_region(n: dict, user_sidos: set[str], rg: RegionGraph) -> bool:
    """사용자 시도와 겹치지 않는 특정 시도 공고면 True. 사용자 시도를 모르면 늘 False(거르지 않음)."""
    if not user_sidos:
        return False
    scope, sidos = notice_region(n, rg)
    return scope == SIDO and not (sidos & user_sidos)
