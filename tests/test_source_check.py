"""자동 '신청 불가' 원문 대조(tools/source_check.py) 시험. 문장은 실제 공고에서 나온 꼴이다."""
import pytest

from tools import auto_close as ac
from tools import source_check as sc


def _doubt(field, value, raw, text=None, unit=None, kind="ELIGIBILITY", op="LTE"):
    text = text or raw
    s = text.index(raw)
    return sc.doubt({"field": field, "value": value, "operator": op, "unit": unit, "condition_type": kind, "raw_text": raw,
                     "evidence_reference": {"start_char": s, "end_char": s + len(raw)}}, text)


@pytest.mark.parametrize("args,why", [
    (("REPRESENTATIVE_AGE", 12, "육아기 자녀(만 12세 이하)를 둔 근로자"), "신청자가 아닌 사람의 나이"),
    (("REPRESENTATIVE_AGE", 39, "만 39세 이하", "중소기업 임직원(만 39세 이하)"), "신청자가 아닌 사람의 나이"),
    (("BUSINESS_AGE", 1, "대출만기까지 1년 이내인 기업"), "업력이 아닌 기간"),
    (("BUSINESS_AGE", 6, "근로계약기간 만 6개월 이상", None, "MONTH"), "업력이 아닌 기간"),
    (("BUSINESS_AGE", 6, "영업 개시 후 6개월이 경과하지 않은 경우", None, "YEAR"), "개월을 년으로 읽음"),
    (("BUSINESS_AGE", 3, "창업 3년 미만의 중소기업", "다만, 아래의 어느 하나는 예외로 한다.\n가. 창업 3년 미만의 중소기업", "YEAR"), "예외 목록의 항목"),
    (("BUSINESS_AGE", 3, "개업년월일로 확인"), "숫자가 원문에 없음"),
    (("EMPLOYEE_COUNT", 5, "마을주민 출자자는 5명 이상", None, "PERSON"), "직원 수가 아닌 수"),
    (("BUSINESS_LOCATION", ["부산"], "채용일 기준 부산에 주민등록이 되어 있는 자"), "사람의 거주지·근무지"),
    (("BUSINESS_LOCATION", ["울산 남구"], "남구에서 창업을 희망하는"), "앞으로 옮겨도 되는 지역"),
    (("BUSINESS_LOCATION", ["강원"], "강원지역 내 사업장 보유", "강원지역 내 사업장 보유 및 이전 예정기업"), "앞으로 옮겨도 되는 지역"),
    (("BUSINESS_LOCATION", ["서울"], "서울 소재 기업 우대"), "우대 항목"),
])
def test_misread_conditions(args, why):
    assert _doubt(*args) == why


@pytest.mark.parametrize("args", [
    ("BUSINESS_LOCATION", ["울산"], "울산지역 소재 기업", "울산지역 소재 기업으로 당해연도 기술이전 예정 기업"),
    ("BUSINESS_LOCATION", ["대구"], "대구시 소재", "대구시 소재 제조업으로 박람회 참가를 희망하는 업체"),
    ("BUSINESS_LOCATION", ["양양군"], "양양군에 사업장과 주민등록을 두고 운영 중인"),
    ("BUSINESS_AGE", 6, "사업자등록한 지 6개월 경과한", None, "MONTH"),
    ("BUSINESS_AGE", 7, "업력 7년 이내", None, "YEAR"),
    ("REPRESENTATIVE_AGE", 39, "만 39세 이하", "소상공인 직원 채용 지원\n대표자가 만 39세 이하"),
    ("EMPLOYEE_COUNT", 10, "상시근로자 10인 미만", None, "PERSON"),
])
def test_plain_conditions_pass(args):
    assert _doubt(*args) is None


def test_no_position_is_doubt():
    assert sc.doubt({"field": "BUSINESS_AGE", "value": 7, "evidence_reference": {}}, "업력 7년") == "근거 위치 없음"


def test_auto_close_leaves_doubtful_value_unknown():
    from tests.test_auto_close import _cond, _pair, _values
    row, result, why = ac.close_row(*_pair("지원대상 : 남구에서 창업을 희망하는 기업", [_cond("c1", "BUSINESS_LOCATION", ["울산 남구"], "남구에서 창업을 희망하는")]))
    assert result == "자동 처리" and _values(row) == {"BUSINESS_LOCATION": None}
    assert why == {"원문과 다름(앞으로 옮겨도 되는 지역)": 1}
