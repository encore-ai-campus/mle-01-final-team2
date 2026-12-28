"""같은 업종·지역 기업이 볼 만한 모집 중 공고 모아 보기(2026-12-27). 분야별 개수와 마감 임박 공고.

우리에게는 다른 기업의 신청·선정 자료가 없다. 그래서 '동종 업계 기업이 얼마나 선정됐는지'는 보여 주지 않고, 공고 데이터만 센다.
업종은 공고 제목과 포털이 적은 대상(예: 제조업)에 업종 이름이 있을 때만 센다. 자격 글은 '○○업 제외'처럼 반대 뜻으로도 쓰여 보지 않는다.
제목에 업종 이름이 없는 공고는 업종을 가리지 않는다는 뜻이 아니라 '적혀 있지 않다'는 뜻이다(원문 확인).
"""
from __future__ import annotations

from collections import Counter

from tools.graphrag.industries import INDUSTRIES

SOON_DAYS, SOON_LIMIT = 14, 5


def matches(n: dict, industry: str) -> bool:
    return bool(INDUSTRIES[industry][1].search(f"{n.get('title') or ''} {n.get('target') or ''}"))


def board(rows: list[dict], industry: str | None, d_day) -> dict:
    """rows: 지역까지 거른 모집 중 공고. d_day(마감일) → 남은 날."""
    named = [n for n in rows if matches(n, industry)] if industry else []
    all_by, named_by = (Counter(n.get("category") or "분야 모름" for n in ns) for ns in (rows, named))
    pool = named if industry else rows
    soon = sorted((n for n in pool if (d := d_day(n.get("deadline"))) is not None and 0 <= d <= SOON_DAYS),
                  key=lambda n: (n["deadline"], n["notice_id"]))
    order = sorted(all_by, key=lambda c: (-named_by[c], -all_by[c], c))
    return {"total": len(rows), "industry_total": len(named) if industry else None, "soon_total": len(soon), "soon": soon[:SOON_LIMIT],
            "categories": [{"name": c, "total": all_by[c], "industry_total": named_by[c] if industry else None} for c in order]}
