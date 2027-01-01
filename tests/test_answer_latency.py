"""쓰지 않아도 되는 글을 모델이 쓰지 않게 한 것(2027-01-01 속도 개선). 판단과 답은 그대로여야 한다."""
import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from agent.agents.notice_qa import build_notice_qa, restore_ids
from agent.guard_check import GuardVerdict, OutputVerdict
from agent.llm.providers import OpenAICompatProvider, _json_instruction
from tests.test_notice_documents import Only, chunk
from tests.test_notice_qa_asked_section import StreamRouter, run

META = {"N1": {"title": "공고", "source": "BIZINFO", "detail_url": "https://example.org", "fetched_at": "2026-12-27T05:30:03+09:00"}}
IDS = ["BIZINFO:PBLN_1#att_benefit@f0-1:0", "BIZINFO:PBLN_1#apply_method:0"]


@pytest.mark.parametrize("text,want", [
    ("90%를 지원합니다.[s1][s2]", f"90%를 지원합니다.[{IDS[0]}][{IDS[1]}]"),
    ("접수합니다 [s1, s2].", f"접수합니다 [{IDS[0]}][{IDS[1]}]."),
    ("접수합니다 [id: s2]", f"접수합니다 [{IDS[1]}]"),
    ("접수합니다 [s9]", "접수합니다 [9]"),          # 넘기지 않은 번호는 없는 순번으로 남겨 점검에 맡긴다
    (f"접수합니다 [{IDS[0]}]", f"접수합니다 [{IDS[0]}]"),
    ("쓰다 만 [s1", "쓰다 만 [s1"),
    ("[서울] s1 구역", "[서울] s1 구역"),
])
def test_restore_ids(text, want):
    assert restore_ids(text, IDS) == want


def test_answer_cites_real_ids_even_when_cut_into_pieces():
    c, seen = chunk("apply_method", "신청서는 전자우편으로 접수합니다"), []

    def pieces(user):
        seen.append(user)
        return ["신청서는 전자우편으로 접수", "합니다. [", "s", "1", "]\n"]

    g = build_notice_qa(Only([c]), StreamRouter(pieces), META.get, lambda: set(META), crag="single")
    text = "".join(e.get("text", "") for e in run(g, "신청서는 어떻게 내요?", notice_ids=["N1"]) if e["type"] == "token")
    assert f"[{c['chunk_id']}]" in text and "[s1]" not in text
    assert json.loads(re.search(r"<sources>(.*)</sources>", seen[0], re.S).group(1))[0]["id"] == "s1"


def provider(replies, policy="self_hosted"):
    p, calls = OpenAICompatProvider("x", "http://localhost:1/v1", "m", data_policy=policy), []

    async def create(**kw):
        calls.append(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=replies[len(calls) - 1]))], usage=None, model="m")

    p._create = create
    return p, calls


def test_guard_stops_before_the_unused_reason():
    p, calls = provider(['{"block": true, "code": "ROLE_DENIED", '])
    v = asyncio.run(p.generate([{"role": "user", "content": "q"}], schema=GuardVerdict)).parsed
    assert (v.block, v.code, v.reason) == (True, "ROLE_DENIED", "")
    assert calls[0]["stop"] == ['"reason"']
    assert _json_instruction(GuardVerdict) in str(calls[0]["messages"][0]["content"]) and "stop_before" not in _json_instruction(GuardVerdict)
    p, _ = provider(['{\n  "block": false,\n  '])
    assert asyncio.run(p.generate([{"role": "user", "content": "q"}], schema=OutputVerdict)).parsed.block is False


def test_guard_falls_back_when_nothing_was_decided():
    """까닭부터 쓴 답은 판단 앞에서 멈춘다. 이때는 멈춤 없이 다시 묻는다."""
    p, calls = provider(["{", '{"block": true, "code": "LEGAL_ADVICE", "reason": "x"}'])
    assert asyncio.run(p.generate([{"role": "user", "content": "q"}], schema=GuardVerdict)).parsed.code == "LEGAL_ADVICE"
    assert "stop" not in calls[1]


def test_external_model_request_is_unchanged():
    p, calls = provider(['{"block": false, "code": "NONE", "reason": ""}'], policy="external")
    asyncio.run(p.generate([{"role": "user", "content": "q"}], schema=GuardVerdict))
    assert "stop" not in calls[0]
