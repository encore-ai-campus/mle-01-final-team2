"""공고에 적힌 업종 이름. 공고 모아 보기(api/services/industry_board.py)와 챗봇 추천 순서(engine.query의 fit_first)가 같이 쓴다."""
from __future__ import annotations

import re

# 열쇠 → (화면 이름, 제목에서 찾는 말). '물류비 지원'·'작업환경 개선'·'디자인 지원'처럼 업종이 아닌 말이 많은 낱말은 넣지 않는다
INDUSTRIES: dict[str, tuple[str, re.Pattern]] = {k: (label, re.compile(rx, re.I)) for k, label, rx in (
    ("manufacturing", "제조업", r"(?<!경)제조(?!물)|뿌리\s*(?:기업|산업|기술)|스마트\s*공장|소공인"),
    ("ict", "정보통신·소프트웨어", r"정보통신|소프트웨어|(?<![A-Z])(?:SW|ICT|SaaS)(?![A-Z])|인공지능\s*(?:기업|산업)|AI\s*(?:기업|산업|스타트업)|정보보호|공간정보"),
    ("content", "콘텐츠·게임·영상", r"콘텐츠|게임|영상물|영상\s*(?:산업|기업)|웹툰|애니메이션|출판"),
    ("tourism", "관광·숙박", r"관광|여행사|숙박"),
    ("bio", "바이오·의료", r"바이오|의료기기|치과|제약|헬스케어|의약품"),
    ("food", "농림수산·식품", r"농업|농식품|농산|식품|수산|축산|임업|농가|어업|농기자재|농촌|농자재|푸드"),
    ("restaurant", "음식점·외식", r"음식점|외식|식품접객"),
    ("retail", "도소매·전통시장", r"전통시장|상점가|도소매|유통업|골목상권|골목형상점"),
    ("beauty", "섬유·패션·뷰티", r"섬유|패션|의류|봉제|화장품|뷰티|미용"),
    ("construction", "건설·건축", r"건설|건축"),
    ("energy", "에너지·환경산업", r"에너지(?!\s*바우처)|탄소|녹색|환경산업|순환경제|신재생|수처리|물산업|물기술|폐기물"),
    ("mobility", "자동차·모빌리티", r"자동차|모빌리티|미래차|전기차|친환경차"),
    ("electronics", "반도체·전자", r"반도체|디스플레이|전자부품|전기전자|이차전지|배터리"),
)}

# 업종을 정해 받는 말이 아닌 문장: 빼는 업종, 우대하는 업종, 여러 업종을 예로 든 것
_NOT_LIMIT = re.compile(r"제외|불가|우대|가점|우선|이외|아닌|무관")
_MANY = 3  # 한 문장에 업종이 이만큼 나오면 예시로 든 것으로 본다


def named(text: str | None) -> set[str]:
    return {k for k, (_, rx) in INDUSTRIES.items() if rx.search(text or "")}


def limited_to(title: str | None, conditions: list[str]) -> set[str]:
    """제목이나 확인할 조건 문장에 업종이 정해진 공고면 그 업종들. 추천 순서에만 쓴다(판정에는 쓰지 않는다)."""
    out: set[str] = set()
    for text in (title, *conditions):
        if text and not _NOT_LIMIT.search(text) and len(found := named(text)) < _MANY:
            out |= found
    return out
