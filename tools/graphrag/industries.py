"""공고에 적힌 업종 이름. 공고 모아 보기(api/services/industry_board.py), 챗봇 추천 순서(engine.query의 fit_first), 자동 판정(tools/auto_table.py의 업종 모름)이 같이 쓴다."""
from __future__ import annotations

import os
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


# 조건 문구가 업종을 정한 것인지(판정용). 위 이름이 없어도 '~업을 영위하는', '표준산업분류', '주력산업'처럼 업종을 가리키면 업종 조건이다
_KIND = re.compile(r"(?<!기)(?<!사)업(?:종)?\s*(?:을|를)?\s*(?:주된\s*사업으로\s*)?(?:영위|종사|경영)|(?:표준\s*)?산업\s*분류|KSIC|(?:주력|전략|주요|대상|해당|특화)\s*(?:산업|업종)|(?:산업|업종)\s*(?:에\s*해당|분야|관련|영위)", re.I)
_NOT_KIND = re.compile(r"제외|불가|우대|가점|우선|이외|아닌|무관|(?:전|全|모든)\s*(?:업종|분야)|업종별|동일\s*업종|업종\s*(?:제한\s*없|전환|변경)|에너지\s*(?:사용량|법)|녹색(?:채권|분류)|물품\s*및\s*소프트웨어")
# 한국표준산업분류 대분류 글자와 중분류 앞자리. 사용자가 넣은 업종 코드가 문구의 업종에 드는지만 본다
_KSIC = {"manufacturing": ("C", range(10, 35)), "ict": ("J", range(58, 64)), "construction": ("F", range(41, 43)),
         "retail": ("G", range(45, 48)), "restaurant": ("I", range(56, 57)), "food": ("A", [*range(1, 4), 10, 11])}

_MAKER_ALONE = re.compile(r"(?:^|[,·ㆍ/('‘“\"]|또는|및|이나)\s*제조업")


def required(quote: str | None) -> bool:
    """자격 조건 문구가 특정 업종의 기업만 받는다는 말인가. 서버 .env에 INDUSTRY_UNKNOWN=basic이면 늘 아니라고 한다(2026-12-28 전의 판정)."""
    if os.environ.get("INDUSTRY_UNKNOWN", "").strip().lower() == "basic":
        return False
    text = quote or ""
    return not _NOT_KIND.search(text) and bool(named(text) or _KIND.search(text))


def fits(code: str | None, sectors: list[str] | None, quote: str) -> bool:
    """입력한 업종 코드나 업종 이름이 문구의 업종에 드는 것이 분명한가. 분명하지 않으면 False(확인 필요)."""
    asked = _asked(quote)
    if named(" ".join(sectors or [])) & asked:
        return True
    m = re.match(r"\s*([A-Ua-u])?\s*(\d{2})?", str(code or ""))
    letter, two = (m[1] or "").upper(), int(m[2]) if m[2] else None
    return any(two in codes if two is not None else letter == big and key != "food"
               for key in asked if key in _KSIC for big, codes in [_KSIC[key]])


def _asked(quote: str) -> set[str]:
    """문구가 요구하는 업종. '식품 제조기업'의 제조는 식품을 꾸미는 말이라 제조업만 고른 회사에 맞지 않는다. '제조업, 건설업'처럼 나란히 적은 제조업은 센다."""
    found = named(quote)
    return found if len(found) == 1 or _MAKER_ALONE.search(quote) else found - {"manufacturing"}


def named(text: str | None) -> set[str]:
    return {k for k, (_, rx) in INDUSTRIES.items() if rx.search(text or "")}


def limited_to(title: str | None, conditions: list[str]) -> set[str]:
    """제목이나 확인할 조건 문장에 업종이 정해진 공고면 그 업종들. 추천 순서에만 쓴다(판정에는 쓰지 않는다)."""
    out: set[str] = set()
    for text in (title, *conditions):
        if text and not _NOT_LIMIT.search(text) and len(found := named(text)) < _MANY:
            out |= found
    return out
