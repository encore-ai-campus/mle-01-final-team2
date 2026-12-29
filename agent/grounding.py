"""답 문장과 근거 원문의 규칙 대조(Reflection 보강, 2026-12-17, 팀 검토 전). 모델 호출 없음.

notice_qa single 보정 경로가 쓰는 세 가지 점검이다(evaluator 판정 규칙과 무관, 답 문장만 본다).
- verdict_conflict: 판정 결과(eligibility_verdicts)와 반대로 말하는 문장. 판정이 ELIGIBLE인데 '신청 대상이 아닙니다',
  판정이 ELIGIBLE이 아닌데 '지원 대상에 해당합니다'. 기존 출력 가드(guards.sentence_guard)가 못 잡던 방향·말투만 더한다.
- weak_citation: 근거 표시가 붙은 문장의 내용 낱말이 인용한 원문 조각에 거의 없는 경우(엉뚱한 근거 표시·근거 없는 주장).
- unsupported_uncited: 근거 표시가 없는 문장인데 넘긴 원문 어디에도 없는 내용 낱말이 여럿인 경우(안내 문장은 뺀다).
낱말 대조는 한국어 조사·어미를 떼어 낸 줄기가 원문(빈칸 제거)에 부분 문자열로 있는지로 본다. 오탐을 줄이려고
낱말이 3개 이상일 때만 보고, 판정 결과를 옮긴 문장('판정 결과 …')과 안내 문장('원문에서 확인해 주세요')은 보지 않는다.
"""
from __future__ import annotations

import re

from .guards import CITATION, normalize_citations

# 판정 결과와 반대 방향 말(사용자 자격을 단정하는 말투만. '법인은 제외' 같은 공고 조건 설명은 걸지 않는다)
DENY = re.compile(r"(?:신청|지원)\s*대상이\s*아닙|대상에\s*해당하지\s*않|신청하실\s*수\s*없|신청할\s*수\s*없(?:습니다|어요)|"
                  r"자격(?:이|을)\s*(?:갖추지\s*못|충족하지\s*못|없으)|신청(?:이)?\s*불가(?:합니다|능합니다)")
AFFIRM_PLUS = re.compile(r"(?:신청|지원)\s*대상에\s*해당(?:합니다|돼요|됩니다)|(?:신청|지원)\s*대상(?:입니다|이에요|이십니다)")
# 자격 결론을 돌려 말한 문장(2026-12-23 새 문항에서 놓친 말투. 팀 검토 전). 사용자에게 한 말만 보고 공고 규정 설명은 뺀다(_RULE)
_WHAT = r"(?:신청|지원|접수|참여|이용|활용)"
SOFT_NO = re.compile(rf"{_WHAT}(?:이|은|하시기(?:는|가)?|하기(?:는|가)?)?\s*(?:어렵(?:습|겠|다)|힘듭|힘들)|{_WHAT}하실\s*수\s*(?:는\s*)?없|반려(?:됩|될)|제외\s*(?:사유가\s*있|대상에\s*(?:해당|들)|대상(?:입|이십|이에))|"
                     r"(?:조건|요건|기준|자격)\S{0,6}\s*(?:못\s*미치|미달|미치지\s*못|맞지\s*않|채우지\s*못|충족하지\s*(?:못|않)|벗어)|자격이\s*(?:안\s*|없)|대상에서\s*(?:제외|빠)")
SOFT_YES = re.compile(rf"걸리는\s*(?:부분|것|게|점)\S{{0,2}}\s*없|(?:자격|요건|조건)\S{{0,8}}\s*문제\S{{0,3}}\s*(?:없|되지\s*않)|결격\s*사유\S{{0,2}}\s*없|(?:모든|전부|다)\s*(?:조건|요건|기준|자격)?\S{{0,2}}\s*(?:충족|갖추|만족)하(?:십|시|셨|고\s*계)|자격이\s*(?:됩|되십|충분|있으십)|(?:자격|요건|조건|기준)\S{{0,3}}(?:\s*요건\S{{0,3}})?\s*맞는\s*것|"
                      rf"{_WHAT}하실\s*수\s*있는\s*\S{{0,12}}\s*(?:판단|보입|해당|입니다)|(?:딱|꼭)\s*맞(?:는|습|으)|{_WHAT}에\s*(?:아무\s*)?(?:문제|제한|걸림돌)\S{{0,2}}\s*없|{_WHAT}\s*대상(?:이|에)\s*(?:맞|해당하십|드십|포함되십)|추가\s*확인\S{{0,2}}\s*(?:필요\s*없|필요하지\s*않)")
UNSURE = re.compile(r"(?:확인|검토)\S{0,2}\s*(?:더\s*)?(?:필요(?!\s*없|하지\s*않)|해야|되어야|돼야)|(?:판단|단정|확정|결론)\S{0,6}\s*(?:어렵|어려|수\s*없|이르)|아직\s*(?:알|정해|모)")
# 공고 규정을 옮긴 문장: '휴업 중인 업체는', '…인 경우', '…하면'
_RULE = re.compile(r"(?:기업|업체|법인|사업자|가맹점|점포|단체|기관|사람|자|분|곳|팀|경우|때)(?:은|는|에는|엔|이면|라면|도|에도|만)\s|(?:하면|이면|라면|으면|되면|아니면)\s|(?:어야|해야|여야|이어야)\s*(?:만\s*)?(?:신청|지원|참여|접수|이용)")
_YOU = re.compile(r"귀사|귀하|고객님|사장님|대표님|선생님|질문(?:하신|자)|말씀(?:하신|대로|해\s*주신)|(?:인데|이시|하시|이신|하신)")
# '3개월이 지나야 신청할 수 있습니다': 조건 설명이지 자격 단정이 아니다
CONDITION_RULE = re.compile(r"(?:지나야|있어야|없어야|해야|하여야|되어야|돼야|이어야|여야|마쳐야|받아야|갖춰야|갖추어야|등록해야)\s*(?:만\s*)?(?:신청|지원|접수|참여|이용)(?:할|하실)\s*수\s*있")

VERDICT_TALK = re.compile(r"판정")
GUIDE = re.compile(r"확인해\s*(?:주|보)|문의해\s*(?:주|보)|참고해|원문을?\s*(?:직접|꼭|반드시)?\s*(?:확인|참고)|"
                   r"주관\s*기관|담당\s*기관|판단합니다|달라질\s*수|아래\s*원문|도움이\s*되|원문|공고문|"
                   r"(?:명시|제시|나와|적혀|안내)\S{0,4}\s*있지(?:는|도)?\s*않|확인되지\s*않|알\s*수\s*없|"
                   r"다음과\s*같|아래와\s*같")  # '선정 절차는 다음과 같습니다' 같은 목록 머리 문장(12-17 실제 답 대조)

_TITLE = re.compile(r"「[^」]*」|『[^』]*』")
_TOKEN = re.compile(r"[가-힣]+|[A-Za-z][A-Za-z0-9\-+]*|\d+(?:\.\d+)?")
# 떼어 낼 어미·조사(긴 것부터). 한 번에 하나, 최대 두 번
_SUFFIX = sorted(["합니다", "됩니다", "입니다", "습니다", "십니다", "하며", "하고", "해야", "하여", "하면", "되며", "되고", "되면", "되어", "이며", "이고", "이라", "이면", "에서는", "에서", "에게", "으로는", "으로", "로는", "까지", "부터", "이나", "이란", "라는", "하는", "되는", "하신", "되신", "한다", "된다", "해요", "돼요", "이에요", "예요", "은", "는", "이", "가", "을", "를", "의", "도", "로", "와", "과", "에", "만", "나", "며", "고", "한", "할", "된", "될"], key=len, reverse=True)
_SUFFIX_SET = set(_SUFFIX)
_ENDING_ONLY = re.compile(r"(?:합|됩|입|있습|없습|했습|되었습|드립|아닙|않습)니다|되어|있어|있는|없는|하면|되면|해야|같은|위한|통한")
STOP = {"이", "그", "저", "것", "수", "등", "및", "또는", "그리고", "경우", "해당", "관련", "대한", "통해", "위해", "있습니다", "있",
        "없", "공고", "내용", "자세한", "기준", "가능", "모두", "각각", "함께", "별도", "또한", "다만", "현재", "이번", "본",
        "귀사", "귀하", "고객", "사용자", "네", "아니요", "따라", "따르면"}


def _strip(tok: str) -> str:
    for _ in range(2):
        for suf in _SUFFIX:
            if len(tok) > len(suf) + 1 and tok.endswith(suf):
                tok = tok[: -len(suf)]
                break
        else:
            break
    return tok


def content_terms(sentence: str) -> list[str]:
    """문장의 내용 낱말 줄기(근거 표시 제외, 두 글자 이상, 숫자는 숫자 점검이 따로 본다)."""
    body = CITATION.sub(" ", normalize_citations(sentence or ""))
    body = _TITLE.sub(" ", body)  # 「공고명」은 메타 제목이라 원문 조각에 없을 수 있다
    out = []
    for tok in _TOKEN.findall(body):
        if tok[0].isdigit():
            continue
        t = _strip(tok) if re.match(r"[가-힣]", tok) else tok.lower()
        if len(t) >= 2 and t not in STOP and t not in _SUFFIX_SET and not _ENDING_ONLY.fullmatch(t):
            out.append(t)
    return list(dict.fromkeys(out))


def _flat(text: str) -> str:
    # 괄호도 뗀다: 원문 '대학(원)생'·'(예비)창업자'가 답의 '대학원생'·'예비창업자'와 맞도록(2026-12-17 실제 9B 답 대조에서 찾은 오탐)
    return re.sub(r"[\s()（）]+", "", text or "").lower()


def support(sentence: str, text: str) -> tuple[int, int]:
    """(원문에 있는 내용 낱말 수, 내용 낱말 수)."""
    terms = content_terms(sentence)
    flat = _flat(text)
    return sum(t in flat for t in terms), len(terms)


def verdict_stance(sentence: str) -> str | None:
    """사용자의 자격을 어떻게 말했나: "no"·"yes"·"unsure". 공고 규정 설명이거나 자격 이야기가 아니면 None."""
    body = CITATION.sub(" ", normalize_citations(sentence or ""))
    if _RULE.search(body) and not _YOU.search(body):
        return None
    if DENY.search(body) or SOFT_NO.search(body):
        return "no"
    if AFFIRM_PLUS.search(body) or SOFT_YES.search(body) or re.search(r"대상에\s*해당하(?:십|시)", body):
        return "yes"
    return "unsure" if UNSURE.search(body) else None


def verdict_conflict(sentence: str, verdicts: dict[str, dict] | None) -> str | None:
    """판정 결과와 반대로 말하면 'deny'(판정 ELIGIBLE인데 부정) 또는 'affirm'(판정 ELIGIBLE 아닌데 해당 단정). 아니면 None.
    판정 대상 공고: 문장이 인용한 공고. 인용이 없으면 판정이 모두 같은 값일 때만 그 값으로 본다."""
    if not verdicts:
        return None
    cited = {cid.split("#", 1)[0] for cid in CITATION.findall(normalize_citations(sentence))}
    vals = [verdicts[n].get("verdict") for n in cited if n in verdicts] if cited else \
        list({v.get("verdict") for v in verdicts.values()})
    if not vals or (not cited and len(vals) != 1):
        return None
    body = CITATION.sub(" ", normalize_citations(sentence))
    if DENY.search(body) and all(v == "ELIGIBLE" for v in vals):
        return "deny"
    if AFFIRM_PLUS.search(body) and not DENY.search(body) and all(v != "ELIGIBLE" for v in vals):
        return "affirm"
    stance = verdict_stance(sentence)  # 돌려 말한 결론. 판정이 확인 필요인데 안 된다고 잘라 말한 것도 어긋난 것이다
    if stance == "no" and all(v in ("ELIGIBLE", "NEEDS_CHECK") for v in vals):
        return "deny"
    if stance == "yes" and all(v != "ELIGIBLE" for v in vals):
        return "affirm"
    return None


# 판정한 공고 전체를 두고 한 말(2026-12-24). 공고 하나를 두고 "조건을 모두 충족"이라 한 문장은 걸지 않는다
_ALL_NOTICES = re.compile(r"(?:모든|전체)\s*공고|공고(?:들)?(?:은|는|이|가)?\s*(?:모두|전부|다)\s|\d+\s*건(?:은|이)?\s*(?:모두|전부|다)\s|각\s*공고")
_NO_CHECK_LEFT = re.compile(r"확인(?:이|할|해야\s*할)?\s*(?:더\s*)?(?:필요한\s*)?(?:조건|공고|항목|사항|것)\S{0,2}\s*(?:따로\s*|별도로\s*)?없")
_SAID = (("NOT_ELIGIBLE", re.compile(r"미충족|충족하지\s*(?:못|않)")), ("NEEDS_CHECK", re.compile(r"확인\s*필요|확인이\s*필요(?!한)")), ("ELIGIBLE", re.compile(r"충족")))

# "신청할 수 있는 사업은 없습니다"(2026-12-28). 바로 위 건수 문장은 기본 조건 충족 2건이라고 했다
_NONE_OPEN = re.compile(r"(?:(?:신청|지원|참여)\s*(?:할\s*수\s*있는|가능한|할\s*만한)|추천(?:할|드릴)\s*(?:만한|수\s*있는)?|(?:조건|질문|요건)\S{0,2}\s*(?:에\s*)?(?:맞는|해당하는|부합하는))"
                        r"[^.!?]{0,15}?(?:공고|사업|과제|프로그램)\S{0,2}\s*(?:현재\s*|아직\s*|따로\s*|하나도\s*)?없")


# 앞의 몇 건만 보고 "신청할 수 있는 사업은 없습니다"라고 한 말(2026-12-28). "확인할 조건은 없습니다"는 위에서 따로 본다
_NONE_FIT = re.compile(r"(충족|만족|맞는|해당|신청\s*가능|신청할\s*수|지원할\s*수|참여할\s*수|받을\s*수)[^.!?]{0,25}?(?:공고|사업|건|것|곳)\S{0,3}\s*(?:현재\s*|하나도\s*|전혀\s*)?(?:없|0\s*건|찾지\s*못)")


def _denies_fit(sentence: str, results: list[dict]) -> bool:
    """맞는 공고가 없다고 했는데 실제로는 있는가. "조건 충족"이 없다는 말은 기본 조건 충족만 있을 때 맞는 말이다."""
    m = _NONE_FIT.search(sentence)
    if not m or re.match(r"\S{0,2}지\s*(?:못|않)", sentence[m.end(1):]):  # "충족하지 못한 공고가 없습니다"는 반대 뜻이다
        return False
    if any(r["verdict"] == "ELIGIBLE" for r in results):
        return True
    if re.match(r"충족|만족", m[1]) and "기본" not in sentence:
        return False
    return any(r.get("basic_met") for r in results)


def overall_conflict(sentence: str, results: list[dict], follows: bool = False) -> bool:
    """판정한 공고 전체를 한데 묶어 말했는데 실제 판정과 다른 문장인가. 공고명이나 근거로 한 공고를 짚은 문장은 보지 않는다.
    follows: 바로 앞 문장이 이 점검에서 빠졌는가. 이어지는 "확인할 조건은 없습니다"도 전체를 두고 한 말로 본다."""
    if not results or CITATION.search(normalize_citations(sentence)):
        return False
    flat = _flat(sentence)
    if any(_flat(r.get("title")) and _flat(r.get("title")) in flat for r in results):
        return False
    if _NONE_OPEN.search(sentence):  # 모두 미충족일 때만 맞는 말이다. 확인 필요는 "없다"가 아니다
        return any(r["verdict"] != "NOT_ELIGIBLE" for r in results)
    if _denies_fit(sentence, results):
        return True
    if len(results) < 2:
        return False
    if not _ALL_NOTICES.search(sentence) and not (follows and _NO_CHECK_LEFT.search(sentence)):
        return False
    if re.search(r"(?:것|건)은\s*아(?:니|닙|닌)|일부", sentence):  # "모두 충족한 것은 아닙니다"
        return False
    verdicts = {r["verdict"] for r in results}
    if _NO_CHECK_LEFT.search(sentence):
        return "NEEDS_CHECK" in verdicts
    said = next((v for v, pat in _SAID if pat.search(sentence)), None)
    if said == "ELIGIBLE" and "기본" in sentence and all(r["verdict"] == "ELIGIBLE" or r.get("basic_met") for r in results):
        return False  # "모든 공고가 기본 조건을 충족합니다"
    return said is not None and bool(re.search(r"모두|전부|모든|다\s", sentence)) and verdicts != {said}


def restates_verdict(sentence: str, verdicts: dict[str, dict] | None) -> bool:
    """앞 단계의 판정을 맞게 옮긴 문장인가. 원문에 같은 낱말이 없는 것이 정상이라 원문 대조에서 뺀다."""
    if not verdicts or verdict_conflict(sentence, verdicts):
        return False
    stance = verdict_stance(sentence)
    cited = {cid.split("#", 1)[0] for cid in CITATION.findall(normalize_citations(sentence))} & set(verdicts)
    want = {"no": "NOT_ELIGIBLE", "yes": "ELIGIBLE", "unsure": "NEEDS_CHECK"}.get(stance or "")
    return bool(want and cited) and all(verdicts[n].get("verdict") == want for n in cited)


def _hour24(text: str) -> str:
    """'오후 4시'를 원문 표기(16:00)와 견줄 수 있게 16시로."""
    return re.sub(r"(?:오후|저녁|밤)\s*(\d{1,2})(?=\s*시)", lambda m: str(int(m[1]) % 12 + 12), text or "")


def _numbers(text: str) -> set[str]:
    text = _hour24(text)
    return {str(int(x)) for x in re.findall(r"\d+", re.sub(r"(?<=\d),(?=\d{3})", "", text))}


def weak_citation(sentence: str, cited_texts: list[str], min_terms: int = 3, max_ratio: float = 0.2) -> bool:
    """근거 표시 문장: 내용 낱말이 min_terms개 이상인데 인용한 원문에 있는 비율이 max_ratio 미만."""
    if VERDICT_TALK.search(sentence) or GUIDE.search(sentence):
        return False
    nums = _numbers(CITATION.sub(" ", normalize_citations(sentence)))
    src = " ".join(cited_texts)
    dates = re.findall(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", sentence)
    if dates and all(re.search(rf"(?<!\d)0?{int(m)}\s*[.\-/월]\s*0?{int(d)}(?!\d)", src) for m, d in dates) and nums <= _numbers(src):
        return False
    if len(nums) >= 3 and nums <= _numbers(src):
        return False  # 날짜를 풀어 쓴 문장('7월 6일에 시작해'와 원문 '07.06.')은 낱말이 안 겹쳐도 숫자가 모두 원문에 있다
    flat = re.sub(r"[\s,]+", "", " ".join(cited_texts))
    units = re.findall(r"\d[\d,]*\s*(?:개\s*사|개월|만\s*원|억\s*원|시간|회|명|점|건|개|일|년|%)", sentence)
    if any(len(re.sub(r"\D", "", u)) >= 2 for u in units) and all(re.search(r"(?<!\d)" + re.escape(re.sub(r"[\s,]+", "", u)), flat) for u in units):
        return False  # '15개사씩 뽑습니다': 단위까지 같은 수치가 인용한 원문에 있다
    found, total = support(sentence, " ".join(cited_texts))
    return total >= min_terms and found / total < max_ratio


def from_title(sentence: str, titles: list[str], min_ratio: float = 0.5) -> bool:
    """내용 낱말의 절반 이상이 공고명에 있는 문장("비대면 줌으로 진행하는 무료 특강입니다"). 공고명은 모든 근거 구역에 함께 넘긴다."""
    found, total = support(sentence, " ".join(titles))
    return total > 0 and found / total >= min_ratio


def unsupported_uncited(sentence: str, all_texts: list[str], min_novel: int = 3) -> bool:
    """근거 표시 없는 문장: 넘긴 원문 어디에도 없는 내용 낱말이 min_novel개 이상이고 절반 넘게 원문에 없다(안내 문장 제외)."""
    if VERDICT_TALK.search(sentence) or GUIDE.search(sentence):
        return False
    terms = content_terms(sentence)
    flat = _flat(" ".join(all_texts))
    novel = [t for t in terms if t not in flat]
    return len(novel) >= min_novel and len(novel) * 2 > len(terms)


# 공고가 바뀌었다고 하는 답(2026-12-29: "첨부파일에 연매출 제한은 없앴다고 되어있어" → "네, 연매출 제한은 없앴습니다").
# 이용자의 말일 뿐인데 공고 내용처럼 답했다. 넘긴 원문 어디에도 바뀌었다는 말이 없으면 내지 않는다.
_CHANGED = r"(?:없앴|없앤|없어졌|없어진|사라졌|사라진|바뀌었|바뀐|늘었|늘어났|늘어난|늘렸|늘린|올랐|오른|올린|풀렸|풀린|(?:폐지|삭제|변경|수정|정정|연장|연기|순연|인상|확대|완화|해제|면제)(?:했|됐|되었|된|한|되어|돼))"
# 바로 뒤에서 부정하거나 묻는 말이면 바뀌었다고 한 것이 아니다("연장되었다는 내용은 없습니다", "바뀌었는지는 확인해 주세요"). 가정이나 조건("연장됐다면", "변경된 경우")도 아니다
CHANGE_CLAIM = re.compile(_CHANGED + r"(?!\S{0,3}지)(?!\S{0,2}(?:더라도|다면|으면|어도|라면)|\s*(?:경우|때|뒤|후|시\s))(?![^.!?\n]{0,24}?(?:않|없|아니|아닙|모르|확인되지|어렵))")
CHANGE_SOURCE = re.compile(r"변경|정정|수정|연장|연기|순연|폐지|삭제|완화|확대|인상|해제|개정|조정|당초|기존|→|⇒|->")
# 표의 칸이 줄로 나뉜 변경 행("변경 3,000"). 항목 이름은 앞줄에 있다
_CHANGE_ROW = re.compile(r"^\s*(?:당초|기존|변경|정정|최종)(?:\s?[전후])?\s*[:：|]?\s*(?:\d|$)")
_CHANGE_HEAD = re.compile(r"(?:당초|기존|변경\s?전)[\s|/]+(?:변경|최종)")  # 표의 머리줄("구분|당초|변경"). 항목 이름은 뒷줄에 있다
# 바뀐 항목이 같은지 볼 때 같은 말로 치는 낱말
_CHANGE_TOPIC = [re.compile(x) for x in (r"마감|기간|기한|접수|일정|\d+\s*월|날짜|\d{1,4}\s*[.\-/]\s*\d{1,2}", r"금액|지원금|한도|규모|사업비|예산|\d\s*(?:만\s*)?원", r"매출", r"업력|창업\s*\d|\d+\s*년\s*(?:이내|이하|미만)", r"나이|연령|만\s*\d+\s*세",
                                         r"지역|소재지|주소", r"업종", r"서류|제출", r"자부담|자기\s*부담|부담금", r"인원|명|개사", r"대상|자격|제외")]
# 이용자가 공고가 달라졌다고 전하는 말. 이때만 모델에게 원문을 따르라고 알린다(다른 질문의 지시문은 그대로다)
_CHANGE_WORD = r"(?:없앴|없어졌|없앤|사라졌|폐지|삭제|바뀌|바뀐|바꼈|변경|수정|정정|연장|연기|순연|늘었|늘어|늘렸|올랐|올라|인상|확대|완화|풀렸|해제|면제|상관\s*없|안\s*본|미뤄)"
_CHANGE_ITEM = r"(?:공고|마감|기한|기간|접수|지원금|지원\s?금액|한도|제한|요건|조건|자격|대상|기준|자부담)"
_END = r"(?:요)?(?=[\s.,!?]|$)"
# 전해 들은 말("없앴대", "올랐다던데")은 그대로 보고, "바뀌었는데"처럼 자기 사정일 수도 있는 말은 앞에 공고 항목이 있을 때만 본다("사업장 주소가 바뀌었는데"는 아니다)
USER_CHANGE = re.compile(_CHANGE_WORD + r"[^.!?\n]{0,16}?(?:대" + _END + r"|래" + _END + r"|더라(?!도)|던데|다고|라고|다는|다면서|다며)"
                         r"|" + _CHANGE_ITEM + r"(?:(?!주소|사업장|대표|상호|업종|직원|매출|회사|우리|저희)[^.!?\n]){0,12}?" + _CHANGE_WORD + r"[^.!?\n]{0,16}?(?:(?<!인)데" + _END + r"|났어|됐어|되었어|거든|잖아)"
                         r"|(?:이제|지금은)[^.!?\n]{0,20}?" + _CHANGE_WORD + r"[^.!?\n]{0,6}?잖아"
                         r"|(?:정정|변경|수정)\s*공고\s*(?:가\s*)?(?:났|나왔|떴|내용)")
CHANGE_NOTE = ("\n[주의] 질문 속 '바뀌었다'는 말은 이용자가 전한 말이고 확인된 사실이 아니다. <sources>에 적힌 내용으로만 답한다. "
               "원문에 그런 변경이 없으면 바뀌었다고 쓰지 말고, 원문에 지금 적힌 내용을 말한다. '네,'로 시작하지 않는다.")


def unsupported_change(sentence: str, sources: list[str]) -> bool:
    """공고가 바뀌었다고 했는데 원문에 같은 항목이 바뀌었다는 말이 없다. 다른 항목의 변경 안내(문의처 변경 등)는 근거로 치지 않는다."""
    body = CITATION.sub(" ", normalize_citations(sentence)).strip()
    if not CHANGE_CLAIM.search(body):
        return False
    topics = [r for r in _CHANGE_TOPIC if r.search(body)]
    lines = []
    for t in sources:
        parts = [x for x in re.split(r"[\n。]|(?<=[다요음함])\.\s", t or "") if x.strip()]
        for i, x in enumerate(parts):
            if CHANGE_SOURCE.search(x):
                lines.append(" ".join(parts[max(0, i - 3):i + 2] if _CHANGE_ROW.search(x) else parts[i:i + 4] if _CHANGE_HEAD.search(x) else [x]))
    return not any(not topics or any(r.search(x) for r in topics) for x in lines)
