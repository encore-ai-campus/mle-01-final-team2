"""챗봇 질문에 적힌 마감 시기·지원 금액 조건 읽기(2026-12-28).

"이번 주에 마감하는 창업 공고", "1억 넘게 지원해주는 공고"의 시기·금액은 글로 찾을 말이 아니라 공고 값으로 거를 조건이다.
검색어에 남아 있으면 '맞는 공고 없음'(no_match.py)으로 잘못 끝나고, 찾더라도 조건에 안 맞는 공고가 섞인다.
시기는 '마감·끝나'가 가까이 있거나 '이번 달까지 신청'처럼 말할 때만, 금액은 지원받는 돈의 하한을 말할 때만 읽는다.
매출·투자·자부담 금액, '빼고·아닌' 같은 말, 이미 지난 마감, 애매한 말은 읽지 않는다(그대로 검색어로 둔다).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

_N = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "열흘": 10, "보름": 15, "며칠": 7, "일주일": 7, "한": 1, "두": 2, "세": 3, "석": 3, "네": 4}
_SPAN = r"(?:(?<!\d)(?P<n>\d{1,3}|한|두|세|석|네)\s*(?P<u>일|주일|주|개월|달)|(?P<w>하루|이틀|사흘|나흘|열흘|보름|며칠|일주일))"
_END = r"(?:마감|끝나|종료)"
_NEAR = r"[^.?!,\n]{0,10}"
_LEFT = re.compile(rf"{_SPAN}\s*(?:쯤|정도)?\s*(?P<less>도\s*(?:채\s*)?안|미만|이내로?|안으로)?\s*(?P<more>이상|넘게|넘는)?\s*남[은았]")
_WITHIN = re.compile(rf"{_SPAN}\s*(?:안에|안으로|이내에?|내에?)(?![가-힣])")
_TAIL = r"(?:\s*(?:말|안|중))?(?P<until>까지)?(?:에|인|으로|이|야)?(?![가-힣])"
_PERIOD = re.compile(r"(?<![가-힣])(?P<p>오늘|내일|이번\s*주|다음\s*주|이번\s*달|이달|다음\s*달|담달|올해|연말)" + _TAIL)
_DATE = re.compile(r"(?<!\d)(?:(?P<y>20\d\d|내|올)\s*(?:년|해)\s*)?(?P<m>1[0-2]|0?[1-9])\s*월(?:\s*(?P<d>[0-3]?\d)\s*일)?" + _TAIL)
_SOON = re.compile(r"마감\s*(?:이\s*)?임박(?:한)?|곧\s*마감(?:되는|하는|인)?|(?:며칠|얼마)\s*안\s*남은")  # 화면의 '마감 임박'과 같이 7일
_APPLY = re.compile(r"\s*(?:신청|접수|모집|지원)")
_MONEY = r"(?P<a>\d[\d,]{0,11}(?:\.\d+)?)\s*(?P<u>억|천만|백만|만)(?:\s*(?P<b>\d{1,4})\s*(?P<v>천만|천|백만|만))?\s*원?"
_WON = re.compile(_MONEY + r"\s*(?:을|를|은|는)?\s*(?:(?P<over>넘게|넘는|초과(?:하는)?)|이상(?:인|으로|의|이면|이어야|이고|은)?)(?![가-힣])")
_AT_LEAST = re.compile(r"(?:최소|적어도|못해도)\s*" + _MONEY + r"(?P<over>(?!))?(?:\s*짜리)?(?:로)?(?![가-힣])")
_UNIT = {"억": 10**8, "천만": 10**7, "천": 10**7, "백만": 10**6, "만": 10**4}  # '1억 5천'의 천은 천만
# 지원받는 돈이 아닌 금액, 하한과 상한을 같이 말한 금액
_NOT_SUPPORT = re.compile(r"매출|자본|자부담|부담금|연봉|월세|임대료|보증금|투자|받은|받아야|있어야|필요|수출액|실적|이하|미만")
_NEGATED = re.compile(r"빼고|빼\s*줘|제외|말고|아닌|않는|안\s*하는")
_PAST = re.compile(r"마감\s*(?:된|됐|되었|했|한\s*공고|지난)|지난\s*공고")
_BIG = re.compile(r"(?:금액|지원액|지원금)\S*\s*(?:이\s*)?(?:제일|가장)?\s*(?:큰|많은|높은)\s*(?:순\S*|(?:사업|공고|거|것)?\s*부터)?|많이\s*주는")


def won_text(won: int) -> str:
    """150000000 → '1억 5,000만원'. 만원 아래는 버린다."""
    eok, man = divmod(int(won) // 10**4, 10**4)
    return " ".join(x for x in (f"{eok}억" if eok else "", f"{man:,}만" if man else "") if x) + "원"


@dataclass(frozen=True)
class Limits:
    text: str                      # 조건 말을 뺀 질문(검색에 쓴다)
    due_from: date | None = None
    due_to: date | None = None
    min_won: int | None = None
    over: bool = False             # '넘게'(딱 그 금액은 빼고)
    by_amount: bool = False        # 금액 큰 순으로 보여 달라는 말

    def __bool__(self) -> bool:
        return bool(self.due_from or self.due_to or self.min_won)

    def ok(self, notice: dict) -> bool:
        """마감일·금액을 모르는 공고는 조건에 맞는다고 할 수 없어 뺀다. '며칠 이상 남은'만 마감일이 없는 상시 공고를 남긴다."""
        d = str(notice.get("deadline") or "")[:10]
        if self.due_to and not (d and d <= self.due_to.isoformat()):
            return False
        if self.due_from and d and d < self.due_from.isoformat():
            return False
        won = notice.get("support_amount_max") or 0
        return not self.min_won or (won > self.min_won if self.over else won >= self.min_won)

    @property
    def label(self) -> str:

        def day(x: date) -> str:
            return f"{x.year}년 {x.month}월 {x.day}일"

        out = []
        if self.due_from and self.due_to:
            out.append(f"마감일이 {day(self.due_from)}~{day(self.due_to)}인 공고")
        elif self.due_to:
            out.append(f"마감일이 {day(self.due_to)}까지인 공고")
        elif self.due_from:
            out.append(f"{day(self.due_from)} 이후에도 신청을 받는 공고")
        if self.min_won:
            out.append(f"공고에 적힌 최대 지원 금액이 {won_text(self.min_won)}{'을 넘는' if self.over else ' 이상인'} 공고")
        return ", ".join(out)

    def values(self, notice: dict) -> dict[str, str]:
        """질문이 마감·금액을 말했을 때 설명 모델에 넘길 그 공고의 값. 묻지 않은 값과 모르는 값은 넣지 않는다."""
        won, due = notice.get("support_amount_max") or 0, str(notice.get("deadline") or "")[:10]
        out = {"최대 지원 금액": won_text(won)} if (self.min_won or self.by_amount) and won >= 10**4 else {}
        return {**out, "마감일": due} if (self.due_from or self.due_to) and due else out

    @property
    def note(self) -> str:
        """답 첫머리에 적는 말. 값을 모르는 공고를 뺀 것도 알린다. 조건이 없으면 빈 글."""
        if not self:
            return ""
        gone = "·".join(x for x in ("마감일" if self.due_to else "", "지원 금액" if self.min_won else "") if x)
        loan = " 금액은 융자·보증 한도일 수도 있습니다." if self.min_won else ""  # 1억 이상 공고의 상당수가 융자다
        return f"{self.label}만 골랐습니다." + (f" {gone}을 읽지 못한 공고는 뺐으니 원문도 확인해 주세요." if gone else "") + loan


def _days(m: re.Match) -> int:
    if m["w"]:
        return _N[m["w"]]
    n = int(m["n"]) if m["n"].isdigit() else _N[m["n"]]
    return n * {"일": 1, "주": 7, "주일": 7, "개월": 30, "달": 30}[m["u"]]


def _month_end(y: int, m: int) -> date:
    return (date(y + m // 12, m % 12 + 1, 1)) - timedelta(days=1)


def _period(p: str, until: bool, today: date) -> tuple[date, date]:
    p, monday = re.sub(r"\s", "", p), today - timedelta(days=today.weekday())
    nm = (today.year + today.month // 12, today.month % 12 + 1)
    a, b = {"오늘": (today, today), "내일": (today + timedelta(1),) * 2, "이번주": (today, monday + timedelta(6)),
            "다음주": (monday + timedelta(7), monday + timedelta(13)), "이번달": (today, _month_end(today.year, today.month)),
            "이달": (today, _month_end(today.year, today.month)), "다음달": (date(*nm, 1), _month_end(*nm)), "담달": (date(*nm, 1), _month_end(*nm)),
            "올해": (today, date(today.year, 12, 31)), "연말": (today, date(today.year, 12, 31))}[p]
    return (today if until else a), b


def _date(m: re.Match, today: date) -> tuple[date | None, date | None]:
    """'3월', '2027년 12월', '2월 28일'. 해를 말하지 않았으면 다가오는 날로 본다. 없는 날짜나 지난 날은 읽지 않는다."""
    mon, day = int(m["m"]), int(m["d"]) if m["d"] else None
    year = {"내": today.year + 1, "올": today.year, None: today.year + (mon < today.month)}.get(m["y"]) or int(m["y"])
    try:
        a, b = (date(year, mon, day),) * 2 if day else (date(year, mon, 1), _month_end(year, mon))
    except ValueError:
        return None, None
    if b < today:
        return None, None
    return (today if m["until"] else max(today, a)), b


def parse(question: str, today: date) -> Limits:
    q, lo, hi, won, over = question or "", None, None, None, False
    if _NEGATED.search(q):
        return Limits(q)

    def ends(m: re.Match) -> bool:
        """마감·끝나는 때를 말하나. '이번 달까지 신청'은 되고 '창업 3개월 이내 신청', '이번 주 접수 시작'은 아니다."""
        near = re.search(_END + _NEAR + r"$", q[:m.start()]) or re.match(_NEAR + _END, q[m.end():])
        return bool(near or (m.groupdict().get("until") and _APPLY.match(q[m.end():])) or re.search(r"(?:신청|접수)[은이]?\s*$", q[:m.start()]) and m.groupdict().get("until"))

    cut: list[tuple[int, int]] = []
    if not _PAST.search(q):
        if (m := _LEFT.search(q)) and re.search(r"마감|접수|신청|모집|종료", q):
            n = _days(m)
            if m["less"]:
                lo, hi = today, today + timedelta(n)
            elif m["more"]:
                lo = today + timedelta(n)
            else:  # '한 달쯤 남은': 앞뒤로 절반
                lo, hi = today + timedelta(n // 2), today + timedelta(n * 3 // 2)
        elif (m := _WITHIN.search(q)) and ends(m):
            lo, hi = today, today + timedelta(_days(m))
        elif (m := _DATE.search(q)) and ends(m):
            lo, hi = _date(m, today)
        elif (m := _PERIOD.search(q)) and ends(m):
            lo, hi = _period(m["p"], bool(m["until"]), today)
        elif (m := _SOON.search(q)) and "마감" in q:
            lo, hi = today, today + timedelta(7)
        if lo or hi:
            cut.append(m.span())
    m = _WON.search(q) or _AT_LEAST.search(q)
    if m and not _NOT_SUPPORT.search(q[max(0, m.start() - 12):m.start()] + " " + q[m.end():m.end() + 12]):
        won = int(float(m["a"].replace(",", "")) * _UNIT[m["u"]] + (int(m["b"]) * _UNIT[m["v"]] if m["b"] else 0))
        over = bool(m["over"])
        cut.append(m.span())
    big = _BIG.search(q)
    if big:
        cut.append(big.span())
    for a, b in sorted(cut, reverse=True):
        q = q[:a] + " " + q[b:]
    if lo or hi:
        q = re.sub(r"(?:신청|접수|모집)?\s*마감(?:일|까지|이|인|하는|되는)*(?![가-힣])|(?:신청|접수|모집)?\s*끝나는", " ", q)
    if won:
        q = re.sub(r"지원\s*(?:금액|금|액)(?:이|은)?(?![가-힣])", " ", q)
    return Limits(" ".join(q.split()), lo, hi, won, over, bool(big))
