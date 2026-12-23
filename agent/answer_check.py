"""답변 품질 자기점검(명세 G7, 2026-12-13, 팀 검토 전): 질문이 물은 항목 중 답에서 빠진 것을 규칙으로 찾는다.

- 무엇을 물었나: notice_qa의 answer_requirements(질문 → 요구 항목, 예: documents·period·contact)를 그대로 쓴다.
- 답에 있나: 항목마다 '답했다고 볼 만한 말'(서류 → 서류·제출, 기간 → 날짜·마감 …)이 든 문장이 있고,
  그 문장이 '확인되지 않음·나와 있지 않음' 같은 못 찾았다는 말이 아니면 답한 것으로 본다.
- 판단은 보수적이다: 느슨한 표지(예: '신청')도 답으로 친다. 그래서 다시 찾기는 답이 그 항목을 아예 다루지 않았거나
  못 찾았다고 말한 경우에만 걸린다. 모델 호출은 없다.
- 오케스트레이터 reflect가 이 결과로 notice_qa를 한 번 더(빠진 항목 위주로) 부른다. ORCH_ANSWER_CHECK=1일 때만(기본 끔).
"""
from __future__ import annotations

import re

from .agents.notice_qa import REQUIREMENT_LABELS, answer_requirements
from .guards import CITATION, normalize_citations

# "최대 1억 원까지"는 날짜가 아니다: 까지·부터는 날·시각 뒤에 붙은 것만 본다(2026-12-23)
_DATE = r"\d{1,2}\s*월|\d{4}\s*[.\-/년]|(?<![\d.])\d{1,2}\s*\.\s*\d{1,2}(?![\d.]*\s*(?:%|퍼센트|배|점|억|만))|마감|기간|(?:일|시|월|때|소진)\s*(?:까지|부터)|상시|수시|\d+\s*(?:개월|일|년)\s*(?:이내|동안|간)"
_MONEY = r"\d[\d,]*\s*(?:천|백|만|억)*\s*원|%|무료|전액"
# 신청 자격 답: 대상·자격 낱말, 된다/안 된다는 말, 기준값('350점 이상이어야')
_TARGET = r"대상|자격|요건|신청할\s*수|신청\s*가능|해당|제한|제외|불가|못\s*(?:합|해|하)|이상이어야|이하여야|이어야\s*합|필요합"
COVER: dict[str, str] = {
    "documents": r"서류|제출(?!원)|증빙|신청서|사업계획서|확인서|증명",
    "complete_documents": r"서류|제출(?!원)|증빙|신청서|사업계획서|확인서|증명",
    "period": _DATE, "operating_period": _DATE, "evaluation_period": _DATE + r"|심사|발표",
    # 신청서는 서류 이름이라 신청 방법을 답한 것으로 보지 않는다(2026-12-23)
    "apply_method": r"접수|누리집|홈페이지|이메일|e-?mail|방문|우편|온라인|시스템|사이트|통해|창구|플랫폼|포털|제출(?:$|하|합|해)|등록(?:$|하|합|해)|신청(?:하|합|해)",
    "online": r"온라인|누리집|홈페이지|사이트|시스템|이메일|방문|우편",
    "benefit": _MONEY + r"|지원\s*(?:금|액|내용|규모)|한도",
    "amount_limit": _MONEY + r"|한도|최대",
    "cost": _MONEY + r"|부담|비용", "rent_cost": _MONEY + r"|임대료", "management_cost": _MONEY + r"|관리비",
    # 자부담: 지원 금액(원)만 말한 답은 자부담을 답한 것이 아니다(2026-12-17, 팀 검토 전). 비율·부담 낱말이 있어야 한다
    "cost_share": r"%|비율|자부담|부담",
    "interest": r"%|금리|이자", "repayment": r"\d+\s*(?:년|개월)|상환|거치",
    "age": r"\d+\s*세|나이|연령|청년|만\s*\d+", "business_age": r"\d+\s*(?:년|개월)|업력|창업\s*(?:후|이내|전)|예비",
    "region": r"서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|충청|전북|전남|전라|경북|경남|경상|제주|전국|소재|지역|도내|시내|관내",
    "target": _TARGET,
    "eligibility_context": _TARGET,
    "exclusion": r"제외|불가|제한|안\s*됩|없습",
    "evaluation": r"심사|평가(?!원)|발표(?!회)|면접|서면|선착순|추첨|선정\s*(?:절차|방법|기준|방식)|선정(?:합|됩|하|되)",
    "contact": r"문의|\d{2,4}\s*-\s*\d{3,4}\s*-\s*\d{4}|담당(?!자)|@|전화|연락",
    "frequency": r"\d+\s*(?:회|번)|횟수|한\s*번|1회",
    "consulting_fields": r"분야|컨설팅|상담|자문", "support_items": r"지원|항목|제공|컨설팅|교육|비용",
    "consultant_selection": r"선택|배정|지정|매칭|연결",
}
NOT_FOUND = re.compile(r"확인되지\s*않|확인할\s*수\s*없|나와\s*있지\s*않|명시(?:되어\s*있지|돼\s*있지|하지)\s*않|찾을\s*수\s*없|찾지\s*못|"
                       r"알\s*수\s*없|정보가\s*없|언급(?:이\s*없|되지\s*않)|근거가\s*(?:없|부족)")
_SENT = re.compile(r"(?<=[.!?。])\s+|\n+")


# answer_requirements는 검색 의도까지 정하므로 그대로 두고, 답 점검에서만 구어체로 물은 항목을 더 알아본다
# (2026-12-23 새 문항 측정: 돌려 물은 10건을 하나도 못 잡았다. 팀 검토 전)
ASKED: list[tuple[str, re.Pattern]] = [(name, re.compile(pat)) for name, pat in (
    ("documents", r"준비물|(?:준비|구비|챙겨|챙길|챙기|갖춰|떼어?|뽑아).{0,6}(?:해야|하면|할|가야|야|것|거|서류)|(?:서류|종이|준비).{0,6}(?:뭐|뭘|무엇)|(?:필요한|구비|제출|신청)\s*서류|(?:뭘|뭐|무엇을|무슨\s*서류).{0,10}(?:내야|내면|제출|준비|챙|가져)"),
    ("apply_method", r"(?:어디|누구|어느\s*(?:곳|사이트|기관))\S{0,3}\s*(?:에다\s*)?.{0,8}(?:내면|내야|내나|내요|넣|접수|신청|제출|보내)|(?:접수|신청|제출)\S{0,2}\s*(?:창구|장소|처|경로|방법|방식)|(?:접수|신청|제출|등록|신청서)(?:은|는)?\s*(?:어디|어떻게|어떤\s*경로|누구)|(?:우편|방문|온라인|메일)\S{0,4}\s*.{0,12}(?:부치|보내|내는\s*건|내야|들고|되나|돼요|가능)"),
    ("period", r"며칠|언제\s*(?:까지|부터|마감)|(?:접수|신청|모집|제출)\S{0,2}\s*(?:기간|기한|마감|날짜|시작)|마감\s*(?:일|날|시각|시간|날짜|언제)|기한"),
    ("contact", r"(?:물어볼|물어보|문의할|연락할|전화할)\s*(?:데|곳|번호|려면)|누구\S{0,2}\s*(?:연락|문의|전화)|(?:상담|문의|안내|받을)\S{0,2}\s*번호|어디\S{0,2}\s*(?:전화|연락|문의|물어)|문의(?:처|\s*전화|\s*번호)|연락처|전화번호|담당\s*(?:부서|자)"),
    ("benefit", r"얼마(?!나\s*(?:걸|오래|남)).{0,10}(?:주|줘|줍|대\s*주|대줘|보태|지원|받|빌|나오|나와)|(?:지원금|보조금|사업비|한도|지원\s*(?:금액|규모))\S{0,2}\s*(?:은|는|이|가)?\s*(?:얼마|몇|최대|어떻게|규모|액수)|지원금\s*(?:규모|액)|최대\s*얼마"),
    ("cost_share", r"(?:우리|저희|제|내|자기|본인|회사|기업|업체)\S{0,3}\s*(?:회사\S{0,2}\s*)?(?:직접\s*)?(?:돈|비용|부담)\S{0,3}\s*.{0,8}(?:얼마|몇|비율|퍼센트|%|내|들)|(?:회사|기업|업체|저희|우리)(?:가|도|에서)\s*.{0,6}(?:내야|부담)|자부담|자비|(?:보태|부담해|내)야\s*.{0,12}(?:몇|얼마|비율)"),
    ("evaluation", r"(?:합격|선발|선정|심사|평가|뽑)\S{0,4}\s*.{0,10}(?:어떤|어떻게|방식|단계|절차|기준|과정|가려|가리)|(?:어떻게|어떤\s*(?:식|기준)|뭘\s*보고|무슨\s*기준).{0,10}(?:뽑|골라|고르|가려|가리|선정|선발|심사|평가)"),
)]


def asked(question: str) -> list[str]:
    """질문이 물은 항목. notice_qa의 요구 항목에 구어체로 물은 것을 더한다."""
    q = question or ""
    return list(dict.fromkeys([*answer_requirements(q), *(n for n, pat in ASKED if pat.search(q))]))


def sentences(text: str) -> list[str]:
    # 근거 표시([…@p1:0])의 @·숫자를 답으로 세지 않는다(2026-12-23)
    return [t for t in (CITATION.sub(" ", normalize_citations(x)).strip() for x in _SENT.split(text or "")) if t]


def unanswered(question: str, answer: str) -> list[str]:
    """질문이 물은 항목 중 답에서 빠진 것(요구 항목 이름, 질문 순서). 물은 게 없거나 모르는 항목은 빼고 본다."""
    reqs = [r for r in dict.fromkeys(asked(question)) if r in COVER]
    sents = sentences(answer)
    missing = []
    for r in reqs:
        pat = re.compile(COVER[r], re.IGNORECASE)
        if not any(pat.search(s) and not NOT_FOUND.search(s) for s in sents):
            missing.append(r)
    return missing


def focus_question(question: str, missing: list[str]) -> str:
    """다시 찾을 때 쓰는 질문. 원래 질문에 빠진 항목 이름만 덧붙인다(검색어 확장, 새 사실을 넣지 않는다)."""
    labels = ", ".join(REQUIREMENT_LABELS.get(m, m) for m in missing)
    return f"{question} ({labels})"
