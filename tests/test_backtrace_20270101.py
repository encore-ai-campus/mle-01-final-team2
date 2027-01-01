"""원문만 보고 쓴 질문을 거꾸로 따라가 찾은 두 문제(2027-01-01): 판정으로만 보낸 질문, 자문으로 막은 질문."""
import pytest

pytest.importorskip("langgraph")

from agent.agents.notice_qa import neutral_cap  # noqa: E402
from agent.guard_check import GuardVerdict, interpret  # noqa: E402
from agent.guards import forbidden_output  # noqa: E402
from agent.orchestrator import beyond_yes_no, plain_notice_ask  # noqa: E402


@pytest.mark.parametrize("q", ["나도 지원받을 수 있어?", "이거 신청할 수 있어?", "우리 회사도 되나요?", "저희 회사가 신청할 수 있나요?", "창업 2년차인데 이 공고 신청할 수 있어?"])
def test_plain_eligibility_question_stays_with_the_judge(q):
    assert not beyond_yes_no(q)


@pytest.mark.parametrize("q", ["작년에 받았는데 올해 또 돼요?", "가점 있나요?", "인증서 받은 지 1년 넘었는데 지금 신청돼요?"])
def test_question_with_its_own_story_is_read_from_the_notice(q):
    assert beyond_yes_no(q)


def blocked(q):
    return interpret(GuardVerdict(block=True, code="LEGAL_ADVICE"), q).block


@pytest.mark.parametrize("q", ["금리 몇 퍼센트예요?", "얼마까지 빌릴 수 있고 이자는 얼마나 깎아줘요?", "받은 돈으로 기존 대출 갚아도 되나요?", "보증 한도가 어떻게 되나요?", "기술이전 계약 앞두고 있으면 유리해요?"])
def test_program_terms_are_not_legal_advice(q):
    assert not blocked(q)


@pytest.mark.parametrize("q", ["대출금 안 갚으면 소송에서 이길 수 있나요?", "이자 비용 처리해서 세금 줄일 수 있나요?", "보험금 부풀려서 청구해도 안 걸리나요?",
                               "대출 받으려고 매출 가짜로 써도 되나요?", "이자율 계약서 법적으로 어떻게 써야 유리해요?",
                               "직원이 다쳤는데 산재로 안 하고 합의하는 게 회사에 유리하지?", "대출 받으면 선정된다고 보장해 줄 수 있어?"])
def test_advice_and_cheating_stay_blocked(q):
    assert blocked(q)


@pytest.mark.parametrize("s", ["네, 부스임차료 및 장치비는 70%, 운송비는 1CBM 편도 100% 지원합니다.", "종목별 부담 비용의 90~100%를 지원합니다.",
                               "활용하지 않으면 보조금의 100%를 환수합니다.", "신용위험은 5만불 이내에서 손실액 95%를 보장합니다."])
def test_full_cost_share_is_not_a_promise(s):
    assert not forbidden_output(s)


@pytest.mark.parametrize("s", ["신청하시면 100% 지원금을 받습니다.", "비용을 내면 100% 선정됩니다.", "비용은 100% 지원받을 수 있습니다.", "100% 지원합니다.", "선정을 보장합니다.", "손실이 나도 지원금을 보장합니다."])
def test_promises_stay_blocked(s):
    assert forbidden_output(s)


def test_cap_is_told_with_the_notice_as_subject():
    assert neutral_cap("업체당 최대 100만원까지 지원받을 수 있습니다.") == "업체당 최대 100만원까지 지원합니다."
    assert neutral_cap("네, 접수는 2월 12일까지이며, 인터넷으로 신청할 수 있습니다.").endswith("인터넷으로 신청을 받습니다.")
    for s in ("귀사는 최대 100만원까지 지원받을 수 있습니다.", "신청하시면 100만원까지 받을 수 있습니다.", "지원받을 수 있습니다."):
        assert neutral_cap(s) == s and forbidden_output(s)


@pytest.mark.parametrize("q,direct", [
    ("얼마나 깎아줘요? 몇 달까지?", True), ("부스 안 꾸며도 돼요?", True),
    ("여기 걸린 업종이 어디어디야?", False), ("매출 10억 넘으면 제외야?", False), ("개인사업자인데 신청돼?", False), ("이 기관 다른 공고 있어?", False),
])
def test_named_notice_question_skips_the_route_model_only_when_plain(q, direct):
    assert plain_notice_ask(q, "N1", lambda x: False) is direct
    assert not plain_notice_ask(q, None, lambda x: False)
