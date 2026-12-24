"""요청별 비용 기록(api/core/cost.py, tools/request_cost.py). 네트워크·모델 없이 돈다."""
import asyncio
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import yaml
from fastapi.testclient import TestClient

from agent.llm.providers import Completion, LLMOutputError
from agent.llm.router import LLMRouter, _busy_ms, capture_llm_metrics, summarize_llm_metrics
from api.core import cost
from api.core.config import Settings
from api.core.metrics import Metrics
from api.dependencies import get_orchestrator
from api.dependencies.auth import CurrentUser, get_current_user
from api.main import create_app
from tools import request_cost

PRICING = {"gpu_usd_per_hour": 0.36, "providers": {
    "gpu": {"kind": "self_hosted"}, "ext": {"kind": "external", "price": {"prompt": 0.1, "completion": 0.5}},
    "ext_new": {"kind": "external", "price": None}}}


def summary(*calls, busy=None):
    calls = [{"provider": p, "prompt_tokens": i, "completion_tokens": o} for p, i, o in calls]
    return {"logical_call_count": len(calls), "calls": calls, "busy_ms": busy or {},
            "token_usage": {"prompt_tokens": sum(c["prompt_tokens"] or 0 for c in calls), "completion_tokens": sum(c["completion_tokens"] or 0 for c in calls)}}


def test_self_hosted_is_gpu_time_and_external_is_tokens():
    e = cost.estimate(summary(("gpu", 1000, 100), ("ext", 2000, 400), busy={"gpu": 2000, "ext": 9000}), PRICING)
    assert e["gpu_s"] == 2 and e["usd_self_hosted"] == pytest.approx(0.0002)
    assert e["usd_external"] == pytest.approx(0.0004) and e["usd"] == pytest.approx(0.0006)
    assert e["priced"] and e["tokens_in"] == 3000 and e["providers"] == ["ext", "gpu"]


@pytest.mark.parametrize("call", [("ext_new", 10, 10), ("ext", None, None), ("모르는 곳", 10, 10)])
def test_unknown_price_or_tokens_is_not_zero_cost(call):
    assert cost.estimate(summary(call, busy={call[0]: 10}), PRICING)["priced"] is False


def test_failed_call_is_counted_but_costs_nothing():
    e = cost.estimate(summary((None, None, None)), PRICING)
    assert (e["calls"], e["failed_calls"], e["usd"], e["priced"]) == (1, 1, 0, True)


def test_overlapping_calls_count_gpu_time_once():
    spans = [(0, 2), (1, 3), (5, 6), (5.2, 5.4)]
    assert _busy_ms([{"provider": "gpu", "_t0": a, "_t1": b} for a, b in spans]) == {"gpu": 4000}


def test_router_gives_busy_time_for_parallel_calls():
    class P:
        name, kind, data_policy = "gpu", "openai_compat", "self_hosted"

        async def generate(self, messages, schema=None):
            await asyncio.sleep(0.05)
            return Completion(text="ok", provider="gpu", usage={"prompt_tokens": 1, "completion_tokens": 1})

    async def run():
        with capture_llm_metrics() as m:
            r = LLMRouter({"gpu": P()}, {"x": ["gpu"]})
            await asyncio.gather(*[r.generate("x", []) for _ in range(4)])
            return summarize_llm_metrics(m)

    s = asyncio.run(run())
    assert s["busy_ms"]["gpu"] < sum(c["elapsed_ms"] for c in s["calls"]) / 2
    assert not any(k.startswith("_") for c in s["calls"] for k in c)


def test_measuring_only_does_not_change_model_choice():
    """초안 요청은 재기만 한다. 형식 오류를 이어 세어 다음 모델로 넘기지 않는다."""
    class Bad:
        name, kind, data_policy, n = "bad", "openai_compat", "self_hosted", 0

        async def generate(self, messages, schema=None):
            self.n += 1
            raise LLMOutputError("x")

    async def run(p):
        r = LLMRouter({"bad": p}, {"x": ["bad"]}, fail_threshold=2)
        with capture_llm_metrics(share_bad_output=False):
            for _ in range(5):
                with pytest.raises(LLMOutputError):
                    await r.generate("x", [], schema=dict)

    p = Bad()
    asyncio.run(run(p))
    assert p.n == 5


def test_repo_config_prices_every_provider():
    cfg = yaml.safe_load((cost.ROOT / "config" / "models.yaml").read_text(encoding="utf-8"))
    p = cost.load_pricing(cfg, {})
    assert p["gpu_usd_per_hour"] > 0
    assert p["providers"]["vllm_notice"]["kind"] == "self_hosted" and p["providers"]["openai_default"]["price"]
    assert "rule_template" not in p["providers"]
    assert cost.load_pricing(cfg, {"OPENAI_MODEL": "새 모델"})["providers"]["openai_default"]["price"] is None  # 옛 단가로 세지 않는다


@pytest.fixture
def logged(tmp_path, monkeypatch):
    path = tmp_path / "cost.jsonl"
    monkeypatch.setattr(cost, "PATH", path)
    monkeypatch.setattr(cost, "_pricing", lambda: PRICING)
    monkeypatch.setattr("api.core.config.get_settings", lambda s=Settings(_env_file=None, REQUEST_COST_LOG=True): s)
    return path


def ask(done):
    async def fake(_graph, _req):
        yield done

    app = create_app()
    app.dependency_overrides.update({get_orchestrator: lambda: None, get_current_user: lambda: CurrentUser(f"user-{uuid.uuid4()}", "user")})
    with mock.patch("agent.orchestrator.run_orchestrated", fake):
        r = TestClient(app).post("/api/chat", json={"question": "비밀 질문입니다", "notice_id": "BIZINFO:1"})
    assert r.status_code == 200 and "event: done" in r.text
    return app


DONE = {"type": "done", "outcome": "answered", "agents": ["notice_qa"], "runs": [], "timing": {"total_ms": 3100},
        "llm_metrics": summary(("gpu", 900, 50), busy={"gpu": 1500})}


def test_chat_leaves_one_line_without_question_or_user(logged):
    app = ask(DONE)
    row, = [json.loads(x) for x in logged.read_text(encoding="utf-8").splitlines()]
    assert (row["feature"], row["agents"], row["outcome"], row["elapsed_ms"], row["gpu_s"]) == ("chat", ["notice_qa"], "answered", 3100, 1.5)
    assert not any(x in json.dumps(row, ensure_ascii=False) for x in ("비밀", "user-", "BIZINFO"))
    text = app.state.metrics.render().decode()
    assert 'jiwongak_request_cost_requests_total{feature="chat",priced="yes"} 1.0' in text


def test_off_by_default_outside_production(logged, monkeypatch):
    for env, exists in (("local", False), ("prod", True)):
        monkeypatch.setattr("api.core.config.get_settings", lambda e=env: SimpleNamespace(request_cost_log=None, environment=e))
        cost.record(SimpleNamespace(state=SimpleNamespace()), "chat", DONE["llm_metrics"])
        assert logged.exists() is exists


def test_blank_setting_means_default():
    assert Settings(_env_file=None, REQUEST_COST_LOG="").request_cost_log is None


def test_write_failure_keeps_answer(logged, monkeypatch):
    monkeypatch.setattr(cost, "append", mock.Mock(side_effect=OSError))
    ask(DONE)


def test_track_records_failed_request_too(logged):
    class P:
        name, kind, data_policy = "gpu", "openai_compat", "self_hosted"

        async def generate(self, messages, schema=None):
            return Completion(text="ok", provider="gpu", usage={"prompt_tokens": 5, "completion_tokens": 1})

    app = SimpleNamespace(state=SimpleNamespace(metrics=Metrics()))

    async def run():
        with cost.track(app, "draft"):
            pass  # 모델을 안 부르면 남기지 않는다
        with cost.track(app, "draft"):
            await LLMRouter({"gpu": P()}, {"x": ["gpu"]}).generate("x", [])
            raise KeyError

    with pytest.raises(KeyError):
        asyncio.run(run())
    row, = request_cost.load(logged)
    assert row["feature"] == "draft" and row["tokens_in"] == 5


def test_rotation_and_summary(logged, monkeypatch):
    monkeypatch.setattr(cost, "MAX_BYTES", 10)
    base = {"at": "2026-12-24T01:00:00+00:00", "feature": "chat", "agents": ["notice_qa"], "tokens_in": 10, "tokens_out": 2, "usd_external": 0}
    cost.append({**base, "usd": 0.001, "priced": True})
    cost.append({**base, "usd": 0.0, "priced": False, "agents": []})
    assert Path(str(logged) + ".1").exists()
    rows = request_cost.load(logged)
    total = request_cost.summarize(rows)[-1]
    assert (total["requests"], total["unpriced"], total["usd_mean"]) == (2, 1, 0.001)
    assert "chat:notice_qa" in request_cost.table(request_cost.summarize(rows))
    assert request_cost.load(logged, "2026-12-25") == []
