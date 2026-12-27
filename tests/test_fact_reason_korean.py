"""사실 비교 조건의 사유가 사용자 화면에 영어로 나가지 않는지 본다(2026-12-27 브라우저 시험에서 찾은 결함)."""
import re

import pytest

from tools.graphrag import evaluator as ev


@pytest.mark.parametrize("status", [ev.SAT, ev.UNSAT, ev.UNK])
def test_english_reason_becomes_korean(status):
    out = ev.fact_reason_ko(status, "No verified matching site found; site inventory completeness is unknown")
    assert re.search(r"[가-힣]", out) and not re.search(r"[A-Za-z]", out)


def test_korean_reason_is_kept():
    assert ev.fact_reason_ko(ev.UNK, "업종 미입력") == "업종 미입력"


def test_condition_result_is_korean_and_keeps_flags(monkeypatch):
    monkeypatch.setattr(ev, "evaluate_profile_fact_binding", lambda *a: (ev.UNK, "Fact value type does not match", ["profile_fact_type_mismatch"]))
    cond = {"cond_id": "x", "notice_id": "K:1", "attribute": "profile_fact", "value": {}, "strength": "hard", "profile_fact_binding": True}
    r = ev.evaluate_gold_condition(cond, ev.Profile(), None, ev.RuleOptions())
    assert r.status == ev.UNK and r.reason == ev.FACT_REASON[ev.UNK] and "profile_fact_type_mismatch" in r.flags
