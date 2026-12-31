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
from tools.preprocess_notices import split_documents  # noqa: E402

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
    ("접수 기간이 언제야?", lambda nid: [DOCS]),  # 서류를 묻지 않으면 넣지 않는다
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
