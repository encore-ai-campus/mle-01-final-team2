"""해가 지났는데 마감일이 없는 공고는 빼지 않고 올해 공고 뒤로 보낸다."""
from datetime import date

import pytest

from agent.graph import BROWSE_PROMPT, intro_line
from api.services.notices import NoticeService
from tests.test_region_filter import fake_engine, notice
from tools.graphrag.clock import past_year
from tools.graphrag.evaluator import Profile

NOW = date(2027, 1, 2)


@pytest.mark.parametrize("title,deadline,expected", [
    ("2026년 스타트업 법률지원사업 모집 공고", None, True),
    ("2026년 스타트업 법률지원사업 모집 공고", "2027-01-29", False),
    ("2026~2027년 수출지원사업 공고", None, False),
    ("2027년 창업지원사업 공고", None, False),
    ("창업지원사업 공고", None, False),
    (None, None, False),
])
def test_past_year(title, deadline, expected):
    assert past_year(title, deadline, NOW) is expected


def engine():
    rows = [notice("Y:1", "2026년 청년 창업 지원"), notice("Y:2", "2027년 청년 창업 지원"), notice("Y:3", "2026년 수출 물류비 지원")]
    e = fake_engine([{**n, "deadline": None, "apply_status_kind": "UNTIL_BUDGET_EXHAUSTED"} for n in rows])
    e._as_of = NOW
    return e


def ids(question):
    return [r["notice_id"] for r in engine().query(Profile(), question, top=10)["results"]]


def test_this_year_comes_first_but_nothing_is_dropped():
    got = ids("청년 창업 지원")
    assert got[0] == "Y:2" and "Y:1" in got
    assert sorted(ids("")) == ["Y:1", "Y:2", "Y:3"] and ids("")[0] == "Y:2"


def test_question_naming_the_past_year_is_not_demoted():
    e = engine()
    assert e.past_year_ids(e.by_id, "2026년 청년 창업 지원") == set()
    assert e.past_year_ids(e.by_id, "청년 창업 지원") == {"Y:1", "Y:3"}


def test_notice_list_puts_past_year_after_this_year():
    svc = NoticeService(engine(), raw={}, today="2027-01-02")
    assert [n.notice_id for n in svc.list(None, None, False, 1, 20).items] == ["Y:2", "Y:1", "Y:3"]


def test_browse_prompt_has_no_real_looking_example():
    """예시 문장이 그럴듯하면 모델이 다른 공고 소개에 그대로 베꼈다(2027-01-02 운영)."""
    assert "상권분석" not in BROWSE_PROMPT and "대전" not in BROWSE_PROMPT


TITLES = ["2027년 중소기업 정책자금 융자계획 공고", "[경남] 김해시 2026년 하반기 중소기업 산업인증비용 지원사업 공고"]


@pytest.mark.parametrize("line,expected", [
    ("- 2027 년 중소기업 정책자금 융자계획 공고, 중소기업에 자금을 지원합니다.", f"- **{TITLES[0]}**: 중소기업에 자금을 지원합니다."),
    ("- **[2027 년 중소기업 정책자금 융자계획 공고]**: 자금 지원", f"- **{TITLES[0]}**: 자금 지원"),
    ("- **공고 이름**: 2027년 중소기업 정책자금 융자계획 공고: 자금 지원", f"- **{TITLES[0]}**: 자금 지원"),
    ("- **[경남] 2026 년 하반기 중소기업 산업인증비용 지원사업 공고**: 인증비 지원", f"- **{TITLES[1]}**: 인증비 지원"),  # 줄여 쓴 이름
    ("- **[대전] 2026 년 상권분석 지원사업 모집 공고**: 대전 소상공인에게 상담을 지원합니다.", None),  # 없는 공고
    ("'내 조건'에 지역을 넣으면 따져 줍니다.", "'내 조건'에 지역을 넣으면 따져 줍니다."),
    # 지시문을 옮긴 소개(2027-01-02 운영)
    (f"- **{TITLES[0]}**: 중소기업 지원, 80자 안으로 요약: 중소기업 대상, 80자 안으로 요약: 중소기업 [B:1#a:0]", f"- **{TITLES[0]}**: 중소기업 지원 [B:1#a:0]"),
    (f"- **{TITLES[0]}**, 누구에게 무엇을 지원하는지만 원문에서 찾아 쓴다.", f"- **{TITLES[0]}**: 지원 내용은 공고 원문에서 확인해 주세요."),
    (f"- **{TITLES[0]}**: 원문을 길게 옮기거나 세부 요건·업종 번호를 늘어놓지 않는다.", f"- **{TITLES[0]}**: 지원 내용은 공고 원문에서 확인해 주세요."),
    (f"- **{TITLES[0]}**: 미용 기업을 돕는 사업입니다. [전시품목 : [1관] 화장품, 향수, 헤어제품, 네일 등]", f"- **{TITLES[0]}**: 미용 기업을 돕는 사업입니다."),
    (f"- **{TITLES[0]}**: 자금을 지원합니다. [BIZINFO:PBLN_1#eligibility_api:0]", f"- **{TITLES[0]}**: 자금을 지원합니다. [BIZINFO:PBLN_1#eligibility_api:0]"),
    (f"- **{TITLES[0]}**: (요건 미해석)", f"- **{TITLES[0]}**: 지원 내용은 공고 원문에서 확인해 주세요."),
    ("쓴 원문의 id 값을 줄 끝 대괄호 안에 그대로 옮긴다.", None),
    (f"- **{TITLES[0]}**: 자금 지원[^1] [BIZINFO:PBLN_00000", f"- **{TITLES[0]}**: 자금 지원"),
    ("'내 조건'에 지역을 넣으면 공고마다 신청할 수 있는지 따져 준다고 안내한다.", "'내 조건'에 지역을 넣으면 공고마다 신청할 수 있는지 따져 줍니다."),
    ("화면의 '내 조건'에 지역·업력·대표 나이를 넣으면 공고마다 신청할 수 있는지 따져 줍니다.",
     "화면의 '내 조건'에 지역·업력·대표 나이를 넣으면 공고마다 신청할 수 있는지 따져 줍니다."),
])
def test_intro_line_uses_real_names_only(line, expected):
    assert intro_line(line, TITLES) == expected


def test_browse_answer_drops_a_made_up_notice():
    import asyncio

    from agent import graph as g

    class Handle:
        async def tokens(self):
            for p in ("- **[대전] 2026 년 상권분석 지원사업 모집 공고**: 상담을 지원합니다. [BIZINFO:PBLN_1#eligibility_api:0]\n",
                      "- 2027 년 중소기업 정책자금 융자계획 공고, 자금을 지원합니다.\n", "'내 조건'을 넣으면 따져 줍니다."):
                yield p

    out, shown = [], []
    old, g._emit = g._emit, lambda kind, **kw: out.append(kw.get("text"))
    try:
        why = asyncio.run(g._pass(Handle(), set(), False, shown, None, {}, {"B:1": {"verdict": "NEEDS_CHECK", "title": TITLES[0]}},
                                   browse={TITLES[0]: ""}))
    finally:
        g._emit = old
    text = "".join(shown)
    assert why is None and "상권분석" not in text and "PBLN_1" not in text
    assert f"- **{TITLES[0]}**: 자금을 지원합니다." in text and "내 조건" in text


def test_intro_does_not_repeat_the_instruction():
    out = intro_line(f"- **{TITLES[0]}**: 누구에게 무엇을 지원하는지 확인 필요", TITLES)
    assert out == f"- **{TITLES[0]}**: 지원 내용은 공고 원문에서 확인해 주세요."


@pytest.mark.parametrize("intro,source,kept", [
    ("부산 지역 수출기업 지원", "창업기업", False),  # 질문의 지역을 전국 공고에 옮겨 적음
    ("부산 지역 수출기업 지원", "부산광역시에 본사를 둔 기업", True),
    ("전남 소재 기업 지원", "전라남도 소재 기업", True),
    ("경기 침체로 어려운 소상공인 지원", "소상공인", True),
    ("디지털 대전환 지원", "중소기업", True),
])
def test_intro_does_not_claim_a_region_the_notice_lacks(intro, source, kept):
    out = intro_line(f"- **{TITLES[0]}**: {intro} [BIZINFO:PBLN_9#a:0]", TITLES, {TITLES[0]: source})
    assert (intro in out) is kept and "[BIZINFO:PBLN_9#a:0]" in out


def test_browse_lines_stay_apart_when_the_checker_reads_ahead():
    """모델 점검이 켜지면 문장을 미리 받아 간다. 그때도 공고마다 줄이 나뉘어야 한다(2027-01-02 서버 확인)."""
    import asyncio

    from agent import graph as g

    class Handle:
        async def tokens(self):
            yield f"- **{TITLES[0]}**: 자금을 지원합니다. - **{TITLES[1]}**: 인증비를 지원합니다. '내 조건'에 지역을 넣으면 따져 줍니다."

    async def read_ahead(sentences, guard, checker, stats):
        for x in [x async for x in sentences]:
            yield x, guard(x)

    shown, old = [], (g._emit, g.ordered_check)
    g._emit, g.ordered_check = (lambda *a, **k: None), read_ahead
    try:
        why = asyncio.run(g._pass(Handle(), set(), False, shown, None, {},
                                  {f"B:{i}": {"verdict": "NEEDS_CHECK", "title": t} for i, t in enumerate(TITLES)}, browse=dict.fromkeys(TITLES, "")))
    finally:
        g._emit, g.ordered_check = old
    assert why is None
    assert [x.strip() for x in "".join(shown).split("\n") if x.strip()] == [
        f"- **{TITLES[0]}**: 자금을 지원합니다.", f"- **{TITLES[1]}**: 인증비를 지원합니다.", "'내 조건'에 지역을 넣으면 따져 줍니다."]
