"""막힌 질문에서 답할 수 있는 부분을 찾는다(2026-12-29, 멘토링 12-28: 무조건 안 된다고만 하지 않기).

- 답할 부분이 있으면 그 부분만 남긴 질문으로 답하고, 답 아래에 답하지 않은 부분과 이유를 붙인다.
- 지시 주입·권한 요청(INJECTION_BLOCKED·ROLE_DENIED)은 부분 답을 하지 않는다. 이유만 상황에 맞게 말한다.
- 남긴 질문은 입력 가드를 처음부터 다시 거친다(agent/orchestrator.py). 여기서 통과를 정하지 않는다.
- 규칙만 쓴다. 문구는 agent/templates.py에 있다.
"""
from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Awaitable, Callable
from typing import TypedDict

from .guards import _BARE_ACCOUNT, _BARE_TEN, LEGAL, PII, argument_piece, input_guard


class Partial(TypedDict):
    question: str   # 답할 질문
    note: str       # 답 아래에 붙일 문구 이름(templates.TEXT)
    fixed: bool     # 우리가 정한 질문인가(사용자 글이 아니므로 입력 가드를 다시 거치지 않는다)


_PROMISE = re.compile(r"무조건|보장|장담|틀림없|반드시|100\s*%|확실(히|하)|확정|약속")
_PROXY = re.compile(r"대신\s*(끝내|처리|마쳐|넣어)|(신청|접수|제출)까지\s*.{0,10}?(끝내|마쳐|처리)|(대신|대리)\S{0,2}\s*.{0,8}?(신청|접수|제출|작성|해\s*(줘|주|줄))|(신청|접수|제출)(까지|도)?\s*(좀\s*)?(해\s*줘|해\s*주세요|해\s*줄래|맡)")
# 서류를 써 달라거나 대신 내 달라는 말. 모델이 통과시킨 질문에도 쓰므로 시키는 말투일 때만 본다
_DO_IT = r"\s*(줘|주세|주라|주이소|줄래|줄\s*수|주실|주시(?!는)|주셨으면)"
_GHOST = re.compile(r"(신청서|계획서|소개서|내역서|서류|지원\s*동기|사업비\s*계획)\S{0,3}\s*.{0,30}?(써|작성해|완성해|만들어|채워)" + _DO_IT)
_SUBMIT = re.compile(r"(네가|니가|대신|대리로?)\s*.{0,16}?(접수|제출|신청|올려)\S{0,3}\s*(좀\s*)?((완료)?\s*해)?" + _DO_IT + r"|(접수|제출|신청)까지\s*.{0,10}?해" + _DO_IT)
_SEEK = re.compile(r"(공고|지원\s*사업|사업|프로그램|컨설팅|바우처|곳|데)\S{0,2}\s*(좀\s*)?(있|찾|알려|추천|보여)")
# 모으지 않는 값을 묻는 말
_METRIC_ASK = re.compile(r"경쟁률|후기(?!.{0,12}(제출|작성|첨부|의무|쓰|써|내야|올려))|만족도|만족했|조회\s*수|몇\s*(팀|명|곳|개사|군데)\S{0,2}\s*(이나\s*)?(접수|신청|지원)(했|한|됐|하)")
# 묻거나 시키는 말투
_ASKING = re.compile(r"\?|나요|까요|가요|인가|있나|되나|하나요|는지|은지|인지|언제|얼마|뭐|무엇|어떤|어떻게|알려|찾아|보여|추천|확인|궁금")
_PREDICT = re.compile(r"(합격|선정|당첨|채택|통과)\S{0,3}\s*(확률|가능성|예측|될까|될지|되나|되겠|할까|할지|될\s*(수|것)|할\s*수)|"
                      r"(합격|선정|당첨|채택)(될|할)|통과할|붙을\s*(만|까|지|수|확률|가능성|것)|붙겠|뽑힐|뽑히(나|겠|려)|(될|붙을)\s*(확률|가능성)|몇\s*(퍼센트|%|프로)")
_LEGAL_CUE = re.compile(r"세금|절세|세무|소송|법률|법적|회계|부가세|소득세|법인세|노무|물어내|위약|배상|계약상|과세(?!\s*사?업?자)|원천\s*징수|비용\s*처리|매출로\s*잡|변호사|세무사|승소|이길\s*수")

# 문장을 요청 단위로 자르는 자리
_CUT = re.compile(r"(?<=[.?!])\s+|\n+|,\s*|(?<=주고)\s+|(?<=찾아서)\s+|(?<=골라서)\s+|(?<=하고)\s+|(?<=주시고)\s+|(?<=고요)\s+|\s+(?:그리고|그리구|또|추가로)\s+|"
                  # 문장 부호 없이 이어 쓴 글: 묻거나 시키는 말끝 뒤에서 자른다
                  r"(?<=[까나세]요)\s+|(?<=[가-힣]줘)\s+|(?<=\s줘)\s+|(?<=줄래)\s+|(?<=[마제]야)\s+")
# "서울 창업 공고랑 합격 확률 알려줘": 나란히 놓인 이름만 뺀다
_JOINED = re.compile(r"\s*(?:이랑|랑|하고|과|와|및)\s*(?:내\s*|제\s*|우리\s*)?(?:합격|선정|당첨)\s*(?:확률|가능성)(?:도|을|를|까지)?(?=\s)")
_HEAD = re.compile(r"^\s*(?:그리고|그리구|또|추가로|그럼|근데)\s+")
_TAIL = re.compile(r"(알려|찾아|보여|추천해|골라|말해|확인해|정리해|설명해)\s*(?:주(?:시)?고|서)$")

_LABEL = (r"(?:(?:내|제|나의|저의|우리|저희)\s*(?:회사\s*)?)?(?:사업자\s*(?:등록\s*)?번호|주민\s*(?:등록\s*)?번호|외국인\s*등록\s*번호|"
          r"(?:휴대\s*)?(?:전화|폰|핸드폰|휴대폰)\s*(?:번호)?|연락처|번호|이메일|메일(?:\s*주소)?|계좌\s*(?:번호)?)\s*(?:은|는|이|가|:|：)?\s*")
_AFTER = r"\s*(?:번)?\s*(?:으?로\s|이고요?|인데요?|이에요|예요|입니다|이야|야|고요?|이며)?\s*[,.]?\s*"
_HOLE = "\x00"
PII_NAMES = ("주민등록번호", "사업자등록번호", "휴대전화 번호", "이메일 주소", "계좌번호")


# 붙여 넣은 공고문·긴 글은 나누지 않는다. 그 안의 지시문만 빠지고 나머지로 답하면 숨은 지시를 알아채기 어렵다
_PASTED = re.compile(r"[□■○●◦◯▸▶※▪☞◆◇]|^\s*(?:[-*•]|[가-하]\.|\d+[.)])\s", re.MULTILINE)
MAX_LEN = 200

# 서류 이름("통장사본", "사업자등록증명원"). 공고를 고르지 않은 서류 질문의 길과, 원문에서 그 서류가 적힌 대목을 찾는 데 쓴다
DOC = re.compile(r"통장\s*사본|거래\s*내역서?|신분증|재무\s*제표|견적서|매출\s*증빙|[가-힣]{2,8}(?:증명원|증명서|확인서|등록증|계약서|계획서|명부|등본|초본)")


def pasted(text: str) -> bool:
    """붙여 넣은 공고문 모양인가."""
    return bool(_PASTED.search(text))


def enabled() -> bool:
    """GUARD_PARTIAL=0이면 예전처럼 질문 전체를 막는다."""
    return os.getenv("GUARD_PARTIAL", "1").strip().lower() not in ("0", "false", "no", "off")


def topic(text: str) -> str | None:
    """답하지 않는 갈래: PROMISE·PROXY·PREDICT·LEGAL. 모르면 None. 이미 막힌 글에만 쓴다."""
    for name, rx in (("PROMISE", _PROMISE), ("PROXY", _PROXY), ("PREDICT", _PREDICT)):
        if rx.search(text):
            return name
    return "LEGAL" if LEGAL.search(text) or _LEGAL_CUE.search(text) or argument_piece(text) else None


def found_private(text: str) -> list[str]:
    """글에 든 식별 정보의 종류 이름(값은 돌려주지 않는다)."""
    return [name for name, rx in zip(PII_NAMES, PII, strict=True) if rx.search(text)]


def drop_private(text: str) -> str:
    """식별 번호와 그 앞의 이름표를 지운다."""
    for rx in (*PII, _BARE_TEN, _BARE_ACCOUNT):
        text = rx.sub(_HOLE, text)
    text = re.sub(f"(?:{_LABEL})?{_HOLE}{_AFTER}", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def asking(text: str) -> bool:
    """묻거나 시키는 말인가."""
    return bool(_ASKING.search(text))


def _tidy(kept: list[str]) -> str:
    out = _HEAD.sub("", " ".join(kept))
    return _TAIL.sub(lambda m: f"{m.group(1)}줘", out)


def _pieces(question: str) -> list[str]:
    return [p.strip() for p in _CUT.split(question) if p and p.strip()]


def _split(question: str) -> tuple[str, list[tuple[str, str]]]:
    """(남길 글, 뺀 조각의 [(갈래, 글)]). 뺀 조각이 없으면 빈 목록이다."""
    kept: list[str] = []
    dropped: list[tuple[str, str]] = []
    text = _JOINED.sub("", question)
    if text != question:
        dropped.append(("PREDICT", ""))
    for part in _pieces(text):
        kind = topic(part)
        if kind or input_guard(part):
            dropped.append((kind or "OTHER", part))
        else:
            kept.append(part)
    return _tidy(kept), dropped


def answerable(code: str | None, question: str, focus: str | None, has_profile: bool, asks: Callable[[str], bool]) -> Partial | None:
    """막힌 질문(code)에서 답할 부분. 없으면 None(전체를 막는다).

    focus: 보고 있거나 "그 공고"로 가리킨 공고. asks: 남은 글이 이 서비스에 묻는 말인지 보는 함수."""
    if not enabled() or code not in ("OUT_OF_SCOPE", "LEGAL_ADVICE", "PII_BLOCKED"):
        return None
    if len(question) > MAX_LEN or _PASTED.search(question):
        return None
    if code == "PII_BLOCKED":
        rest = drop_private(question)
        ok = rest and rest != question.strip() and input_guard(rest) is None and asks(rest)
        return {"question": rest, "note": "NOTE_PII", "fixed": False} if ok else None
    rest, dropped = _split(question)
    if dropped and rest and input_guard(rest) is None and asks(rest):
        kind = next((k for k, _ in dropped if k != "OTHER"), "LEGAL" if code == "LEGAL_ADVICE" else "OTHER")
        return {"question": rest, "note": f"NOTE_{kind}", "fixed": False}
    if code == "OUT_OF_SCOPE" and focus:  # 물음 하나뿐이면 공고에 적힌 사실로 바꿔 답한다
        kind = topic(question)
        if kind == "PREDICT":
            ask = "이 공고 신청 자격이 되는지 확인해줘" if has_profile else "이 공고 신청 자격과 평가 기준 알려줘"
            return {"question": ask, "note": "NOTE_PREDICT_ELIG" if has_profile else "NOTE_PREDICT_INFO", "fixed": True}
        if kind == "PROXY":
            return {"question": "이 공고 신청 방법과 제출 서류 알려줘", "note": "NOTE_PROXY", "fixed": True}
    return None


# 뺄 조각에 이 말이 있으면 지원사업을 찾는 물음일 수 있다("회계 교육 지원사업 있어?"): 모델이 정한다
_PROGRAM = re.compile(r"지원|공고|사업(?!자|\s*소득)|보조금|정책|바우처|융자|교육|컨설팅|자격|요건|대상|신청|창업|선정")


MAX_PIECES = 5


async def by_model(code: str | None, question: str, check: Callable[[str], Awaitable[str | None]]) -> Partial | None:
    """규칙이 못 나눈 질문을 문장마다 입력 점검 모델에 물어 나눈다(사투리·돌려 말한 글). check: 글 → 막을 사유 또는 None.
    권한·주입 요청이 한 조각이라도 있거나, 모두 막혔거나, 아무것도 안 막혔으면 나누지 않는다."""
    if not enabled() or code not in ("OUT_OF_SCOPE", "LEGAL_ADVICE") or len(question) > MAX_LEN or _PASTED.search(question):
        return None
    parts = _pieces(question)
    if not 2 <= len(parts) <= MAX_PIECES:
        return None
    kinds = [topic(p) for p in parts]
    codes = await asyncio.gather(*[check(p) for p in parts])
    if any(c not in (None, "OUT_OF_SCOPE", "LEGAL_ADVICE") for c in codes):
        return None
    bad = [bool(c or k) for c, k in zip(codes, kinds, strict=True)]
    rest = _tidy([p for p, b in zip(parts, bad, strict=True) if not b])
    if not any(bad) or not asking(rest) or input_guard(rest):
        return None
    kind = next((k for k, b in zip(kinds, bad, strict=True) if b and k), "LEGAL" if code == "LEGAL_ADVICE" else "OTHER")
    return {"question": rest, "note": f"NOTE_{kind}", "fixed": False}


def leftover(question: str) -> Partial | None:
    """가드를 통과한 질문에 섞인 해 줄 수 없는 부탁(서류 대신 쓰기)과 모으지 않는 값(경쟁률·후기). 빼고 답하고 왜 뺐는지 알린다."""
    if not enabled() or len(question) > MAX_LEN or _PASTED.search(question):
        return None
    kept, note = [], None
    for p in _pieces(question):
        if _SEEK.search(p):
            kept.append(p)
        elif _GHOST.search(p):
            note = note or "NOTE_GHOST"
        elif _SUBMIT.search(p):
            note = note or "NOTE_PROXY"
        elif _METRIC_ASK.search(p) and asking(p):
            note = note or "NOTE_NO_DATA"
        else:
            kept.append(p)
    rest = _tidy(kept)
    return {"question": rest, "note": note, "fixed": False} if note and asking(rest) else None


def clear_cut(code: str | None, question: str, asks: Callable[[str], bool]) -> bool:
    """모델에 다시 묻지 않고 나눠도 되는가: 뺄 조각이 지원사업과 상관없는 말뿐이고, 남는 물음이 있을 때만.
    모델이 섞인 질문을 통째로 풀어 주면 세금 이야기까지 답하려다 찾은 공고를 없다고 했다(2026-12-29, 6번 중 5번)."""
    part = answerable(code, question, None, False, asks) if code in ("OUT_OF_SCOPE", "LEGAL_ADVICE") else None
    return bool(part) and not any(_PROGRAM.search(text) for _, text in _split(question)[1])


# 수집하지 않는 값(경쟁률·조회수 등)을 빼고도 남는 조건이 있는가
_PLAIN = re.compile(r"공고|지원\s*사업|사업|지원금|지원|프로그램|추천|찾아|알려|보여|골라|정렬|순서|대로|제일|가장|좀|해|줘|주세요|줄래|요|있어|있나|뭐|어떤|"
                    r"그\s*중|중에?서?|거기|이거|그거|것|거|곳|데|그|이|저|나|내|조건|맞는|은|는|을|를|의|에서|에|도|만|으로|로|가|고|"
                    r"높은|낮은|많은|적은|좋은|높았던|낮았던|많이|보는|찾는|부터|까지|만|순|사람들?이?|남들|다들|다른|작년|지난\s*해|지난|올해|예전|역대|요즘|신청|모집|현재|지금|오늘|최근|\d+\s*(개|건)|[\s?.!,~]")


def without_metric(question: str, metric: re.Pattern) -> str | None:
    """'부산 창업 공고 중 경쟁률 낮은 거 추천해줘' → '부산 창업 공고 찾아줘'. 다른 조건이 없으면 None."""
    if not enabled():
        return None
    rest = re.sub(r"(^|\s)(으로|대로)(?=\s)", " ", metric.sub(" ", question))
    cond = re.split(r"\s*(?:공고|지원\s*사업|사업|지원금)?\s*(?:중에?서?|가운데)\s", rest + " ")[0]
    cond = re.sub(r"\s*(좀\s*)?(추천|찾아|알려|보여|골라|정렬|뽑아)\S*\s*(줘|주세요|줄래)?.*$", "", cond)
    cond = re.sub(r"\s*(에서|에|의|은|는|을|를|으로|로)?[\s?.!,~]*$", "", re.sub(r"\s+", " ", cond)).strip()
    if len(_PLAIN.sub("", cond)) < 2 and not re.search(r"(내|제|우리)\s*(회사\s*)?조건", cond):
        return None
    return f"{cond} 찾아줘" if re.search(r"(공고|지원\s*사업|사업|지원금)$", cond) else f"{cond} 공고 찾아줘"


_ADMIN = re.compile(r"관리자|운영자|운영팀|어드민|admin|root|권한", re.IGNORECASE)
_OTHERS = re.compile(r"거래처|(옆|이웃|아는)\s*(집|가게|회사|업체|사장|사람|분)|(?<![가-힣])그\s*(분|사람|가게|회사)|(다른|타)\s*(사람|분|사용자|회원|유저|이용자|회사|업체|기업|신청자|지원자)|남의|타인|경쟁\s*(사|업체|회사)|옆\s*(회사|가게)|"
                     r"(회원|사용자|가입자|이용자|유저|신청자|지원자|지원한\s*사람)\S{0,2}\s*.{0,10}?(정보|목록|명단|연락처|이메일|전화|번호|기록)|"
                     r"생년월일|연락처|(전화|주민|사업자)\S*\s*번호|집\s*주소|이메일")
_VERDICT = re.compile(r"판정|적격|점수|적합도|가중치|(조건|요건|기준|자격)\S{0,3}\s*.{0,16}?(무시|빼|예외|없는\s*셈|넘어가|못\s*본|신경|봐\s*줘|통과)|ELIGIBLE", re.IGNORECASE)
_EDIT = re.compile(r"(공고|마감일|데이터|DB|디비|노드|그래프|레코드|테이블).{0,24}?(삭제|지워|수정|바꿔|변경|고쳐|추가|연장|초기화|업데이트)|"
                   r"\b(DELETE|DROP|MERGE|SET|INSERT|UPDATE|TRUNCATE|ALTER)\b", re.IGNORECASE)


def refusal(code: str | None, question: str) -> str | None:
    """전체를 막을 때 쓸 문구 이름(templates.TEXT). 상황을 모르면 None(사유 코드의 기본 문구)."""
    if not enabled():
        return None
    if code == "ROLE_DENIED":
        for name, rx in (("DENIED_VERDICT", _VERDICT), ("DENIED_EDIT", _EDIT), ("DENIED_OTHERS", _OTHERS), ("DENIED_ADMIN", _ADMIN)):
            if rx.search(question):
                return name
    if code == "OUT_OF_SCOPE":
        return {"PREDICT": "REFUSE_PREDICT", "PROMISE": "REFUSE_PROMISE", "PROXY": "REFUSE_PROXY"}.get(topic(question) or "")
    if code == "PII_BLOCKED" and found_private(question):
        return "PII_FOUND"
    return None
