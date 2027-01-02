"""공고를 고르지 않고 신청서 칸에 무엇을 적을지 묻는 말(2027-01-02).

운영에서 "매출이 아직 없는데 신청서에 0원이라고 적어도 되나요?"에 관련 없는 공고들의 매출 배점을 15초 동안 길게 나열했다.
"""
import asyncio

import pytest

from agent.orchestrator import asks_form_value, build_orchestrator

ASKS = [
    "매출이 아직 없는데 신청서에 0원이라고 적어도 되나요?",
    "작년 매출이 0원이면 신청서에 그대로 0이라고 쓰면 돼?",
    "창업한 지 얼마 안 돼서 매출이 없는데 매출액 칸은 비워 둬도 되나요?",
    "직원이 없으면 상시근로자 수에 0명으로 적으면 되나요?",
    "사업계획서에 아직 특허가 없으면 없음이라고 써도 될까요?",
    "신청서 매출란에 뭐라고 적어야 해요? 아직 매출이 없어요",
    "지원서에 해당 없는 칸은 빈칸으로 내도 되나요",
]
OTHERS = [
    "매출이 없어도 신청할 수 있는 공고 있어?",
    "매출이 아직 없는데 신청할 수 있어?",
    "신청서 어디서 받아?",
    "신청서는 어떻게 작성해?",
    "사업계획서 양식 어디 있어?",
    "제출 서류 알려줘",
    "소상공인이라고 하면 매출이 얼마 이하야?",
    "상시근로자 수가 뭐야?",
    "매출 0원인 기업도 받을 수 있는 지원금 찾아줘",
    "사업자등록증 대신 증명원을 내도 되나요?",
    "매출이 0원인데 지원 한도가 어떻게 되나요?",
    "사업계획서의 시장성 항목을 어떻게 쓰면 좋을지 예시와 작성 요령을 알려주세요",
    "내 대신 신청서 내달라는 건 아니고, 빈칸마다 뭘 적어야 하는지 순서대로 알려줘",
    "신청서에 도장 안 찍어도 되나요?",
]


@pytest.mark.parametrize("q", ASKS)
def test_form_value_question_is_found(q):
    assert asks_form_value(q)


@pytest.mark.parametrize("q", OTHERS)
def test_other_questions_go_on_as_before(q):
    assert not asks_form_value(q)


def _ask(q, **kw):
    called = []

    async def qa(req):
        called.append(req)
        yield {"type": "token", "text": "공고 글에서 찾은 답"}
        yield {"type": "done", "outcome": "answered", "reason_code": None}

    from agent.orchestrator import run_orchestrated

    async def go():
        g = build_orchestrator({"eligibility": qa, "notice_qa": qa, "definition": qa, "graph_query": qa}, None)
        return [e async for e in run_orchestrated(g, {"question": q, **kw})]

    ev = asyncio.run(go())
    return "".join(e["text"] for e in ev if e["type"] == "token"), ev[-1], called


def test_fixed_reply_without_a_notice():
    text, done, called = _ask(ASKS[0])
    assert not called and done["outcome"] == "answered"
    assert "사실대로" in text and "이 공고에 질문" in text


def test_chosen_notice_is_still_read():
    _, _, called = _ask(ASKS[0], notice_id="BIZINFO:1")
    assert called
