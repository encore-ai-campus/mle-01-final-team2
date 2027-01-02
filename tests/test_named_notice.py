"""질문에 적힌 공고 이름을 알아보고 그 공고로 범위를 좁힌다(2026-12-31)."""
import asyncio

import pytest

from agent.agents.notice_qa import detect_intents, is_meta_question
from agent.named_notice import NoticeTitles
from agent.orchestrator import build_orchestrator, run_orchestrated

TITLES = {
    "A": "[경남] 함안군 2026년 소상공인 육성자금(이자) 지원계획 공고",
    "B": "[충북] 2026년 청년일자리도약장려금 사업 참여기업 모집 공고",
    "C": "[충남] 2026년 청년일자리도약장려금 사업 참여기업 모집 공고",
    "D": "2026년 M&A 활성화 지원사업 공고",
    "E": "2025년 M&A 활성화 지원사업 공고",  # 마감
    "F": "입주기업 모집",
    "G1": "2026년 같은 이름 수출 지원사업 공고",
    "G2": "2026년 같은 이름 수출 지원사업 공고",
    "H": "[우리금융그룹] 2027년 「디노랩 경남/부산센터 통합 엑셀러레이팅」민간전문운영사 모집공고",
    "J": "2026년 창업 멘토링 지원사업 안내",
    "K": "[전남] 2026년 디지털 전환 지원사업 신청ㆍ접수 공고",
    "I": "[부산] 2026년 식품안심 융자사업 계획 공고",
}
T = NoticeTitles(lambda: TITLES.items(), lambda n: n != "E")


def found(q):
    r = T.find(q)
    return r and (r["notice_id"], r["question"])


@pytest.mark.parametrize("q, want", [
    (f"경상남도에서 접수하는 ‘{TITLES['A']}’, 신청은 언제까지 받지?", ("A", "이 공고, 신청은 언제까지 받지?")),
    (f"{TITLES['A']}은 언제 마감돼?", ("A", "이 공고는 언제 마감돼?")),
    ("함안군 2026년 소상공인 육성자금(이자) 지원계획 서류 뭐 내?", ("A", "이 공고 서류 뭐 내?")),
    ("2026 년 M&A활성화 지원사업 공고 신청 방법 알려줘", ("D", "이 공고 신청 방법 알려줘")),
    (f"고용노동부에서 신청을 받는 「{TITLES['B']}」의 선정 절차", ("B", "이 공고의 선정 절차")),
    ("충남 2026년 청년일자리도약장려금 사업 참여기업 모집 공고 서류 알려줘", ("C", "이 공고 서류 알려줘")),
    (f"고용노동부가 신청을 접수하는 {TITLES['B']}에서는 어떻게 뽑아?", ("B", "이 공고에서는 어떻게 뽑아?")),
    ("부산 2026년 식품안심 융자사업 계획 첨부할 서류가 있나요?", ("I", "이 공고 첨부할 서류가 있나요?")),
    ("2026년 M&A 활성화 지원사업 한도가 얼마인지 알 수 있을까요?", ("D", "이 공고 한도가 얼마인지 알 수 있을까요?")),
    ("2026년 창업 멘토링 지원사업 선정 절차", ("J", "이 공고 선정 절차")),
    ("[전남] 2026년 디지털 전환 지원사업 평가 기준", ("K", "이 공고 평가 기준")),
    (f"경상북도에서 받는 {TITLES['D']} 마감일", ("D", "이 공고 마감일")),
    (f"{TITLES['H']}에서 지원금이 얼마야?", ("H", "이 공고에서 지원금이 얼마야?")),
    (f"저는 카페를 운영하는데 {TITLES['D']} 신청할 수 있나요?", ("D", "저는 카페를 운영하는데 이 공고 신청할 수 있나요?")),
    (f"우리 회사가 신청한 {TITLES['D']} 결과 발표 언제야?", ("D", "우리 회사가 신청한 이 공고 결과 발표 언제야?")),
])
def test_named_notice_is_chosen(q, want):
    assert found(q) == want


@pytest.mark.parametrize("q", [
    "소상공인 육성자금 있어?",
    f"{TITLES['E']} 서류 알려줘",  # 마감된 공고
    f"{TITLES['G1']} 서류 알려줘",  # 이름이 같은 공고가 둘
    "2026년 청년일자리도약장려금 사업 참여기업 모집 공고 서류 알려줘",  # 충북인지 충남인지 모른다
    f"{TITLES['A']}이랑 {TITLES['D']} 지원금 비교해줘",
    "입주기업 모집 서류 알려줘",
    f"{TITLES['D']} 말고 다른 지원사업 있어?",
    f"{TITLES['D']}랑 비슷한 사업 알려줘",
    "부산 2026년 식품안심 융자사업 계획 2차 공고 마감일",
    "서울에서 하는 2026년 식품안심 융자사업 계획 공고 서류 알려줘",  # 다른 지역
    "2026년 식품안심 융자사업 계획 같은 사업 있어?",
    "2026년 식품안심 융자사업 계획 공고 있어?",
    "",
])
def test_unclear_name_is_left_alone(q):
    assert found(q) is None


def test_question_words_inside_the_name_are_not_the_question():
    q = f"경상남도에서 접수하는 ‘{TITLES['A']}’, 신청은 언제까지 받지?"
    assert not is_meta_question(q) and is_meta_question(T.find(q)["question"])


@pytest.mark.parametrize("q, want", [
    ("이 공고는 어떤 절차로 선정하는 거지?", "evaluation"), ("이 공고는 어떤 과정을 거쳐 뽑아?", "evaluation"),
    ("선정이 어떤 순서로 진행되지?", "evaluation"), ("참여기업을 어떻게 뽑아요?", "evaluation"),
    ("이 공고는 어떤 방법으로 신청하면 되나요?", "apply_method"),
])
def test_other_ways_to_ask(q, want):
    assert want in detect_intents(q)


@pytest.mark.parametrize("q", ["어떤 기준으로 지원받을 수 있어?", "어떤 방법으로 지원 대상을 확인해?", "신청 자격이 뭐야?", "선정되면 어떤 방식으로 지원받아?"])
def test_eligibility_question_is_not_a_procedure(q):
    assert not {"evaluation", "apply_method"} & set(detect_intents(q))


def ask(q, **req):
    seen = []

    def runner(name):
        async def run(r):
            seen.append((name, r))
            yield {"type": "done", "outcome": "answered", "reason_code": None}
        return run

    app = build_orchestrator({n: runner(n) for n in ("eligibility", "notice_qa", "definition", "graph_query")}, answer_check=False, find_title=T.find)

    async def go():
        return [e async for e in run_orchestrated(app, {"question": q, **req})]
    return seen, asyncio.run(go())


def test_orchestrator_scopes_to_the_named_notice():
    seen, ev = ask(f"경상남도에서 접수하는 ‘{TITLES['A']}’에 내야 하는 서류가 뭐야?")
    assert [n for n, _ in seen] == ["notice_qa"]
    assert seen[0][1]["notice_ids"] == ["A"] and seen[0][1]["question"] == "이 공고에 내야 하는 서류가 뭐야?"
    assert next(e for e in ev if e["type"] == "route")["resolved_notice_ids"] == ["A"]


def test_eligibility_question_judges_the_named_notice():
    seen, _ = ask(f"저는 카페를 운영하는데 {TITLES['D']} 신청할 수 있나요?")
    assert seen[0][0] == "eligibility" and seen[0][1]["notice_id"] == "D"


def test_notice_on_screen_wins():
    seen, _ = ask(f"{TITLES['A']} 서류가 뭐야?", notice_id="B")
    assert seen[0][1]["notice_ids"] == ["B"]


SHORT = {
    "BIZINFO:1": "[서울] 관악구 2027년 상반기 중소기업육성기금 융자지원 계획 공고",
    "BIZINFO:2": "[서울] 강남구 2026년 중소기업육성기금 융자지원 계획 공고",  # 마감
    "BIZINFO:3": "2027년 상반기 서울 신촌 청년푸드스토어 청년창업가 모집 공고",
    "KSTARTUP:3": "2027년 상반기 신촌 청년푸드스토어 청년창업가 모집 공고",  # 같은 공고가 두 곳에 올라왔다
    "KSTARTUP:4": "2027년 상반기 광진경제허브센터 신규 입주기업 모집 공고",
    "BIZINFO:5": "2027년 농림축산식품부 연구개발사업 시행계획 통합 공고",
    "BIZINFO:6": "2027년 1차 수성알파시티 통신망 서비스 지원 대상 기업 모집 공고",
}
ST = NoticeTitles(lambda: SHORT.items(), lambda n: n != "BIZINFO:2")


@pytest.mark.parametrize("q, nid, want", [
    ("관악구 중소기업육성기금 융자 한도와 금리 알려줘", "BIZINFO:1", "이 공고 융자 한도와 금리 알려줘"),
    ("신촌 청년푸드스토어 제출 서류 알려줘", "BIZINFO:3", "이 공고 제출 서류 알려줘"),
    ("신촌 청년푸드스토어는 언제 마감돼?", "BIZINFO:3", "이 공고는 언제 마감돼?"),
    ("창업 2년 차인데 신촌 청년푸드스토어 신청할 수 있어?", "BIZINFO:3", "창업 2년 차인데 이 공고 신청할 수 있어?"),
    ("광진경제허브센터 제출 서류", "KSTARTUP:4", "이 공고 제출 서류"),
])
def test_shortened_name_is_chosen(q, nid, want):
    assert ST.find(q) == {"notice_id": nid, "question": want}


@pytest.mark.parametrize("q", [
    "강남구 중소기업육성기금 융자 한도 알려줘",  # 모집 중인 것은 관악구뿐이다
    "중소기업육성기금 금리 알려줘",  # 어느 구인지 모른다
    "2026년 관악구 중소기업육성기금 한도",  # 지난해 공고
    "수성알파시티 통신망 2차 마감일",
    "부산 청년푸드스토어 서류",
    "관악구에서 융자 받고 싶어",
    "신촌 청년푸드스토어랑 광진경제허브센터 비교해줘",
    "신촌 청년푸드스토어 말고 다른 사업 알려줘",
    "농림축산식품부 소관 사업 리스트업 부탁",
])
def test_shortened_name_is_not_guessed(q):
    assert ST.find(q) is None
