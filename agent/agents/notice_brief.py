"""찾은 공고 여러 건의 지원 금액·신청 기간을 모델 없이 답하는 규칙(2026-12-24, 팀 검토 전).

"내 조건으로 신청 가능한 공고 찾아주고 지원 금액도 알려줘"처럼 판정과 내용을 함께 물으면, 판정이 고른 공고(최대 3건)가 공고 질의의
범위로 넘어온다. 전에는 질문 전체로 원문을 찾아 '신청'이라는 말에 끌린 신청 방법 구역만 모델에 넘어갔고, 금액 원문이 없어
"근거 없음"으로 끝나거나 상관없는 신청 방법을 10초 넘게 썼다(운영 이미지에서 6번 중 4번이 근거 없음).
공고마다 물을 값이 정해져 있으므로 금액은 지원 내용 구역의 문장을 그대로 옮기고, 기간은 공고 정형 정보로 답한다.
금액을 해석하거나 계산하지 않는다. 맞는 문장이 없으면 없다고 말한다.
"""
from __future__ import annotations

import re

_VALUE = r"\d[\d,.]*\s*(?:조|억|천만|백만|십만|천|백|만)?\s*(?:\d[\d,]*\s*(?:천만|백만|천|만))?\s*원"
_MONEY = re.compile(_VALUE)
_RATE = re.compile(r"\d+(?:\.\d+)?\s*%")
_SUPPORT = re.compile(r"최대|한도|이내|지원|보조|지급|사업화\s*자금|상금|융자|대출|보증|정액")
_LIMIT = re.compile(r"최대|한도|이내|까지|당\s*(?:연간\s*|월\s*|최대\s*)?\d")
# 지원금이 아닌 금액: 자격 기준(매출·자산), 신청자가 내는 돈(자부담·임대료), 전체 예산. 금액 바로 앞뒤에 있을 때만 본다
_NOT_SUPPORT = re.compile(r"매출|실적|자산|자본금|소득|수출\s*(?:실적|액)|투자\s*유치|자부담|(?:자기|본인|기업|업체)\s*부담|부담금|참가비|수수료\s*[:：]|보증금|"
                          r"임대료|임차료|관리비|입주료|벌금|과태료|위약|환수|환급|인지세|총\s*(?:사업비|예산|규모)|사업\s*예산|전체\s*(?:예산|규모)|예산\s*(?:액|규모)?\s*[:：]|"
                          r"시가|거래액|부가세|이용료|사용료|체납")
_TOTAL = re.compile(r"(?:지원|융자|보증|사업|모집)\s*규모\s*[:：)]")  # "지원규모 : 25억원"은 한 곳이 받는 금액이 아니다
_SECTIONS = ("support_details", "att_benefit", "title_body", "title_summary")
_SEGMENT = re.compile(r"\n+|(?<=[.!?。])\s+|(?<=다\.)\s*|\s+(?=[○◦•□■▶☞※●▪◆ㅇ])")
_MARKUP = re.compile(r"<br\s*/?>|\\?\||\\(?=[*~|])|^[\s#*\-·○◦•□■▶☞※●▪◆ㅇ❍]+")
WIDTH = 160

_ASK_AMOUNT = re.compile(r"지원\s*(?:금액|금|규모|한도)|보조금|얼마|금액")
_ASK_OTHER = re.compile(r"비교|차이|공통점|대조|지원\s*(?:내용|항목|범위)|(?:무엇|뭘|뭐|무얼)|혜택|지급\s*(?:일|시기|방식|방법|절차)|입금|"
                        r"언제\s*(?:쯤\s*)?(?:나오|나와|받|주|줘|들어)")
_FIND_PART = re.compile(r"^.{0,60}?(?:찾아\s*(?:주고|주시고|보고|서|줘|주세요)|찾고|추천\s*(?:해\s*(?:주고|주시고|줘|주세요)|하고)|골라\s*(?:주고|줘|주세요))"
                        r"\s*[,.]?\s*(?:그리고\s*)?")


def _clean(text: str) -> str:
    prev = None
    t = re.sub(r"\s+", " ", text or "").strip()
    while prev != t:  # 겹친 표 기호·글머리표
        prev, t = t, re.sub(r"\s+", " ", _MARKUP.sub(" ", t)).strip()
    return t


def _money_at(segment: str) -> tuple[int, re.Match] | None:
    """문장 안에서 지원 금액으로 볼 수 있는 첫 자리. (0=원 단위, 1=비율)"""
    if not _SUPPORT.search(segment):
        return None
    for tier, pat in ((0, _MONEY), (1, _RATE)):
        for m in pat.finditer(segment):
            before = segment[max(0, m.start() - 18):m.start()]
            if _NOT_SUPPORT.search(before + segment[m.start():m.end() + 6]):
                continue
            if _TOTAL.search(before) and not _LIMIT.search(segment):
                continue
            return tier, m
    return None


def amount_excerpt(chunks: list[dict]) -> tuple[str, dict] | None:
    """공고 한 건의 청크에서 지원 금액이 적힌 문장 하나를 원문 그대로 고른다. (문장, 청크). 원 단위 > 비율, 지원 내용 구역 > 본문·요약."""
    best = None
    for order, c in enumerate(chunks):
        sec = c["section"].split("@")[0]
        if sec not in _SECTIONS:
            continue
        for i, raw in enumerate(_SEGMENT.split(c.get("text") or "")):
            seg = _clean(raw)
            hit = _money_at(seg)
            if hit is None:
                continue
            tier, m = hit
            key = (tier, _SECTIONS.index(sec), not _LIMIT.search(seg), order, i)
            if best is None or key < best[0]:
                start = max(0, m.start() - WIDTH // 2) if len(seg) > WIDTH else 0
                cut = seg[start:start + WIDTH]
                best = (key, ("…" if start else "") + cut + ("…" if start + WIDTH < len(seg) else ""), c)
    return best and (best[1], best[2])


def content_question(question: str) -> str:
    """'내 조건으로 신청 가능한 공고 찾아주고 제출 서류도 알려줘' → '제출 서류도 알려줘'. 공고 찾기는 앞 단계가 끝냈으므로
    원문 검색과 답변에는 내용을 묻는 부분만 쓴다. 나눌 수 없으면 그대로."""
    q = question or ""
    m = _FIND_PART.match(q)
    rest = q[m.end():].strip() if m else ""
    return rest if len(rest) >= 5 else q


def brief_kinds(question: str) -> list[str] | None:
    """금액·신청 기간만 물었으면 그 항목(amount·period), 다른 내용이 섞이면 None(모델이 원문을 읽고 답한다)."""
    from .notice_qa import NOT_APPLY_PERIOD, answer_requirements, detect_intents, meta_kinds

    q = question or ""
    if _ASK_OTHER.search(q):
        return None
    q = content_question(q)  # 공고 찾는 말("신청 가능한 공고 찾아주고")은 내용 질문으로 세지 않는다
    if NOT_APPLY_PERIOD.search(q):
        return None
    kinds = (["amount"] if _ASK_AMOUNT.search(q) else []) + (["period"] if "deadline" in meta_kinds(q) else [])
    if not kinds or set(meta_kinds(q)) - {"deadline"}:
        return None
    if set(detect_intents(q)) - {"benefit", "period", "target"}:
        return None
    if set(answer_requirements(q)) - {"benefit", "amount_limit", "period", "target", "eligibility_context"}:
        return None
    return kinds
