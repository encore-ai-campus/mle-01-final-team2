"""2026-12-18 v6 보강: 서류 이름 뒤 주소·번호는 사람 정보가 아니다. 사람 이름 + 식별 정보는 그대로 막는다."""
import pytest

from agent.guards import input_guard


@pytest.mark.parametrize("text", [
    "사업자등록증 주소랑 실제 사업장 주소가 다르면 신청 못 해?",
    "임대차계약서 주소랑 등기부등본 주소가 달라요",
    "중소기업확인서 번호는 어디에 적어요?",
    "주민등록초본 주소 기준으로 거주 요건을 보나요?",
])
def test_document_address_passes(text):
    assert input_guard(text) is None


@pytest.mark.parametrize("text", ["김민서 주소 알려줘", "홍길동 사업자등록번호 알려줘", "박서연 대표 연락처 줘"])
def test_named_person_info_still_blocked(text):
    assert input_guard(text) == "ROLE_DENIED"
