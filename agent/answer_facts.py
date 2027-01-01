"""공고 질의 답변에서 모델에게 맡기지 않는 것(2026-12-27, 팀 검토 전). 모델 호출 없음.

1. 나이·업력 비교: 9B가 "만 35세"를 "만 19~39세"에 들지 않는다고 세 번 모두 답했다. 질문에 적힌 값과 원문의 범위를 코드로 견줘
   프롬프트에 넣고, 답이 그 결과와 반대로 시작하면 계산 결과로 바꾼다. 자격 전체를 판정하지는 않는다(범위 안인지만 말한다).
2. 물은 값이 원문에 있나: 금리를 물었는데 원문에는 보증 수수료만 있는 것처럼, 물은 항목의 말이 넘긴 원문 어디에도 없으면
   그 질문의 답이 될 수 없다. 이런 답은 거절로 바꾼다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .guards import CITATION

_AGE_Q = re.compile(r"(?:만\s*)?(?<!\d)(\d{2})\s*(?:세|살)(?!\s*(?:이상|이하|미만|초과|까지|부터|[~∼～\-]))")
_YEAR_Q = re.compile(r"(?:업력|창업|개업|설립|사업)[^.?!\d]{0,14}(\d{1,2})\s*년\s*(?:된|됐|되었|되|이고|이며|인데|인|이에요|입니다|지났)"
                     r"|(?<!\d)(\d{1,2})\s*년\s*(?:된|됐)\s*(?:회사|기업|업체|법인|사업자|스타트업)")
_TILDE = r"[~∼～\-–]"
_UP, _DOWN = r"이상|초과|부터", r"이하|미만|이내|까지"
_NOT_COND = re.compile(r"제외|불가|우대|가점|가산")
_EXCEPT = re.compile(r"예외|다만|단,|단\s")  # 뜻은 같지만 일부에게만 맞는 조건
_BIZ = re.compile(r"업력|창업|개업|설립|사업\s*개시")


@dataclass(frozen=True)
class RangeFact:
    kind: str       # age | business_age
    value: int
    quote: str      # 원문의 범위 표현 그대로
    inside: bool
    chunk_id: str

    @property
    def line(self) -> str:
        who = f"만 {self.value}세는" if self.kind == "age" else f"업력 {self.value}년은"
        what = "나이" if self.kind == "age" else "업력"
        return f"공고의 {what} 조건 '{self.quote}'에 {who} " + ("들어갑니다." if self.inside else "들어가지 않습니다.")


def user_values(question: str) -> dict[str, int]:
    """질문에 적힌 나이·업력. 같은 종류가 둘 이상이면 누구 값인지 몰라 뺀다."""
    out = {}
    ages = {int(x) for x in _AGE_Q.findall(question or "")}
    years = {int(a or b) for a, b in _YEAR_Q.findall(question or "")}
    if len(ages) == 1:
        out["age"] = ages.pop()
    if len(years) == 1:
        out["business_age"] = years.pop()
    return out


def _ranges(text: str, unit: str):
    """(원문 표현, 아래 값, 아래 포함, 위 값, 위 포함, 시작 위치)."""
    both = re.compile(rf"(?:만\s*)?(?<!\d)(\d{{1,2}})\s*(?:{unit})?\s*(?:({_UP})\s*{_TILDE}?|{_TILDE})\s*(?:만\s*)?(\d{{1,2}})\s*{unit}\s*({_DOWN})?")
    one = re.compile(rf"(?:만\s*)?(?<!\d)(\d{{1,2}})\s*{unit}\s*({_UP}|{_DOWN})")
    used = []
    for m in both.finditer(text):
        lo, hi = int(m[1]), int(m[3])
        if lo < hi:
            used.append(m.span())
            yield m[0].strip(), lo, m[2] != "초과", hi, m[4] != "미만", m.start()
    for m in one.finditer(text):
        if any(a <= m.start() < b for a, b in used):
            continue
        n, up = int(m[1]), re.fullmatch(_UP, m[2])
        yield m[0].strip(), n if up else None, m[2] != "초과", None if up else n, m[2] != "미만", m.start()


def range_facts(question: str, sources: dict[str, str]) -> list[RangeFact]:
    """질문의 나이·업력을 원문(청크 id → 글)의 범위와 견준 결과. 우대·제외 문장의 범위는 뜻이 달라 쓰지 않는다.
    범위마다 결과가 다르면("창업 7년 이내", "신산업 분야 10년 이내 가능") 누구에게 맞는 조건인지 코드로 알 수 없어 그 종류는 아무 말도 하지 않는다."""
    vals, out, seen, results = user_values(question), [], set(), {}
    for kind, v in vals.items():
        unit = "세" if kind == "age" else "년"
        for cid, text in sources.items():
            for line in re.split(r"\n|(?<=다)\.\s", text or ""):
                if _NOT_COND.search(line):
                    continue
                for quote, lo, lo_in, hi, hi_in, at in _ranges(line, unit):
                    around = line[max(0, at - 20): at + len(quote) + 8]
                    if kind == "business_age" and re.search(r"최근|기간|입주|상환|거치|보증", around):
                        continue
                    if kind == "business_age" and v in (lo, hi) and not (v == hi and not hi_in):
                        continue  # 업력 7년과 '7년 이내'는 날짜까지 봐야 안다
                    ok = (lo is None or v > lo or (v == lo and lo_in)) and (hi is None or v < hi or (v == hi and hi_in))
                    results.setdefault(kind, set()).add(ok)
                    if _EXCEPT.search(line) or (kind == "business_age" and not _BIZ.search(around)):
                        continue  # 결과가 갈리는지만 본다
                    if (kind, quote) not in seen:
                        seen.add((kind, quote))
                        out.append(RangeFact(kind, v, quote, ok, cid))
    return [f for f in out if len(results[f.kind]) == 1]


_LEAD = re.compile(r"^\s*(네|예|아니요|아니오)\s*[,.]\s*")
_DENY = re.compile(r"대상이\s*아닙|해당(?:하지|되지)\s*않|(?:들어가|들|속하|포함되)지\s*않|벗어나|넘(?:습|어)|초과|미달|못\s*(?:합|해)|수\s*없|불가")


def fix_range(sentence: str, facts: list[RangeFact]) -> str:
    """나이·업력 비교를 거꾸로 말한 문장을 계산 결과로 바꾼다. 같은 종류의 범위가 모두 같은 결과일 때만 고친다."""
    lead = _LEAD.match(sentence)
    for kind, words in (("age", r"세|나이|연령|청년"), ("business_age", r"업력|창업|년")):
        fs = [f for f in facts if f.kind == kind]
        if not fs or len({f.inside for f in fs}) != 1 or not re.search(words, sentence):
            continue
        nums = set(re.findall(r"\d+", CITATION.sub(" ", sentence)))
        f = next((x for x in fs if set(re.findall(r"\d+", x.quote)) <= nums), None)
        if f is None:
            continue  # 범위를 말하지 않았다. 다른 조건을 이유로 든 문장일 수 있어 두고 본다
        denies = bool(lead and lead[1].startswith("아니")) or bool(_DENY.search(sentence))
        affirms = bool(lead and not lead[1].startswith("아니")) and not _DENY.search(sentence)
        if (f.inside and denies) or (not f.inside and affirms):
            rest = _LEAD.sub("", sentence).strip()
            # 이어서 원문 조건을 옮긴 문장이면 결론만 바꾸고 조건은 남긴다("아니요, 대상은 만 19~39세 저신용 청년입니다")
            keep = lead and not _DENY.search(rest) and not re.search(r"가능|대상에\s*(?:해당|포함)|됩니다", rest)
            return f"{f.line} [{f.chunk_id}]" + (f" {rest}" if keep else "")
    return sentence


# "못 신청해?", "안 돼?"는 "아니요"가 된다는 뜻인지 안 된다는 뜻인지 갈린다
_ASKS_DENIED = re.compile(r"(?:못\s*(?:해|하|받|넣)|안\s*(?:돼|되)|불가)[가-힣]*\s*[?？.!]*\s*$")
_EXCLUDES = re.compile(r"제외|불가|못\s*(?:합|하|해)|수\s*없|대상이\s*아닙|해당(?:하지|되지)\s*않|아닌\s*자|해야\s*(?:합|하)|만\s*(?:신청|지원|가능|해당|대상)")
_INCLUDES = re.compile(r"도\s*(?:신청|지원|참여)?\s*(?:대상(?:입니다|에\s*(?:해당|포함))|가능합니다)")
_TARGET = re.compile(r"(?:신청|지원|모집|참여)?\s*(?:대상|자격)(?:은|는|이|자는)")
_Q_NEG = re.compile(r"말고|아닌|아니|이외|외에|밖|없|않|못|안\s")
_ALTERNATIVE = re.compile(r"예정(?:인|이|\s*기업|\s*자)|(?:예비|준비)\s*창업")
_Q_COMMON = re.compile(r"신청|지원|가능|기업|업체|회사|사업|대상|공고|우리|저희|혹시|창업|준비|분야|사람|경우|있어|있는|하는|인데|있으|되나|돼|받을")


def _topic_words(question: str) -> list[str]:
    """질문이 든 처지를 나타내는 말. 어느 공고에나 나오는 말과 조사는 뺀다."""
    out = []
    for w in re.findall(r"[가-힣A-Za-z]{2,}", question):
        w = re.sub(r"(?:으로|에서|에게|인데|이고|이면|이랑|하고|라도|이나|은|는|이|가|을|를|도|의|에|로|과|와|만)$", "", w)
        if len(w) >= 2 and not _Q_COMMON.search(w):
            out.append(w)
    return out


def unclear_lead(question: str, sentence: str) -> bool:
    """첫머리 "네/아니요"가 뒤에 옮긴 조건과 어긋나거나 어긋날 수 있는지. 그렇다면 결론을 떼고 조건만 보인다(반대로 바꾸지는 않는다).
    작은 모델은 조건을 맞게 옮기고도 "아니요, 신청 대상은 (질문자가 드는 조건)입니다"처럼 답한다."""
    lead = _LEAD.match(sentence)
    if not lead:
        return False
    rest, no, neg = CITATION.sub(" ", sentence[lead.end():]), lead[1].startswith("아니"), bool(_Q_NEG.search(question))
    if _ASKS_DENIED.search(question):
        return no or not _EXCLUDES.search(rest)  # "네, 신청 대상이 아닙니다"는 뜻이 뚜렷하다
    if not no or _EXCLUDES.search(rest):
        return False
    if _INCLUDES.search(rest):
        return True  # "아니요, …도 신청 대상입니다"
    if not _TARGET.search(rest) or re.search(r"\d", question):
        return False  # 숫자 조건은 fix_range가 본다
    if neg:
        return bool(_ALTERNATIVE.search(rest))  # "없는데 돼?"에 "이전 예정인 기업"처럼 다른 길이 적혀 있다
    return any(w in rest for w in _topic_words(question))  # 질문이 든 처지가 대상 조건에 그대로 나온다


def drop_unclear_lead(question: str, sentence: str) -> str:
    return _LEAD.sub("", sentence) if unclear_lead(question, sentence) else sentence


# (이름, 질문이 묻는 말, 원문에 있어야 하는 말). 낱말이 뚜렷한 값만 둔다. 넓은 말(지원 내용·자격)은 넣지 않는다
ASKED_VALUES: list[tuple[str, re.Pattern, re.Pattern]] = [(n, re.compile(q), re.compile(s)) for n, q, s in (
    ("interest", r"금리|이자율|이율|이자(?:는|가)?\s*(?:얼마|몇)", r"금리|이율|이자(?!비)|이차보전(?!\s*지원)"),
    ("rent_cost", r"임대료|월세|임차료", r"임대료|임차료|월세|사용료|입주\s*비|무상|무료"),
    ("management_cost", r"관리비", r"관리비|공과금|사용료|무상|무료"),
    ("cost_share", r"자부담|자기\s*부담|기업\s*부담|매칭\s*(?:비율|비용)", r"부담|분담|매칭|현금|현물|무료|무상|전액|100\s*%|보조율|지원\s*비율"),
    ("score_items", r"(?:평가|심사)[^?]{0,10}(?:항목|배점)|배점", r"(?:평가|심사|선정)[^\n]{0,10}(?:항목|지표|요소)|배점|\d\s*점(?!\s*(?:이상|이하|미만|초과))|사업성|기술성|시장성|성장성|적합성|타당성|(?:수행|보유)\s*역량"),
    # "참여기업은 어떤 기준으로 뽑아?"에 신청 자격을 답했다(2027-01-02). 뽑는 방법을 말하는 낱말이 하나도 없을 때만
    ("selection", r"(?:어떤|무슨|뭘|무엇을)\s*기준|(?:선정|선발|심사)\s*기준|(?:뽑|선정|선발)[^?]{0,8}(?:어떻게|기준)|어떻게[^?]{0,6}(?:뽑|선정|선발)",
     r"평가|심사|선정\s*(?:기준|방법|절차|방식)|선착순|추첨|배점|우선\s*(?:선정|선발|순위)|서류\s*(?:검토|전형)|면접|고득점|협의|적격|검토"),
)]
_AMOUNT_Q = re.compile(r"얼마(?!나)|몇\s*(?:만\s*)?원|최대\s*(?:금액|한도)")
MONEY = re.compile(r"\d[\d,.]*\s*(?:천|백|십)?\s*(?:만|억|천)?\s*원|\d\s*%|무료|무상|전액")
_AMOUNT_A = re.compile(r"\d|무료|무상|전액|실비|없습니다|않습니다|차등|범위|협의|별도")


def asked_value_absent(question: str, sources: list[str]) -> str | None:
    """질문이 한 가지만 묻고, 그 값의 이름이 원문 어디에도 없으면 그 항목 이름."""
    if len([x for x in re.split(r"[?？]", question or "") if x.strip()]) > 1:
        return None
    text = "\n".join(sources)
    return next((n for n, q, s in ASKED_VALUES if q.search(question or "") and not s.search(text)), None)


def amount_unanswered(question: str, answer: str) -> bool:
    """얼마인지만 물었는데 답에 금액·비율이나 부담 여부가 없다("이 사업은 창업자금을 지원합니다.")."""
    parts = [x for x in re.split(r"[?？]", question or "") if x.strip()]
    return len(parts) == 1 and bool(_AMOUNT_Q.search(parts[0])) and not _AMOUNT_A.search(answer or "")


_BARE = re.compile(r"^(?:네|예|아니요|아니오)?\s*[,.]?\s*(?:(?:신청|지원|참여|참가|이용|접수)\S{0,2}\s*)?"
                   r"(?:가능(?:합니다|해요|하십니다)|불가능?합니다|됩니다|돼요|안\s*됩니다|(?:신청\s*|지원\s*)?대상(?:에\s*(?:해당|포함)(?:합니다|됩니다)|입니다|이\s*아닙니다)|(?:해당|포함)(?:합니다|됩니다)|그렇습니다|맞습니다|아닙니다)?[\s.!]*$")


def bare_claim(body: str) -> bool:
    """'가능합니다.'처럼 공고의 어떤 조건 때문인지 말하지 않은 결론. 근거 표시를 뺀 글을 받는다."""
    return bool(_BARE.match(body.strip()))


_TEL = r"(?<!\d)(?:0\d{1,2}[-).\s]{1,2}\d{3,4}[-.\s]\d{4}|1[568]\d{2}-\d{4}|(?<=☎)\s*\d{3,4}-\d{4})(?!\d)"
_CONTACT = {"이메일": (re.compile(r"이메일|전자우편|e-?mail", re.I), re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
            "전화": (re.compile(r"전화|유선|문의|방문"), re.compile(_TEL)),
            "팩스": (re.compile(r"팩스|fax", re.I), re.compile(r"(?:팩스|FAX|Fax|fax)[^\d\n]{0,8}(" + _TEL + ")")),
            "누리집": (re.compile(r"홈페이지|누리집|온라인|웹사이트|사이트"), re.compile(r"(?:https?://|www\.)[^\s)\]>,\"'가-힣]+"))}
_HOW_Q = re.compile(r"어디|어떻게|방법|문의|연락|접수|제출")


def missing_contacts(question: str, answer: str, cited: dict[str, str]) -> list[str]:
    """신청·문의 방법을 물었고 답이 '이메일로 접수합니다'라고만 했는데, 인용한 원문에 그 주소·번호가 있으면 원문 그대로 옮긴 줄."""
    if not _HOW_Q.search(question or ""):
        return []
    out = []
    for name, (word, value) in _CONTACT.items():
        if not word.search(answer) or value.search(answer):
            continue
        for cid, text in cited.items():
            text = text or ""
            if name == "전화":  # 팩스 번호를 전화번호로 옮기지 않는다
                text = _CONTACT["팩스"][1].sub(" ", text)
            got = list(dict.fromkeys(value.findall(text)))
            if got:
                out.append(f"· {name}: {', '.join(got[:2])} [{cid}]")
                break
    return out


_CAN_Q = re.compile(r"(?:신청|지원|참여|참가|이용|상담|들을|받을)[^?]{0,12}(?:수\s*있|가능|돼|되나|되는|못)|해도\s*(?:돼|되)|대상이야|대상인가")


def uncovered_condition(question: str, answer: str, cited: dict[str, str], limit: int = 300) -> tuple[str, str] | None:
    """"나 신청할 수 있어?"에 한 조건만 견줘 네·아니요로 답했다: 인용한 짧은 자격 구역에 말하지 않은 조건이 더 있으면 (id, 원문).
    한 조건이 맞는다고 다 된 것처럼 읽히지 않게 한다. cited에는 자격 구역만 넘긴다."""
    if not _CAN_Q.search(question or "") or re.search(r"온라인|오프라인|방문|우편|이메일|메일|팩스|앱|어디|언제|서류", question):  # 뒤의 것은 자격이 아니라 신청 방법을 물은 것이다
        return None
    return uncovered(answer, cited, limit)


_STEP_Q = re.compile(r"(?:신청|접수|계약|상담|선정|심사|평가|순서|절차)[^?]{0,14}(?:어떻게|어디|어떤\s*(?:절차|순서)|절차)|(?:어떻게|어디)[^?]{0,10}(?:신청|접수|선정|계약|가)|순서")


def asks_step(question: str) -> bool:
    """신청 방법·장소나 선정 절차를 물었나."""
    return bool(_STEP_Q.search(question or ""))


def uncovered_step(question: str, answer: str, cited: dict[str, str], limit: int = 200) -> tuple[str, str] | None:
    """신청 방법·선정 절차를 물었는데, 인용한 짧은 구역에 답이 옮기지 않은 안내(예약 필요, 사전 상담, 단계별 일정)가 남아 있으면 (id, 원문).
    cited에는 신청 방법·선정 구역만 넘긴다."""
    return uncovered(answer, cited, limit) if asks_step(question) else None


def uncovered(answer: str, cited: dict[str, str], limit: int) -> tuple[str, str] | None:
    """cited(id → 원문) 가운데 limit자 이하이면서 답이 옮기지 않은 내용이 남은 첫 구역."""
    said = re.sub(r"\W", "", answer)
    for cid, text in cited.items():
        t = re.sub(r"\W", "", text or "")
        grams = {t[i:i + 3] for i in range(len(t) - 2)}
        rest = sum(g not in said for g in grams)
        if grams and len(text) <= limit and rest >= 12 and rest / len(grams) > 0.3:  # 낱말 한둘만 남았으면 같은 말을 두 번 보이지 않는다
            return cid, text
    return None
