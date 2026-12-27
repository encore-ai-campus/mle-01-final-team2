"""같은 업종·지역 기업이 볼 만한 모집 중 공고 모아 보기(2026-12-27). 분야별 개수와 마감 임박 공고.

우리에게는 다른 기업의 신청·선정 자료가 없다. 그래서 '동종 업계 기업이 얼마나 선정됐는지'는 보여 주지 않고, 공고 데이터만 센다.
업종은 공고 제목과 포털이 적은 대상(예: 제조업)에 업종 이름이 있을 때만 센다. 자격 글은 '○○업 제외'처럼 반대 뜻으로도 쓰여 보지 않는다.
제목에 업종 이름이 없는 공고는 업종을 가리지 않는다는 뜻이 아니라 '적혀 있지 않다'는 뜻이다(원문 확인).
"""
from __future__ import annotations

import re
from collections import Counter

SOON_DAYS, SOON_LIMIT = 14, 5
# 열쇠 → (화면 이름, 제목에서 찾는 말). '물류비 지원'·'작업환경 개선'·'디자인 지원'처럼 업종이 아닌 말이 많은 낱말은 넣지 않는다
INDUSTRIES: dict[str, tuple[str, re.Pattern]] = {k: (label, re.compile(rx, re.I)) for k, label, rx in (
    ("manufacturing", "제조업", r"(?<!경)제조(?!물)|뿌리\s*(?:기업|산업|기술)|스마트\s*공장|소공인"),
    ("ict", "정보통신·소프트웨어", r"정보통신|소프트웨어|(?<![A-Z])(?:SW|ICT|SaaS)(?![A-Z])|인공지능\s*(?:기업|산업)|AI\s*(?:기업|산업|스타트업)|정보보호"),
    ("content", "콘텐츠·게임·영상", r"콘텐츠|게임|영상물|영상\s*(?:산업|기업)|웹툰|애니메이션|출판"),
    ("tourism", "관광·숙박", r"관광|여행사|숙박"),
    ("bio", "바이오·의료", r"바이오|의료기기|제약|헬스케어|의약품"),
    ("food", "농림수산·식품", r"농업|농식품|농산|식품|수산|축산|임업|농가|어업"),
    ("restaurant", "음식점·외식", r"음식점|외식|식품접객"),
    ("retail", "도소매·전통시장", r"전통시장|상점가|도소매|유통업|골목상권|골목형상점"),
    ("beauty", "섬유·패션·뷰티", r"섬유|패션|의류|봉제|화장품|뷰티|미용"),
    ("construction", "건설·건축", r"건설|건축"),
    ("energy", "에너지·환경산업", r"에너지(?!\s*바우처)|탄소|녹색|환경산업|순환경제|신재생"),
    ("mobility", "자동차·모빌리티", r"자동차|모빌리티|미래차"),
    ("electronics", "반도체·전자", r"반도체|디스플레이|전자부품|전기전자|이차전지|배터리"),
)}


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
