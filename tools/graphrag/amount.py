"""공고 지원 내용 글에서 '지원 금액(원)'의 가장 큰 값을 어림한다. 목록의 '지원 금액 큰 순' 정렬과 카드 표시에만 쓰고 판정에는 쓰지 않는다.

- 지원 내용(support_text)을 먼저 본다. 없으면 본문(body_text)에서 '지원·최대·한도·이내·보조·융자·지급' 같은 낱말이 있는 줄만 본다
  (support_text가 있는 모집 중 공고는 1% 남짓이라, 본문 줄까지 보면 모집 중 공고의 약 3분의 1에서 금액을 읽는다. 2026-12-14 측정).
- 한 줄에 매출·자본금·자부담·수수료·보험료·참가비·납부 같은 낱말이 있으면 그 줄은 건너뛴다(지원받는 돈이 아니다).
- '1일 30만원 이내'·'1박 10만원'처럼 하루치 한도는 전체 지원 금액이 아니라 읽지 않는다(2026-12-24: 숙박비 한도가 최대 금액으로 보임).
- 단위: 원·만원·백만원·천만원·억원, '1억 5천만원'·'1.5억원'·'3,000만원' 꼴. 펀드·총 예산 줄은 건너뛰고 100억원 이상은 총액으로 보고 버린다.
"""
from __future__ import annotations

import re

_UNIT = {"천": 1_000, "만": 10_000, "백만": 1_000_000, "천만": 10_000_000}
_NUM = r"\d[\d,]*(?:\.\d+)?"
# 'N억 M천만원' / 'N억원' / 'N만원' / 'N원'
_AMOUNT = re.compile(rf"({_NUM})\s*억(?:\s*({_NUM})\s*(천만|백만|만|천)?)?\s*원|({_NUM})\s*(천만|백만|만|천)?\s*원")
_SKIP = re.compile(r"자본금|자부담|환수|과태료|벌금|이하인|미만인|이상인"
                   r"|펀드|조성|운용|누적|총\s*사업비|총\s*예산|예산|사업\s*규모|투자\s*유치|기업\s*가치")
# 지원해 주는 비용 항목이기도 한 말(2026-12-14 표본 점검: '카드수수료 지원(최대 40만원)'을 통째로 놓쳤다).
# 이런 줄은 '지원·지급'이 있고, 금액 바로 앞뒤에 상한 표현이 붙은 값만 읽는다('매출액 50억원 이하'는 안 읽는다)
_SOFT = re.compile(r"매출|부담금|수수료|보험료|참가비|납부")
_SOFT_OK = re.compile(r"지원|지급")
_CAP_BEFORE = re.compile(r"(?:최대|한도|업체당|기업당|개사당|인당|연간|월)\s*$")
_CAP_AFTER = re.compile(r"^\s*(?:한도|이내|범위|까지)")
_MAX = 10**10  # 100억원 이상은 기업 한 곳이 받는 돈이 아니라 사업 총액·펀드 규모일 때가 많다


def _f(s: str) -> float:
    return float(s.replace(",", ""))


# 숫자가 붙은 날짜('1월 1일')는 하루치가 아니다. 앞에 월·일 숫자가 없을 때만 본다
_PER_DAY = re.compile(r"(?:(?<![\d월.])(?<!월\s)1\s*[일박]\s*(?:당)?|하루|일당)\s*(?:최대|한도)?\s*$")
_PER_DAY_AFTER = re.compile(r"^\s*(?:/|씩\s*)\s*(?:1\s*)?[일박](?![가-힣])")
_PER_MONTH = re.compile(r"(?<!개)월\s*$")
_MONTHS = re.compile(r"(\d+)\s*개월|(\d+)\s*년\s*간")


def _months(line: str) -> int:
    """같은 줄에 적힌 지원 기간(개월). '12개월'·'1년간'. 없으면 0(월 금액을 곱하지 않는다)."""
    m = _MONTHS.search(line)
    if not m:
        return 0
    return int(m.group(1)) if m.group(1) else int(m.group(2)) * 12


def _is_daily(line: str, m: re.Match) -> bool:
    """줄에서 찾은 금액이 하루(1박)치인가."""
    return bool(_PER_DAY.search(line[max(0, m.start() - 14):m.start()]) or _PER_DAY_AFTER.search(line[m.end():m.end() + 6]))


def parse_max_won(text: str | None) -> int | None:
    """글에서 지원받는 금액으로 보이는 가장 큰 값(원). 못 찾으면 None."""
    if not text:
        return None
    best = 0
    for line in re.split(r"[\n\r]+|(?<=[.。])\s", text):
        if _SKIP.search(line):
            continue
        soft = bool(_SOFT.search(line))
        if soft and not _SOFT_OK.search(line):
            continue
        after = line.rsplit("→", 1)[1] if "→" in line else ""
        if _AMOUNT.search(after):  # '1억원 이내→1천만원 이내로 변경': 바뀐 뒤 값만 본다(2026-12-14 표본 점검)
            line = after
        # '1일 12만원(국고 6만원) 이내': 하루치가 적힌 줄의 다른 금액도 그 내역일 수 있어, 상한 표현이 붙은 값만 읽는다
        soft = soft or any(_is_daily(line, m) for m in _AMOUNT.finditer(line))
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
            if soft and not (_CAP_BEFORE.search(line[max(0, m.start() - 8):m.start()]) or _CAP_AFTER.search(line[m.end():m.end() + 4])):
                continue
            if _is_daily(line, m):
                continue
            if _PER_MONTH.search(line[max(0, m.start() - 4):m.start()]):  # '월 60만원 x 12개월' → 12개월 치
                v *= _months(line[m.end():]) or _months(line[:m.start()]) or 1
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
