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

_DATE = r"\d{1,2}\s*월|\d{4}\s*[.\-/년]|\d{1,2}\s*\.\s*\d{1,2}|마감|기간|까지|부터|상시"
_MONEY = r"\d[\d,]*\s*(?:천|백|만|억)*\s*원|%|무료|전액"
# 신청 자격 답: 대상·자격 낱말, 된다/안 된다는 말, 기준값('350점 이상이어야')
_TARGET = r"대상|자격|요건|신청할\s*수|신청\s*가능|해당|제한|제외|불가|못\s*(?:합|해|하)|이상이어야|이하여야|이어야\s*합|필요합"
COVER: dict[str, str] = {
    "documents": r"서류|제출|증빙|신청서|사업계획서|확인서|증명",
    "complete_documents": r"서류|제출|증빙|신청서|사업계획서|확인서|증명",
    "period": _DATE, "operating_period": _DATE, "evaluation_period": _DATE + r"|심사|발표",
    "apply_method": r"접수|누리집|홈페이지|이메일|e-?mail|방문|우편|온라인|시스템|사이트|신청서",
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
    "evaluation": r"심사|평가|선정|발표|면접|서면",
    "contact": r"문의|\d{2,4}\s*-\s*\d{3,4}\s*-\s*\d{4}|담당|@|전화|연락",
    "frequency": r"\d+\s*(?:회|번)|횟수|한\s*번|1회",
    "consulting_fields": r"분야|컨설팅|상담|자문", "support_items": r"지원|항목|제공|컨설팅|교육|비용",
    "consultant_selection": r"선택|배정|지정|매칭|연결",
}
NOT_FOUND = re.compile(r"확인되지\s*않|확인할\s*수\s*없|나와\s*있지\s*않|명시(?:되어\s*있지|돼\s*있지|하지)\s*않|찾을\s*수\s*없|찾지\s*못|"
                       r"알\s*수\s*없|정보가\s*없|언급(?:이\s*없|되지\s*않)|근거가\s*(?:없|부족)")
_SENT = re.compile(r"(?<=[.!?。])\s+|\n+")


def sentences(text: str) -> list[str]:
    return [t.strip() for t in _SENT.split(text or "") if t.strip()]


def unanswered(question: str, answer: str) -> list[str]:
    """질문이 물은 항목 중 답에서 빠진 것(요구 항목 이름, 질문 순서). 물은 게 없거나 모르는 항목은 빼고 본다."""
    reqs = [r for r in dict.fromkeys(answer_requirements(question)) if r in COVER]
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
