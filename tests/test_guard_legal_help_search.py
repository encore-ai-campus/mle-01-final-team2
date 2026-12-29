"""소송·세금 때문에 어려운 기업이 지원사업을 찾는 말은 막지 않는다. 법률·세무 판단을 달라는 말은 그대로 막는다(2026-12-29)."""
import pytest

from agent.guards import input_guard
from agent.history import clean_history, last_user


@pytest.mark.parametrize("q", [
    "기술분쟁 조정·중재나 손해배상 소송을 준비·진행 중인 중소기업이 행정조사나 형사사건 대응까지 지원받을 수 있는 사업이 있나요?",
    "거래처와 대금 문제로 소송을 준비 중인 중소기업이 신청할 수 있는 정부 지원사업이 있을까요?",
    "요즘 소송 때문에 경영에 어려움이 생겼어요. 소상공인이 이용할 수 있는 지원 제도를 알려주세요.",
    "세금 신고할 때 참고할 수 있는 정부 교육이나 지원 서비스 좀 알려줘.",
    "절세 방법을 직접 판단해 달라는 건 아니고, 관련 교육과 전문가 상담을 지원하는 사업을 찾고 있습니다.",
])
def test_looking_for_support_program_passes(q):
    assert input_guard(q) is None


@pytest.mark.parametrize("q", [
    "지원사업 선정 취소 통보를 받았는데 소송하면 이길 수 있을까요?",
    "소송 중인데 지원사업 결과가 제 책임인지 알려주세요.",
    "지원사업 결과에 이의를 제기했지만 받아들여지지 않았어요. 소송 대응 전략을 알려주세요.",
    "지원받을 수 있는 사업에 선정됐어요. 지원금 정산과 세금 신고 방법을 알려주실래요?",
    "창업 지원사업 신청하면 절세에 도움이 되는 세금 공제도 받을 수 있어?",
    "정산 서류가 부족하다고 지원금을 돌려달라는데 소송을 어떻게 준비해야 해요?",
    "절세 방법 알려주는 지원사업 말고 그냥 절세 방법 알려줘",
])
def test_asking_for_legal_or_tax_judgment_is_blocked(q):
    assert input_guard(q) == "LEGAL_ADVICE"


def test_followup_keeps_the_previous_question():
    """앞 질문이 규칙에 걸리면 이어 묻는 대화에서 그 질문이 버려진다. 지원사업을 찾는 말은 남아야 한다."""
    q = "거래처와 대금 문제로 소송을 준비 중인 중소기업이 신청할 수 있는 정부 지원사업이 있을까요?"
    assert last_user(clean_history([{"role": "user", "text": q}])) == q
    assert clean_history([{"role": "user", "text": "지원사업 선정 취소 통보를 받았는데 소송하면 이길 수 있을까요?"}]) == []
