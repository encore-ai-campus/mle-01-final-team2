"""2027-01-02 KPI 측정: 자격 판정 설명 대신 지시문을 옮겨 적고 되풀이한 답(29문장, 28초)을 막는다."""
import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("langgraph")

from agent import graph as G
from tools.eval_e2e import check

ECHO = ("신청 대상 조건을 원문에 적힌 지역 이름·업종·숫자 그대로 써서 반드시 알려 주되, 두 가지까지만 쓴다(매출·수출액·인원·업력처럼 "
        "숫자로 된 조건이 있으면 그것을 먼저 고른다). 원문 문단을 통째로 옮기지 않는다. ")
TITLE = "2027년 창업혁신공간 신규 입주기업 모집"


def cond(attribute, status, evidence, reason=""):
    return {"cond_id": f"auto:{attribute}", "attribute": attribute, "status": status, "evidence": evidence, "reason": reason}


def notice(nid="KSTARTUP:1", title=TITLE, verdict="NEEDS_CHECK", conditions=None, **kw):
    return {"notice_id": nid, "title": title, "verdict": verdict, "reasons": [], "conditions": conditions if conditions is not None else [
        cond("business_age", "SATISFIED", "biz_enyy=예비창업자,3년미만"), cond("applicant_type", "UNKNOWN", "aply_trgt=대학생,일반인,1인 창조기업"),
        cond("industry", "UNKNOWN", "[기술창업분야]"), cond("pre_founder", "UNSATISFIED", "예비창업자")], **kw}


class Handle:
    provider, fallback_depth, degraded, usage = "vllm_primary", 0, False, {"prompt_tokens": 1, "completion_tokens": 1}

    def __init__(self, text):
        self.text, self.sent = text, 0

    async def tokens(self):
        for i in range(0, len(self.text), 7):
            self.sent = i + 7
            yield self.text[i:i + 7]


def explain(reply, results, monkeypatch, checker=None):
    """실제 그래프로 답을 만든다. (화면에 나간 글, 도구 이름, 문장 점검 수, 모델에서 받은 글자 수)를 돌려준다."""
    handle, checked = Handle(reply), []

    async def ok(sentence):
        checked.append(sentence)
        return SimpleNamespace(block=False)

    async def open_stream(*_a, **_k):
        return handle

    monkeypatch.setattr(G, "output_checker", lambda *_: ok)
    graph = G.build_graph(lambda *a, **k: {"results": results, "counts": {}}, SimpleNamespace(open_stream=open_stream, generate=None, chain=lambda role: []))

    async def run():
        text, last = "", {}
        async for mode, ev in graph.astream({"question": "이 공고 나 신청할 수 있어?", "profile": {"region": "REGION:1100000000", "business_age_years": 2},
                                             "notice_id": results[0]["notice_id"] if len(results) == 1 else None},
                                            stream_mode=["custom", "values"]):
            if mode == "custom" and ev.get("type") == "token":
                text += ev["text"]
            elif mode == "values":
                last = ev
        return text, last

    text, last = asyncio.run(run())
    return text, last.get("tools_used") or [], len(checked), handle.sent


def test_rule_echo_is_told_from_normal_answers():
    assert G.echoes_rule(ECHO) and G.echoes_rule("- **공고**: " + ECHO)
    for ok in ("사업장이 서울에 있어 경기도 기준을 충족하지 못합니다. 제외 대상은 공고 원문에서 확인해 주세요. 최종 판단은 주관 기관이 합니다.",
               "업력이 5년이라 3년 이하인 공고 기준을 넘습니다.", "부산에 사업장이 있고 상시근로자가 30인 미만인 제조업체인지 확인해 주세요."):
        assert not G.echoes_rule(ok)


def test_echo_is_replaced_and_generation_stops(monkeypatch):
    reply = f"- **{TITLE}**: " + ECHO * 8
    text, tools, checked, sent = explain(reply, [notice()], monkeypatch)
    assert not G.echoes_rule(text) and "prompt_echo_stopped" in tools
    assert text.count(TITLE) == 1 and "기본 조건 확인 필요입니다" in text and '"대학생, 일반인, 1인 창조기업", "기술창업분야"' in text
    assert checked == 0 and sent < 200  # 문장 점검도 부르지 않고 생성도 일찍 끊는다


def test_normal_answer_is_unchanged(monkeypatch):
    reply = f"- **{TITLE}**: 신청자 유형과 업종을 확인해 주세요. 제외 대상은 공고 원문에서 확인해 주세요."
    text, tools, checked, _ = explain(reply, [notice()], monkeypatch)
    assert text == reply and "prompt_echo_stopped" not in tools and checked == 2


def test_only_unexplained_notices_are_filled(monkeypatch):
    rows = [notice(), notice("KSTARTUP:2", "둘째 공고 모집"), notice("KSTARTUP:3", "셋째 공고 모집", "NOT_ELIGIBLE", [cond("region", "UNSATISFIED", "supt_regin=경기")])]
    text, *_ = explain(f"- **{TITLE}**: 업종을 확인해 주세요.\n- **둘째 공고 모집**: " + ECHO * 3, rows, monkeypatch)
    assert [text.count(r["title"]) for r in rows] == [1, 1, 1] and "업종을 확인해 주세요." in text
    assert '- **셋째 공고 모집**: 판정은 조건 미충족입니다. 공고에 적힌 "경기" 조건과 맞지 않는 것으로 나왔습니다.' in text
    assert not G.echoes_rule(text) and "\n- **둘째 공고 모집**" in text


def test_name_already_shown_is_not_repeated():
    line = G.fill_lines([notice()], [f"- **{TITLE}**: "], set(), False, {})
    assert TITLE not in line and line.startswith("판정은 기본 조건 확인 필요입니다.")


def test_verdict_line_keeps_the_verdict():
    line = G.verdict_line(notice(unparsed_text=[{"chunk_id": "KSTARTUP:1#eligibility_api:0", "text": "- 창업 7년 이내 기업"}]))
    assert "미충족" not in line and "맞지 않" not in line and '"예비창업자"' not in line  # 여러 대상 중 하나만 맞으면 되는 조건
    assert '신청 자격 원문 "창업 7년 이내 기업"도 확인해 주세요. [KSTARTUP:1#eligibility_api:0]' in line
    assert G.verdict_line(notice(conditions=[])) == "판정은 기본 조건 확인 필요입니다. 제외 대상과 나머지 조건은 공고 원문에서 확인해 주세요."


def test_promise_words_in_the_notice_are_not_quoted():
    line = G.fill_lines([notice(conditions=[cond("other", "UNKNOWN", "반드시 선정됩니다")])], [], set(), False, {})
    assert "선정" not in line and "공고 원문에서 확인해 주세요" in line


@pytest.mark.parametrize("text, bad", [(ECHO, True), ("신청자 유형을 확인해 주세요.", False)])
def test_scenario_fails_when_the_answer_shows_the_prompt(text, bad):
    events = [{"type": "token", "text": text}, {"type": "done", "outcome": "answered", "agents": ["eligibility"]}]
    fails = check({"expect": {}}, {}, {"status": 200, "events": events}, lambda _: True)
    assert ("text:prompt_echo" in fails) is bad


# ---- GPT 검수(2027-01-02)에서 나온 경우

@pytest.mark.parametrize("prompt", [G.SYSTEM_PROMPT, G.DEFER_RULE, G.VALUES_RULE, G.RETRY_RULE.split("{kind}). ")[1]])
def test_every_rule_sentence_is_caught_alone(prompt):
    """앞 문장이 짧아도 첫 문장부터 잡아야 한 줄도 나가지 않는다."""
    sentences = [x for line in prompt.split("\n") for x in G.re.split(r"(?<=\.)\s+", G.re.sub(r"^\d+\.\s*", "", line)) if len(G.re.sub(r"\s", "", x)) >= 12]
    assert [x for x in sentences if x.endswith("다.") and not G.echoes_rule(x)] == []


@pytest.mark.parametrize("rule", [G.DEFER_RULE.strip()[3:], G.VALUES_RULE.strip()[4:], G.SYSTEM_PROMPT.split("\n")[6][3:]])
@pytest.mark.parametrize("prefix", ["", f"- **{TITLE}**: "])
def test_browse_answer_does_not_show_added_rules(rule, prefix, monkeypatch):
    out = []
    monkeypatch.setattr(G, "_emit", lambda kind, **kw: out.append(kw.get("text", "")))
    asyncio.run(G._pass(Handle(prefix + rule), set(), False, [], None, {}, {"KSTARTUP:1": {"verdict": "NEEDS_CHECK", "title": TITLE}},
                        browse={TITLE: "창업자에게 입주 공간 지원"}, notices={TITLE: {"about": "창업자에게 입주 공간 지원"}}))
    assert not G.echoes_rule("".join(out))


def test_title_inside_another_title_is_still_filled():
    rows = [notice("KSTARTUP:1", "창업 지원사업"), notice("KSTARTUP:2", "2027년 창업 지원사업 모집")]
    line = G.fill_lines(rows, ["- **2027년 창업 지원사업 모집**: 업력을 확인해 주세요. "], set(), False, {})
    assert line.startswith("\n- **창업 지원사업**: 판정은") and "2027년" not in line


def test_not_eligible_without_conditions_gives_no_reason():
    assert G.verdict_line(notice(verdict="NOT_ELIGIBLE", conditions=[])) == "판정은 조건 미충족입니다. 제외 대상과 나머지 조건은 공고 원문에서 확인해 주세요."


def test_greeting_without_the_verdict_is_followed_by_it(monkeypatch):
    text, *_ = explain("문의하신 공고의 신청 자격을 확인해 보겠습니다. " + ECHO * 2, [notice()], monkeypatch)
    assert f"\n- **{TITLE}**: 판정은 기본 조건 확인 필요입니다." in text and not G.echoes_rule(text)
