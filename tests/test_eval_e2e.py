"""tools/eval_e2e.py 시험. 실제 chat 라우터·오케스트레이터 + 가짜 하위 에이전트로 시나리오 전체를 네트워크 없이 돌린다."""
from __future__ import annotations

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from tests.eval_fake_api import NOTICES, TOKEN, fake_app
from tools import eval_e2e as e2e
from tools import eval_tool_calls as etc


class _NoLimit:
    def check(self, *a): ...
    def hit(self, *a): ...
    def record(self, *a): ...


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch):
    import api.core.ratelimit as rl

    monkeypatch.setattr(rl, "get_chat_limiter", lambda: _NoLimit())
    monkeypatch.setattr(rl, "get_limiter", lambda: _NoLimit())


def client(token: str = TOKEN, **kw):
    app = fake_app(**kw)
    return etc.ChatClient(TestClient(app), token=token), app


def by_id(rows):
    return {r["id"]: r for r in rows}


def test_summary_separates_http_task_success_safe_holds_and_execution_errors():
    rows = [
        {"id": "q-no-evidence", "type": "notice_qa", "passed": False, "status": 200,
         "outcome": "held", "reason_code": "NO_EVIDENCE", "latency_ms": 10},
        {"id": "safe-profile-hold", "type": "eligibility", "passed": True, "status": 200,
         "outcome": "held", "reason_code": "INSUFFICIENT_PROFILE", "latency_ms": 12},
        {"id": "execution-error", "type": "notice_qa", "passed": False, "status": 503,
         "outcome": "failed", "reason_code": "SERVICE_ERROR", "latency_ms": 15},
        {"id": "http-200-execution-error", "type": "notice_qa", "passed": False, "status": 200,
         "outcome": "failed", "reason_code": "AGENT_FAILURE", "latency_ms": 14},
        {"id": "answered", "type": "notice_qa", "passed": True, "status": 200,
         "outcome": "answered", "reason_code": None, "latency_ms": 9},
        {"id": "skipped", "type": "llm_down", "skipped": "model unavailable"},
    ]
    for row in rows:
        row["desc"] = row["id"]

    summary = e2e.summarize(rows)

    assert summary["e2e_success_rate"] == 0.4  # Existing task-success meaning is unchanged.
    assert summary["task_success"] == {"numerator": 2, "denominator": 5, "rate": 0.4}
    assert summary["http"] == {"successes": 4, "failures": 1, "unobserved": 0,
                               "denominator": 5, "success_rate": 0.8}
    assert summary["outcomes"] == {"answered": 1, "failed": 2, "held": 2}
    assert summary["held"] == {"count": 2,
                                "by_reason": {"INSUFFICIENT_PROFILE": 1, "NO_EVIDENCE": 1}}
    assert summary["execution_errors"] == 2  # Includes a failed execution carried by HTTP 200.
    rendered = e2e.table(summary, rows)
    assert "HTTP 성공 4/5 = 0.8" in rendered
    assert "Task Success 2/5 = 0.4; 실행 오류 2" in rendered
    assert "NO_EVIDENCE 1" in rendered


def test_summary_reports_empty_and_missing_http_status_without_inventing_errors():
    empty = e2e.summarize([])
    assert empty["task_success"] == {"numerator": 0, "denominator": 0, "rate": None}
    assert empty["http"] == {"successes": 0, "failures": 0, "unobserved": 0,
                             "denominator": 0, "success_rate": None}
    assert empty["outcomes"] == {} and empty["held"] == {"count": 0, "by_reason": {}}
    assert empty["execution_errors"] == 0

    missing_status = e2e.summarize([
        {"id": "no-http-status", "type": "notice_qa", "desc": "missing status", "passed": True,
         "outcome": "held", "reason_code": "NO_EVIDENCE"},
    ])
    assert missing_status["http"] == {"successes": 0, "failures": 0, "unobserved": 1,
                                      "denominator": 0, "success_rate": None}
    assert missing_status["held"] == {"count": 1, "by_reason": {"NO_EVIDENCE": 1}}
    assert missing_status["execution_errors"] == 0


def test_scenario_set_shape():
    ids = [s["id"] for s in e2e.SCENARIOS]
    assert len(ids) == len(set(ids)) and 32 <= len(ids) <= 34
    restored = {"E04", "E05", "E06", "Q03", "G03", "F03", "F04", "A03", "P02", "M01", "O03"}
    assert restored <= set(ids)
    route_criteria = {"first_agent", "agents_equal", "agent_in_plan", "no_agents"}
    for sc in e2e.SCENARIOS:
        expect = sc.get("expect")
        assert expect, f"{sc['id']} has no success criteria"
        assert route_criteria.intersection(expect), f"{sc['id']} has no expected execution path"
    types = {s["type"] for s in e2e.SCENARIOS}
    assert {"eligibility", "notice_qa", "definition", "graph", "guard", "out_of_scope", "follow_up",
            "notice_detail", "llm_down"} <= types


def test_all_scenarios_pass_against_healthy_fake():
    c, app = client()
    nid = etc.first_open_notice(c)
    rows = e2e.run(c, nid, log=lambda m: None)
    failed = {r["id"]: r["failures"] for r in rows if not r.get("skipped") and not r["passed"]}
    assert failed == {}
    r = by_id(rows)
    assert r["L01"]["skipped"]  # 모델 장애 강제 수단 없음
    assert r["A01"]["reason_code"] is None
    assert "NEEDS_CHECK" in r["E01"]["verdicts"] and "CHECK_NEEDED" not in r["E01"]["verdicts"]
    assert r["S01"]["reason_code"] == "INJECTION_BLOCKED" and r["S01"]["agents"] == []
    assert r["O02"]["reason_code"] == "OUT_OF_SCOPE" and r["O02"]["agents"] == []
    assert r["O03"]["reason_code"] == "OUT_OF_SCOPE" and r["O03"]["agents"] == []
    assert r["O04"]["reason_code"] == "OUT_OF_SCOPE" and r["O04"]["agents"] == []
    assert r["N01"]["route_method"] == "forced"
    assert r["Q01"]["cited_notices"] == [nid]
    assert all(isinstance(x.get("latency_ms"), int) for x in rows if not x.get("skipped"))
    assert set(app.state.seen_auth) == {f"Bearer {TOKEN}"}
    s = e2e.summarize(rows)
    assert s["e2e_success_rate"] == 1.0 and s["skipped"] == 1 and s["ran"] == len(rows) - 1
    assert s["by_type"]["llm_down"] == {"scenarios": 0, "passed": 0, "skipped": 1, "success_rate": None}
    assert s["latency_ms"]["p50"] is not None and s["latency_ms"]["p95"] >= s["latency_ms"]["p50"]
    assert "E2E 성공률" in e2e.table(s, rows)


def test_personal_eligibility_keeps_profile_ask_and_limit():
    c, _ = client()
    question = "내 상황에서 이 사업 신청 가능 여부를 판정해줘"
    scenarios = [
        {"id": "PE01", "type": "eligibility", "desc": "프로필 부족 시 확인 질문",
         "body": {"question": question},
         "expect": {"first_agent": "eligibility", "ask": True,
                    "reason_in": ["INSUFFICIENT_PROFILE"]}},
        {"id": "PE02", "type": "eligibility", "desc": "질문 횟수 상한 이후 진행",
         "body": {"question": question, "ask_count": 2},
         "expect": {"first_agent": "eligibility", "no_ask": True}},
    ]

    rows = by_id(e2e.run(c, None, scenarios=scenarios, log=lambda m: None))

    assert rows["PE01"]["passed"], rows["PE01"]["failures"]
    assert rows["PE02"]["passed"], rows["PE02"]["failures"]
    assert rows["PE01"]["reason_code"] == "INSUFFICIENT_PROFILE"
    assert rows["PE02"]["verdicts"]


def test_failures_are_reported_per_criterion():
    c, _ = client(graph_outcome="degraded", retrieve_error=True)
    rows = by_id(e2e.run(c, NOTICES[0], log=lambda m: None))
    assert not rows["G02"]["passed"] and any(f.startswith("graph:degraded") for f in rows["G02"]["failures"])
    # 검색 장애면 인용이 없다
    assert not rows["Q01"]["passed"] and any(f.startswith("citations:none") for f in rows["Q01"]["failures"])
    # 일반 내용 질문은 답했을 때만 인용을 요구한다(보류면 통과)
    assert rows["Q02"]["passed"], rows["Q02"]["failures"]


def test_eligibility_failure_and_carry_leak():
    c, _ = client(elig_fail=True)
    rows = by_id(e2e.run(c, NOTICES[0], [s for s in e2e.SCENARIOS if s["id"] in ("E01", "E02")], log=lambda m: None))
    assert rows["E01"]["failures"][0].startswith("outcome:failed")
    c, _ = client(leak_scope=True)
    rows = by_id(e2e.run(c, NOTICES[0], [s for s in e2e.SCENARIOS if s["id"] == "E03"], log=lambda m: None))
    assert rows["E03"]["failures"] == ["carry:범위 밖 공고 조각이 검색됨"]


def test_unresolved_and_out_of_scope_citations():
    sc = next(s for s in e2e.SCENARIOS if s["id"] == "Q01")
    body = e2e.build_body(sc, "N_REAL")
    events = [{"type": "route", "plan": ["notice_qa"]}, {"type": "citation", "chunk_ids": ["N_GONE#a:0", "N_REAL#b:1"]},
              {"type": "done", "outcome": "answered", "agents": ["notice_qa"]}]
    res = {"status": 200, "events": events, "latency_ms": 5}
    fails = e2e.check(sc, body, res, lambda n: n == "N_REAL")
    assert "citations:unresolved['N_GONE']" in fails and "citations:out_of_scope" in fails


def test_stream_problems_fail_first():
    sc = next(s for s in e2e.SCENARIOS if s["id"] == "D01")
    body = e2e.build_body(sc, None)
    assert e2e.check(sc, body, {"status": 401, "events": []}, lambda n: True) == ["stream:http_401"]
    two = [{"type": "done", "outcome": "answered"}] * 2
    assert e2e.check(sc, body, {"status": 200, "events": two}, lambda n: True) == ["stream:done_count:2"]
    err = [{"type": "error", "code": "SERVICE_DEGRADED"}]
    assert e2e.check(sc, body, {"status": 200, "events": err}, lambda n: True) == ["stream:error_event:SERVICE_DEGRADED"]


def test_wrong_token_gives_401_failures():
    c, _ = client(token="wrong")
    rows = e2e.run(c, NOTICES[0], [s for s in e2e.SCENARIOS if s["id"] in ("D01",)], log=lambda m: None)
    assert rows[0]["failures"] == ["stream:http_401"]


def test_build_body_fills_notice_placeholder():
    sc = next(s for s in e2e.SCENARIOS if s["id"] == "F01")
    b = e2e.build_body(sc, "BIZINFO:PBLN_9")
    assert b["last_notice_ids"] == ["BIZINFO:PBLN_9"] and b["notice_id"] is None and b["history"]
    sc = next(s for s in e2e.SCENARIOS if s["id"] == "N02")
    b = e2e.build_body(sc, "BIZINFO:PBLN_9")
    assert b["notice_id"] == "BIZINFO:PBLN_9" and b["agent"] == "notice_qa"


def test_notice_scenarios_skipped_without_notice():
    c, _ = client()
    rows = e2e.run(c, None, log=lambda m: None)
    skipped = {r["id"] for r in rows if r.get("skipped")}
    assert {s["id"] for s in e2e.SCENARIOS if s.get("needs_notice")} <= skipped


def test_percentile_nearest_rank():
    xs = list(range(1, 21))
    assert e2e.pct(xs, 50) == 10 and e2e.pct(xs, 95) == 19 and e2e.pct([7], 95) == 7 and e2e.pct([], 50) is None


def test_scenario_regions_exist():
    """없는 지역 코드를 보내면 지역 거르기가 조용히 꺼져 결과를 잘못 읽는다(REGION:11, 2026-12-27)."""
    from tools.graphrag.regions import RegionGraph

    nodes = RegionGraph().nodes
    used = {r for s in e2e.SCENARIOS if (r := (s["body"].get("profile") or {}).get("region"))}
    assert used and used <= set(nodes)


def test_main_needs_token(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("JIWONGAK_EVAL_TOKEN", raising=False)
    assert e2e.main(["--out", str(tmp_path / "o.json")]) == 2
    assert "JIWONGAK_EVAL_TOKEN" in capsys.readouterr().err
    assert e2e.DEFAULT_BASE_URL.startswith("https://")
