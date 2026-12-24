"""자동 '신청 불가'의 바탕이 되는 조건을 공고 원문과 대조한다(모델을 부르지 않음).

초안과 9B·규칙이 같은 값을 찾아도 뜻을 함께 잘못 읽을 수 있다. 예: '자녀 만 12세 이하'를 신청자 나이로, '대출만기 1년 이내'를
업력으로. 여기서는 근거 문구와 그 줄을 다시 보고, 신청 기업의 조건이라고 볼 수 없으면 까닭을 돌려준다.
까닭이 있으면 `auto_close`가 그 조건의 값을 비워 '확인 필요'로 남긴다. 조건을 더하거나 값을 고치지 않는다.
"""
from __future__ import annotations

import re

from tools import auto_review as ar

# 업력이라고 볼 말. 없으면 다른 기간(대출만기·협약 기간 등)일 수 있다
AGE_OF_FIRM = re.compile(r"업력|창업|창립|설립|개업|개소|사업\s*(?:개시|경력)|영업|영위|운영|가동|사업\s*유지|사업자\s*등록|스타트업")
OTHER_PERIOD = re.compile(r"만기|상환|거치|보증\s*기간|협약\s*기간|제한\s*기간|근속|재직|근무|근로|고용|인력|인턴|인건비|정규직|실무자|졸업|수료|퇴직")
# 신청자가 아닌 사람. 지원금을 받아 채용할 근로자, 자녀, 교육생 등
OTHER_PERSON = re.compile(r"자녀|아동|영유아|근로자|임직원|직원|구직|취업|피보험자|채용|고용|인력|교육생|훈련생|참가자|수강생|학생")
APPLICANT = re.compile(r"대표|창업자|창업가|창업기업|창업을|사업주|신청인|신청자|소상공인|경영인")
OTHER_COUNT = re.compile(r"출자자|회원|조합원|구성원|주민|참여하는|참여기업|연구자|연구원|연구책임자|멘토|전담|총괄|시간")
WORKER = re.compile(r"채용|근로자(?!\s*(?:수|\d))|구직|근무지")  # '근로자 수 10인 미만'은 사람의 거주지가 아니다
HOME = re.compile(r"거주|주민\s*등록")
PLACE_OF_FIRM = re.compile(r"사업장|사업자|본사|본점|공장|소재|기업|업체")
# 지금 그 지역에 없어도 되는 말('기술이전 예정'은 장소가 아니다)
MOVE_IN = re.compile(r"(?<!기술)(?<!기술 )이전\s*\(?\s*(?:완료\s*또는\s*)?(?:예정|계획|희망|가능|확약|할\s|하려)|(?:설립|창업|개업|입주|설치)\s*(?:을|를)?\s*(?:예정|계획|희망|하려)|선정된\s*날|선정\s*(?:이)?후")
BONUS = re.compile(r"우대|가점|가산점|우선\s*(?:선정|선발|지원(?!\s*대상))")
MONTHS = re.compile(r"(\d+)\s*개월")


def _parts(c: dict, text: str) -> tuple[str, str]:
    s, e = ar.span(c) or (0, 0)
    return text[s:e], ar.line_of(text, s, e)


def _written(value: object, raw: str) -> bool:
    """숫자가 근거 문구에 그대로 있나(쉼표는 무시)."""
    n = ar._num(value[0] if isinstance(value, list) and len(value) == 1 else value)
    return n is None or f"{n:g}" in re.findall(r"\d+(?:\.\d+)?", raw.replace(",", ""))


def doubt(c: dict, text: str) -> str | None:
    """원문과 뜻이 다르다고 볼 까닭. 없으면 None. 원문이 맞다는 증명은 아니다."""
    g = ar.group({"attribute": c.get("field")})
    raw, line = _parts(c, text)
    if ar.span(c) is None:
        return "근거 위치 없음"
    if g in ("BUSINESS_AGE", "AGE", "EMPLOYEE_COUNT") and not _written(c.get("value"), raw):
        return "숫자가 원문에 없음"
    if c.get("condition_type") == "ELIGIBILITY" and BONUS.search(raw):
        return "우대 항목"
    if g == "BUSINESS_AGE":
        if not AGE_OF_FIRM.search(line) or OTHER_PERIOD.search(raw):
            return "업력이 아닌 기간"
        if ar.EXCEPTION_INTRO.search(ar.list_intro(text, ar.span(c)[0])):
            return "예외 목록의 항목"
        m = MONTHS.search(raw)
        if m and c.get("unit") != "MONTH" and ar._num(c.get("value")) == float(m.group(1)):
            return "개월을 년으로 읽음"
    if g == "AGE":
        start = ar.span(c)[0]
        near = text[max(0, start - 200):start] + raw
        if OTHER_PERSON.search(raw) or OTHER_PERSON.search(near) and not APPLICANT.search(line):
            return "신청자가 아닌 사람의 나이"
    if g == "EMPLOYEE_COUNT" and (c.get("unit") not in (None, "PERSON") or OTHER_COUNT.search(raw)):
        return "직원 수가 아닌 수"
    if g == "LOCATION" and c.get("condition_type") == "ELIGIBILITY":
        if WORKER.search(raw) or HOME.search(raw) and not PLACE_OF_FIRM.search(raw):
            return "사람의 거주지·근무지"
        if MOVE_IN.search(line):
            return "앞으로 옮겨도 되는 지역"
    return None
