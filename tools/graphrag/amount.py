"""공고 지원 내용 글에서 '지원 금액(원)'의 가장 큰 값을 어림한다. 목록의 '지원 금액 큰 순' 정렬과 카드 표시에만 쓰고 판정에는 쓰지 않는다.

- 지원 내용(support_text)을 먼저 본다. 없으면 본문(body_text)에서 '지원·최대·한도·이내·보조·융자·지급' 같은 낱말이 있는 줄만 본다
  (support_text가 있는 모집 중 공고는 1% 남짓이라, 본문 줄까지 보면 모집 중 공고의 약 3분의 1에서 금액을 읽는다. 2026-12-14 측정).
- 한 줄에 매출·자본금·자부담·수수료·보험료·참가비·납부 같은 낱말이 있으면 그 줄은 건너뛴다(지원받는 돈이 아니다).
- 단위: 원·만원·백만원·천만원·억원, '1억 5천만원'·'1.5억원'·'3,000만원' 꼴. 펀드·총 예산 줄은 건너뛰고 100억원 이상은 총액으로 보고 버린다.
"""
from __future__ import annotations

import re

_UNIT = {"천": 1_000, "만": 10_000, "백만": 1_000_000, "천만": 10_000_000}
_NUM = r"\d[\d,]*(?:\.\d+)?"
# 'N억 M천만원' / 'N억원' / 'N만원' / 'N원'
_AMOUNT = re.compile(rf"({_NUM})\s*억(?:\s*({_NUM})\s*(천만|백만|만|천)?)?\s*원|({_NUM})\s*(천만|백만|만|천)?\s*원")
_SKIP = re.compile(r"매출|자본금|자부담|부담금|수수료|보험료|참가비|납부|환수|과태료|벌금|이하인|미만인|이상인"
                   r"|펀드|조성|운용|누적|총\s*사업비|총\s*예산|예산|사업\s*규모|투자\s*유치|기업\s*가치")
_MAX = 10**10  # 100억원 이상은 기업 한 곳이 받는 돈이 아니라 사업 총액·펀드 규모일 때가 많다


def _f(s: str) -> float:
    return float(s.replace(",", ""))


def parse_max_won(text: str | None) -> int | None:
    """글에서 지원받는 금액으로 보이는 가장 큰 값(원). 못 찾으면 None."""
    if not text:
        return None
    best = 0
    for line in re.split(r"[\n\r]+|(?<=[.。])\s", text):
        if _SKIP.search(line):
            continue
        for m in _AMOUNT.finditer(line):
            try:
                if m.group(1):  # 억 단위
                    v = _f(m.group(1)) * 100_000_000
                    if m.group(2):
                        v += _f(m.group(2)) * _UNIT.get(m.group(3) or "", 1)
                else:
                    v = _f(m.group(4)) * _UNIT.get(m.group(5) or "", 1)
            except ValueError:
                continue
            if 10_000 <= v < _MAX:  # 1만원 아래는 금액 표기가 아니거나 의미가 없다
                best = max(best, int(v))
    return best or None


_SUPPORT_LINE = re.compile(r"지원|최대|한도|이내|보조|융자|지급|사업비|바우처|상금|포상")


def support_amount(support_text: str | None, body_text: str | None = None) -> int | None:
    """지원 내용 글에서 먼저 찾고, 없으면 본문 중 지원 금액을 말하는 줄에서 찾는다."""
    v = parse_max_won(support_text)
    if v or not body_text:
        return v
    return parse_max_won("\n".join(x for x in re.split(r"[\n\r]+", body_text) if _SUPPORT_LINE.search(x)))
