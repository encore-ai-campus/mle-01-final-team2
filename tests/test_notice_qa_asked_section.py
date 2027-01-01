"""지목한 공고에 물은 구역이 있는데 검색 상위에 없을 때(2026-12-27 운영: '지원 내용이 뭐야?'를 보류). 네트워크·모델 없이 돈다."""
import json
import re

import pytest

pytest.importorskip("langgraph")

from agent.agents import build_notice_qa  # noqa: E402
from tests.test_notice_qa_crag import run  # noqa: E402
from tests.test_notice_qa_single import StreamRouter  # noqa: E402

@pytest.fixture(autouse=True)
def _full_ids(monkeypatch):
    """어느 구역을 넘겼는지 모델에 준 글에서 id로 확인하는 시험이다. 짧은 번호는 test_answer_latency.py가 본다."""
    monkeypatch.setenv("NOTICE_QA_SHORT_IDS", "0")



def chunk(section, text, nid="N1"):
    return {"chunk_id": f"{nid}#{section}:0", "notice_id": nid, "section": section, "text": text, "source": "BIZINFO"}


PERIODS = [chunk(f"att_period@f0-{n}", f"접수기간 : 2026. 12. {n}.") for n in range(10, 18)]
BENEFIT = chunk("att_benefit@f0-1", "지원내용 전시회 부스 임차비 70% 지원")


class Retriever:
    dense_ready = True

    def __init__(self, chunks):
        self.chunks = chunks

    def search_detailed(self, query, allowed, k):
        return {"hits": [{"chunk": c, "score": 0.3} for c in PERIODS], "mode": "hybrid"}


def ask(question, chunks, ids=("N1",)):
    seen = []

    def pieces(user):
        src = json.loads(re.search(r"<sources>(.*)</sources>", user, re.S).group(1))
        seen.extend(x["id"] for x in src)
        hit = next((x["id"] for x in src if "benefit" in x["id"]), None)
        return [f"전시회 부스 임차비 70%를 지원합니다. [{hit}]"] if hit else ["[근거 없음]"]

    meta = {n: {"title": "공고", "source": "BIZINFO", "detail_url": "https://example.org", "fetched_at": "2026-12-27T05:30:03+09:00"} for n in ("N1", "N2")}
    g = build_notice_qa(Retriever(chunks), StreamRouter(pieces), meta.get, lambda: set(meta), crag="single")
    return run(g, question, notice_ids=list(ids)), seen


def test_asked_section_is_added_and_answered():
    ev, seen = ask("지원 내용이 뭐야?", [*PERIODS, BENEFIT])
    assert seen[0] == BENEFIT["chunk_id"]  # 뒤에 붙이면 앞의 상관없는 구역에 밀려 또 보류했다
    assert ev[-1]["outcome"] == "answered" and "add_asked_section" in ev[-1]["tools_used"]
    shown = [c["chunk_id"] for e in ev if e["type"] == "retrieval" for c in e["chunks"]]
    assert BENEFIT["chunk_id"] in shown  # 화면이 근거를 보일 수 있다


@pytest.mark.parametrize("question,chunks,ids", [
    ("지원 내용이 뭐야?", PERIODS, ("N1",)),                                   # 그 구역이 정말 없으면 보류한다
    ("지원 내용이 뭐야?", [*PERIODS, {**BENEFIT, "notice_id": "N2"}], ("N1",)),  # 다른 공고의 구역은 가져오지 않는다
    ("대표가 누구야?", [*PERIODS, BENEFIT], ("N1",)),                          # 물은 항목을 모르면 더하지 않는다
])
def test_nothing_is_added(question, chunks, ids):
    ev, _ = ask(question, chunks, ids)
    assert "add_asked_section" not in ev[-1]["tools_used"] and ev[-1]["outcome"] == "held"


SUMMARY = chunk("title_summary", "국제특송 물류비 지원사업 (수출 물류비) 기업당 최대 5백만원")


def test_summary_with_the_amount_is_added():
    """한도가 공고 요약에만 있으면 요약도 넘긴다(2026-12-31: '기업당 얼마까지 지원해 줘?'를 보류)."""
    _, seen = ask("이 공고는 기업당 얼마까지 지원해 줘?", [*PERIODS, BENEFIT, SUMMARY])
    assert SUMMARY["chunk_id"] in seen and BENEFIT["chunk_id"] in seen


@pytest.mark.parametrize("question, summary", [
    ("접수 기간이 언제부터야? 방문해야 해?", SUMMARY),  # 금액을 묻지 않았다
    ("이 공고는 기업당 얼마까지 지원해 줘?", {**SUMMARY, "text": "물류비를 지원하는 사업"}),  # 요약에 금액이 없다
])
def test_summary_is_not_added(question, summary):
    _, seen = ask(question, [*PERIODS, BENEFIT, summary])
    assert summary["chunk_id"] not in seen
