"""같은 공고가 같은 포털에 두 번 등록된 경우 찾기(2026-12-03, 사용자 결정·팀 검토 전).

기업마당은 같은 기관이 같은 공고를 다른 ID로 다시 올리기도 한다(예: '청년일자리도약장려금' 2건, 제목 띄어쓰기만 다름).
그대로 두면 목록·추천에 같은 공고가 두 번 나온다. 지우지 않고, 모집 중 목록에서만 최신 ID 하나를 남긴다(상세 ID로는 둘 다 열린다).

같은 공고로 보는 조건(모두 맞아야 한다): 같은 포털, 같은 공고 기관(비교 키), 같은 마감일(없으면 둘 다 없음),
제목에서 공백·문장부호·괄호 기호만 뺀 글자가 같다. 숫자 사이의 기호는 유지한다(1·2차와 12차는 다르다).
연도·회차·재공고 표시는 지우지 않으며, 기관 이름이 없으면 같은 기관임을 확인할 수 없어 묶지 않는다.
포털이 다른 같은 공고(기업마당·K-Startup)는 공고 기관이 다르게 적히는 일이 많아 여기서 묶지 않는다.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable

_TITLE_DROP = re.compile(r"[\s\[\]()「」『』<>〈〉《》'\"“”‘’·ㆍ,.\-_:;~!?/]+")


def title_key(title: str | None) -> str:
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", title or "")).lower()

    def drop(match: re.Match) -> str:
        left = text[match.start() - 1:match.start()] if match.start() else ""
        right = text[match.end():match.end() + 1]
        # 숫자를 이어 붙이면 회차·기간·금액의 뜻이 바뀔 수 있다. 특정 제목 대신 모든 숫자 경계에 적용한다.
        return match.group() if left.isdecimal() and right.isdecimal() else ""

    return _TITLE_DROP.sub(drop, text)


def _id_order(nid: str) -> tuple[int, str]:
    m = re.search(r"(\d+)$", nid)
    return (int(m.group(1)) if m else -1, nid)


def duplicate_of(notices: Iterable[dict], is_open: Callable[[dict], bool], org_key: Callable[[str], str]) -> dict[str, str]:
    """모집 중 공고 중 같은 공고의 다른 ID → 남길 ID(검수 요건이 있는 것, 그다음 숫자가 가장 큰 것 = 가장 늦게 올린 것)."""
    groups: dict[tuple, list[dict]] = {}
    for n in notices:
        if not is_open(n):
            continue
        t = title_key(n.get("title"))
        org = org_key(n.get("org") or "")
        if not t or not org:
            continue
        k = (n.get("source"), org, n.get("deadline"), t)
        groups.setdefault(k, []).append(n)
    out: dict[str, str] = {}
    for ns in groups.values():
        if len(ns) > 1:  # 사람이 검수한 요건이 붙은 공고를 먼저, 그다음 늦게 올린 것
            keep = max(ns, key=lambda n: (bool(n.get("gold_requirements")), _id_order(n["notice_id"])))["notice_id"]
            out.update({n["notice_id"]: keep for n in ns if n["notice_id"] != keep})
    return out
