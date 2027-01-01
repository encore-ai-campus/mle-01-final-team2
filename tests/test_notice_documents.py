"""첨부의 제출 서류 구역(2027-01-01 운영 E2E Q01: '이 공고 제출 서류 알려줘'를 보류). 네트워크·모델 없이 돈다."""
import asyncio
import json
import re
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

pytest.importorskip("langgraph")

from agent.agents import build_notice_qa  # noqa: E402
from agent.agents.notice_brief import rank_documents  # noqa: E402
from agent.llm.providers import LLMError, OpenAICompatProvider  # noqa: E402
from tests.test_notice_qa_asked_section import PERIODS, Retriever, chunk  # noqa: E402
from tests.test_notice_qa_crag import run  # noqa: E402
from tests.test_notice_qa_single import StreamRouter  # noqa: E402
from tools.preprocess_notices import chunk as make_chunk, split_documents, with_rest  # noqa: E402

@pytest.fixture(autouse=True)
def _full_ids(monkeypatch):
    """어느 구역을 넘겼는지 모델에 준 글에서 id로 확인하는 시험이다. 짧은 번호는 test_answer_latency.py가 본다."""
    monkeypatch.setenv("NOTICE_QA_SHORT_IDS", "0")


DOCS = chunk("att_documents@f0-900", "제출서류\n1. 참가신청서\n2. 사업자등록증 사본\n3. 개인정보 동의서")
SETTLE = chunk("att_documents@f0-100", "정산 제출서류\n세금계산서, 통장 사본, 견적서, 계약서, 명세서")
METHOD = chunk("att_method@f0-1", "신청방법 : 제출서류를 갖춰 이메일 제출")


def ask(question, documents):
    seen = []

    def pieces(user):
        src = json.loads(re.search(r"<sources>(.*)</sources>", user, re.S).group(1))
        seen.extend(x["id"] for x in src)
        hit = next((x["id"] for x in src if "documents" in x["id"]), None)
        return [f"참가신청서, 사업자등록증 사본, 개인정보 동의서를 제출합니다. [{hit}]"] if hit else ["[근거 없음]"]

    meta = {"N1": {"title": "공고", "source": "BIZINFO", "detail_url": "https://example.org", "fetched_at": "2026-12-27T05:30:03+09:00"}}
    g = build_notice_qa(Retriever([*PERIODS, METHOD]), StreamRouter(pieces), meta.get, lambda: set(meta), crag="single", documents=documents)
    return run(g, question, notice_ids=["N1"]), seen


def test_document_section_answers_even_when_another_section_mentions_documents():
    ev, seen = ask("이 공고 제출 서류 알려줘", lambda nid: [SETTLE, DOCS])
    assert seen[0] == DOCS["chunk_id"] and ev[-1]["outcome"] == "answered"
    assert DOCS["chunk_id"] in [c["chunk_id"] for e in ev if e["type"] == "retrieval" for c in e["chunks"]]


@pytest.mark.parametrize("question,documents", [
    ("이 공고 제출 서류 알려줘", lambda nid: []),
    ("이 공고 제출 서류 알려줘", None),
    ("접수 기간이 언제야?", lambda nid: [DOCS]),  # 다른 구역이 더 가까우면 넣지 않는다
])
def test_document_section_is_not_used(question, documents):
    _, seen = ask(question, documents)
    assert DOCS["chunk_id"] not in seen


@pytest.mark.parametrize("cite,no", [("[%s]", "%d. "), ("[id: %s]", "%d. "), ("[%s]", "*   %d) "), ("[1]", "%d. ")])
def test_list_keeps_items_after_the_ninth(cite, no):
    """목록 번호 10·11을 원문에 없는 숫자로 보고 빼거나, [id: …] 표시에서 줄을 못 끊어 목록을 통째로 빼던 문제."""
    names = [f"{x} 확인서" for x in "가나다라마바사아자차카타"]
    doc = chunk("att_documents@f0-900", "제출서류\n" + "\n".join(f"ㅇ {x}" for x in names) + "\n신청서, 신분증, 동의서")
    c = cite % doc["chunk_id"] if "%s" in cite else cite
    text = "네, 제출 서류는 다음과 같습니다.\n\n" + "\n".join(f"{no % i}{x} {c}" for i, x in enumerate(names, 1))
    meta = {"N1": {"title": "공고", "source": "BIZINFO", "detail_url": "https://example.org", "fetched_at": "2026-12-27T05:30:03+09:00"}}
    g = build_notice_qa(Retriever([*PERIODS, METHOD]), StreamRouter(lambda user: [text]), meta.get, lambda: set(meta),
                        crag="single", documents=lambda nid: [doc])
    ev = run(g, "이 공고 제출 서류 알려줘", notice_ids=["N1"])
    out = "".join(e["text"] for e in ev if e["type"] == "token")
    assert ev[-1]["outcome"] == "answered" and [x for x in names if x not in out] == []


def test_rank_puts_application_documents_first_and_drops_empty():
    assert rank_documents([SETTLE, chunk("att_documents@f0-5", "제출서류 검토 후 개별 연락"), DOCS]) == [DOCS, SETTLE]


def test_split_keeps_other_chunks_as_they_were():
    assert split_documents([METHOD, DOCS, PERIODS[0]]) == ([METHOD, PERIODS[0]], [DOCS])


class Found(BaseModel):
    lines: list[str]


def provider(replies, policy="self_hosted"):
    p = OpenAICompatProvider("p", "http://x/v1", "m", data_policy=policy)
    calls = []

    async def create(**kw):
        calls.append(kw)
        r = replies[len(calls) - 1]
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=r))], usage=None, model="m")

    p._create = create
    return p, calls


ASK = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]


def test_second_try_forces_the_format_on_our_server():
    p, calls = provider(['["가"]', '{"lines": ["가"]}'])
    assert asyncio.run(p.generate(ASK, schema=Found)).parsed.lines == ["가"]
    assert "response_format" not in calls[0]
    assert calls[1]["response_format"]["json_schema"]["name"] == "Found"
    assert calls[1]["messages"] == calls[0]["messages"]  # 틀린 답을 다시 보여 주지 않는다


def test_server_without_forced_format_is_asked_the_old_way():
    p, calls = provider(['["가"]', LLMError("p: HTTP 400"), '{"lines": ["가"]}'])
    assert asyncio.run(p.generate(ASK, schema=Found)).parsed.lines == ["가"]
    assert "response_format" not in calls[2] and calls[2]["messages"][-2]["content"] == '["가"]'


def test_external_model_keeps_the_old_way():
    p, calls = provider(['["가"]', '{"lines": ["가"]}'], policy="external")
    asyncio.run(p.generate(ASK, schema=Found))
    assert "response_format" not in calls[1]


def test_text_outside_known_sections_is_kept_apart():
    """문의처 뒤의 유의사항, 제목을 못 알아본 앞부분이 사라지던 문제(2027-01-01)."""
    head, period, contact = "부스비는 국외 300만원까지 지원합니다. 연 1회입니다.\n", "신청기간\n2027년 1월 5일부터 20일까지입니다.\n", "문의처\n유의사항: 선정 후 7일 안에 착수해야 합니다.\n"
    text = head + period + contact
    found = [{"label": "PERIOD", "start": len(head), "end": len(head + period)}, {"label": "CONTACT", "start": len(head + period), "end": len(text)}]
    spans = with_rest(found, len(text))
    assert "".join(text[s["start"]:s["end"]] for s in spans) == text and [s["label"] for s in spans] == ["REST", "PERIOD", "REST"]
    made = [c for s in spans for c in make_chunk("N1", "BIZINFO", f"att_{'period' if s['label'] == 'PERIOD' else 'rest'}@f0-{s['start']}", "ATTACHMENT", text[s["start"]:s["end"]], {})]
    kept, apart = split_documents(made)
    assert [c["section"] for c in kept] == [f"att_period@f0-{len(head)}"] and len(apart) == 2  # chunks.jsonl은 그대로다
    assert with_rest([], 10) == [{"label": "REST", "start": 0, "end": 10}]


def test_near_text_outside_the_index_reaches_the_model():
    rest = chunk("att_rest@f0-0", "부스비 지원 금액은 국외 300만원 한도")
    twin = chunk("att_rest@f1-0", "부스비 지원 금액은 국외 300만원  한도")
    ev, seen = ask("해외 전시회 부스비 얼마나 지원돼?", lambda nid: [rest, twin, SETTLE])
    assert seen[0] == rest["chunk_id"] and twin["chunk_id"] not in seen
    assert rest["chunk_id"] in [c["chunk_id"] for e in ev if e["type"] == "retrieval" for c in e["chunks"]]


def test_period_is_given_to_the_model_when_more_is_asked():
    """'마감 언제고 메일로 내도 돼요?'에 신청 기한만 답하던 문제(2027-01-01)."""
    from agent.agents.notice_qa import is_meta_question
    assert is_meta_question("마감 언제야?") and is_meta_question("언제까지 신청해?")
    for q in ("접수 마감 언제고 메일로 내도 돼요?", "신청하면 언제쯤 연락 와요?", "지금 신청해도 돼요? 돈은 언제 들어와요?"):
        assert not is_meta_question(q)
    seen = []
    summary = chunk("title_summary", "수출 지원 공고 요약")

    def pieces(user):
        seen.append(user)
        return [f"예산 소진 시까지 이메일로 냅니다. [{METHOD['chunk_id']}]"]

    meta = {"N1": {"title": "공고", "source": "BIZINFO", "detail_url": "https://example.org", "fetched_at": "2026-12-27T05:30:03+09:00",
                   "apply_status_kind": "UNTIL_BUDGET_EXHAUSTED"}}
    g = build_notice_qa(Retriever([summary, METHOD]), StreamRouter(pieces), meta.get, lambda: set(meta), crag="single")
    run(g, "접수 마감 언제고 이메일로 내도 돼요?", notice_ids=["N1"])
    assert "예산 소진 시까지" in seen[0]


class Only(Retriever):
    """가진 조각을 그대로 검색 결과로 돌려준다."""

    def search_detailed(self, query, allowed, k):
        return {"hits": [{"chunk": c, "score": 0.3} for c in self.chunks], "mode": "hybrid"}


def said(text, question, answer):
    """원문 조각 하나와 모델이 쓴 답을 주고, 화면에 나간 모델 문장만 모은다."""
    c = chunk("apply_method", text)
    meta = {"N1": {"title": "공고", "source": "BIZINFO", "detail_url": "https://example.org", "fetched_at": "2026-12-27T05:30:03+09:00"}}
    g = build_notice_qa(Only([c]), StreamRouter(lambda user: [answer.replace("[근거]", f"[{c['chunk_id']}]")]), meta.get, lambda: set(meta), crag="single")
    ev = run(g, question, notice_ids=["N1"])
    return "".join(e.get("text", "") for e in ev if e["type"] == "token" and e.get("source") != "template"), c["chunk_id"]


def test_number_of_the_asked_case_is_not_an_invention():
    """'25명 1박이면 얼마?'에 '25명의 경우 20명당 70만원'이라고 맞게 쓴 답이 원문에 없는 숫자(25)로 버려졌다(2027-01-01)."""
    text, q = "숙박 20~39명은 20명당 70만원을 지원합니다", "단체 25명 1박이면 얼마예요?"
    assert "70만원" in said(text, q, "단체 25명인 경우 숙박 20명당 70만원을 지원합니다. [근거]")[0]
    assert "95만원" not in said(text, q, "숙박 지원금은 20명당 95만원입니다. [근거]")[0]
    assert "25만원" not in said(text, q, "숙박 지원금은 25만원입니다. [근거]")[0]


def test_citation_number_beyond_the_sources():
    """원문 1개를 넘겼는데 [7]을 단 문장: 내용이 원문에 있으면 그 원문을 달고, 없으면 내지 않는다(2027-01-01)."""
    text, q = "사전계획서는 여행 3일 전까지 온라인으로 접수하고 투어 종료 후 다음달 10일 이내에 신청서를 제출", "사전계획서는 어떻게 내요?"
    out, cid = said(text, q, "사전계획서는 여행 3일 전까지 온라인으로 접수합니다. [7]")
    assert "3일 전까지" in out and cid in out
    assert "5일" not in said(text, q, "사전계획서는 여행 5일 전까지 온라인으로 접수합니다. [7]")[0]
    assert "대표자" not in said(text, q, "사전계획서는 대표자 면접 심사로 우편 발송합니다. [7]")[0]
