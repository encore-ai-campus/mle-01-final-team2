import asyncio
import json
import logging

import pytest

from agent.llm.providers import Completion, ProviderUnavailable
from agent.llm.router import (
    AllProvidersFailed,
    LLMRouter,
    capture_llm_metrics,
    llm_call_context,
    summarize_llm_metrics,
)


class _Provider:
    kind = "openai_compat"
    data_policy = "self_hosted"

    def __init__(self, name, *, fail=False, usage=None):
        self.name, self.fail, self.usage = name, fail, usage
        self.model = f"{name}-model"

    async def generate(self, messages, schema=None):
        await asyncio.sleep(0.005)
        if self.fail:
            raise ProviderUnavailable(self.name)
        return Completion(text="ok", provider=self.name, model=f"{self.name}-model", usage=self.usage or {})

    async def health(self):
        return True

    def stream(self, messages, usage=None):
        async def generate():
            if usage is not None and self.usage:
                usage.update(self.usage)
            yield "ok"
        return generate()


def _router():
    return LLMRouter({"primary": _Provider("primary", fail=True),
                      "backup": _Provider("backup", usage={"prompt_tokens": 7, "completion_tokens": 3})},
                     {"route": ["primary", "backup"]})


def test_provider_fallback_and_usage_are_counted_once_per_logical_call():
    async def run():
        with capture_llm_metrics("run-1", "case-1") as metrics:
            await _router().generate("route", [{"role": "user", "content": "synthetic"}])
            return summarize_llm_metrics(metrics)

    result = asyncio.run(run())
    assert result["logical_call_count"] == 1
    assert result["provider_attempt_count"] == 2
    assert result["fallback_count"] == 1
    assert result["retry_count"] == 0
    assert result["token_usage"] == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": None}
    assert [item["status"] for item in result["calls"][0]["provider_attempts"]] == ["unavailable", "success"]
    assert result["calls"][0]["provider"] == "backup"
    assert result["calls"][0]["elapsed_ms"] is not None


def test_same_provider_retry_is_not_counted_as_cross_provider_fallback():
    class FlakyOnce(_Provider):
        def __init__(self):
            super().__init__("same")
            self.calls = 0

        async def generate(self, messages, schema=None):
            self.calls += 1
            if self.calls == 1:
                raise ProviderUnavailable(self.name)
            return Completion(text="ok", provider=self.name, usage={})

    provider = FlakyOnce()
    router = LLMRouter({"same": provider}, {"route": ["same", "same"]})

    async def run():
        with capture_llm_metrics("retry-run", "retry-case") as metrics:
            await router.generate("route", [{"role": "user", "content": "synthetic"}])
            return summarize_llm_metrics(metrics)

    result = asyncio.run(run())
    assert result["logical_call_count"] == 1
    assert result["provider_attempt_count"] == 2
    assert result["retry_count"] == 1
    assert result["fallback_count"] == 0


def test_concurrent_runs_keep_llm_metrics_isolated_and_missing_usage_is_unknown():
    router = LLMRouter({"ok": _Provider("ok")}, {"route": ["ok"]})

    async def run(run_id):
        with capture_llm_metrics(run_id, f"case-{run_id}") as metrics:
            await asyncio.gather(*[
                router.generate("route", [{"role": "user", "content": str(i)}]) for i in range(2)
            ])
            return summarize_llm_metrics(metrics)

    first, second = asyncio.run(_both(run))
    assert first["run_id"] == "a" and second["run_id"] == "b"
    assert first["logical_call_count"] == second["logical_call_count"] == 2
    assert first["provider_attempt_count"] == second["provider_attempt_count"] == 2
    assert first["token_usage"] == {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    assert second["token_usage"] == first["token_usage"]


def test_stream_usage_is_recorded_when_stream_closes():
    router = LLMRouter({"ok": _Provider("ok", usage={"prompt_tokens": 4, "completion_tokens": 2})},
                       {"answer": ["ok"]})

    async def run():
        with capture_llm_metrics("stream-run", "stream-case") as metrics:
            handle = await router.open_stream("answer", [{"role": "user", "content": "synthetic"}])
            async for _ in handle.tokens():
                pass
            return summarize_llm_metrics(metrics)

    result = asyncio.run(run())
    assert result["logical_call_count"] == 1
    assert result["provider_attempt_count"] == 1
    assert result["token_usage"] == {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": None}


async def _both(run):
    return await asyncio.gather(run("a"), run("b"))


def _trace_records(caplog):
    prefix = "llm_call_trace "
    return [json.loads(record.getMessage()[len(prefix):]) for record in caplog.records
            if record.getMessage().startswith(prefix)]


def test_call_trace_is_opt_in_and_does_not_change_metrics_contract(monkeypatch, caplog):
    monkeypatch.delenv("LLM_CALL_TRACE_ENABLED", raising=False)
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")
    router = LLMRouter({"ok": _Provider("ok")}, {"route": ["ok"]})

    async def run():
        with capture_llm_metrics("off-run", "off-case") as metrics:
            with llm_call_context(purpose="test-purpose", agent="test-agent", call_site="test.site"):
                await router.generate("route", [{"role": "user", "content": "private prompt sentinel"}])
            return summarize_llm_metrics(metrics)

    result = asyncio.run(run())
    assert result["logical_call_count"] == 1
    assert not _trace_records(caplog)
    assert "purpose" not in result["calls"][0]
    assert "_purpose" not in result["calls"][0]


def test_call_trace_logs_safe_attribution_model_status_and_fallback(monkeypatch, caplog):
    monkeypatch.setenv("LLM_CALL_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")
    router = _router()

    async def run():
        with capture_llm_metrics("trace-run-1", "trace-case-1") as metrics:
            with llm_call_context(purpose="intent_route", agent="orchestrator",
                                  call_site="orchestrator.plan.route_model"):
                await router.generate("route", [{"role": "user", "content": "private prompt sentinel"}])
            return summarize_llm_metrics(metrics)

    result = asyncio.run(run())
    records = _trace_records(caplog)
    assert result["logical_call_count"] == 1
    assert len(records) == 1
    record = records[0]
    assert (record["purpose"], record["agent"], record["call_site"]) == (
        "intent_route", "orchestrator", "orchestrator.plan.route_model")
    assert (record["call_seq"], record["model"], record["status"]) == (1, "backup-model", "success")
    assert record["first_output_ms"] is not None and record["first_output_ms"] >= 0
    assert record["fallback_count"] == 1 and record["retry_count"] == 0
    assert record["provider_attempts"][0]["status"] == "ProviderUnavailable"
    assert "private prompt sentinel" not in caplog.text


def test_stream_trace_records_first_model_output_and_cancellation(monkeypatch, caplog):
    monkeypatch.setenv("LLM_CALL_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")

    class PendingStream(_Provider):
        def stream(self, messages, usage=None):
            async def generate():
                yield "first"
                await asyncio.Event().wait()
            return generate()

    router = LLMRouter({"ok": PendingStream("ok")}, {"answer": ["ok"]})

    async def run():
        with capture_llm_metrics("stream-trace", "case") as metrics:
            with llm_call_context(purpose="answer_generate", agent="notice_qa",
                                  call_site="notice_qa.n_answer.open_stream"):
                handle = await router.open_stream("answer", [{"role": "user", "content": "private prompt sentinel"}])
                tokens = handle.tokens()
                assert await anext(tokens) == "first"
                await handle.aclose(failed="CancelledError")
                await tokens.aclose()
            return summarize_llm_metrics(metrics)

    result = asyncio.run(run())
    record, = _trace_records(caplog)
    assert result["logical_call_count"] == 1
    assert record["status"] == "cancelled"
    assert record["first_output_ms"] is not None and record["first_output_ms"] >= 0
    assert record["model"] == "ok-model"
    assert "private prompt sentinel" not in caplog.text


def test_call_trace_sequence_and_context_are_isolated_for_parallel_requests(monkeypatch, caplog):
    monkeypatch.setenv("LLM_CALL_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")
    router = LLMRouter({"ok": _Provider("ok")}, {"route": ["ok"]})

    async def run(run_id):
        with capture_llm_metrics(run_id, f"case-{run_id}") as metrics:
            async def one(i):
                with llm_call_context(purpose=f"purpose-{i}", agent=f"agent-{run_id}",
                                      call_site=f"site.{i}"):
                    await router.generate("route", [{"role": "user", "content": "synthetic"}])
            await asyncio.gather(one(1), one(2))
            return summarize_llm_metrics(metrics)

    first, second = asyncio.run(_both(run))
    records = _trace_records(caplog)
    assert first["logical_call_count"] == second["logical_call_count"] == 2
    assert len({r["run_id"] for r in records}) == 2
    for run_id in ("a", "b"):
        own = [r for r in records if r["agent"] == f"agent-{run_id}"]
        assert sorted(r["call_seq"] for r in own) == [1, 2]
        assert {r["agent"] for r in own} == {f"agent-{run_id}"}
        assert {r["purpose"] for r in own} == {"purpose-1", "purpose-2"}


def test_call_trace_distinguishes_timeout_and_retry(monkeypatch, caplog):
    monkeypatch.setenv("LLM_CALL_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")

    class TimedOut(_Provider):
        async def generate(self, messages, schema=None):
            raise TimeoutError("private provider detail")

    router = LLMRouter({"slow": TimedOut("slow"), "ok": _Provider("ok")},
                       {"route": ["slow", "ok"]})

    async def run():
        with capture_llm_metrics("timeout-run", "timeout-case"), \
                llm_call_context(purpose="intent_route", agent="orchestrator", call_site="test.timeout"):
            await router.generate("route", [{"role": "user", "content": "private prompt sentinel"}])

    asyncio.run(run())
    record, = _trace_records(caplog)
    assert record["status"] == "success"
    assert record["fallback_count"] == 1
    assert record["provider_attempts"][0]["status"] == "TimeoutError"
    assert "private provider detail" not in caplog.text
    assert "private prompt sentinel" not in caplog.text


def test_call_trace_terminal_timeout_is_not_reported_as_success(monkeypatch, caplog):
    monkeypatch.setenv("LLM_CALL_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")
    class TimedOut(_Provider):
        async def generate(self, messages, schema=None):
            raise TimeoutError("timeout")

    router = LLMRouter({"slow": TimedOut("slow")}, {"route": ["slow"]})

    async def run():
        with capture_llm_metrics("failed-run", "failed-case"), \
                llm_call_context(purpose="qa_query_rewrite", agent="notice_qa", call_site="test.failure"):
            await router.generate("route", [{"role": "user", "content": "synthetic"}])

    with pytest.raises(AllProvidersFailed):
        asyncio.run(run())
    record, = _trace_records(caplog)
    assert record["status"] == "timeout"


def test_call_trace_counts_same_provider_retry_separately_from_fallback(monkeypatch, caplog):
    monkeypatch.setenv("LLM_CALL_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")

    class FlakyOnce(_Provider):
        def __init__(self):
            super().__init__("same")
            self.calls = 0

        async def generate(self, messages, schema=None):
            self.calls += 1
            if self.calls == 1:
                raise ProviderUnavailable(self.name)
            return Completion(text="ok", provider=self.name, model=self.model, usage={})

    provider = FlakyOnce()
    router = LLMRouter({"same": provider}, {"route": ["same", "same"]})

    async def run():
        with capture_llm_metrics("retry-trace", "retry-case"), \
                llm_call_context(purpose="qa_query_rewrite", agent="notice_qa", call_site="test.retry"):
            await router.generate("route", [{"role": "user", "content": "synthetic"}])

    asyncio.run(run())
    record, = _trace_records(caplog)
    assert record["retry_count"] == 1
    assert record["fallback_count"] == 0
    assert [attempt["status"] for attempt in record["provider_attempts"]] == ["ProviderUnavailable", "success"]


def test_text2cypher_callsite_is_attributed_without_logging_prompt(monkeypatch, caplog):
    monkeypatch.setenv("LLM_CALL_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO, logger="jiwongak.llm.call_trace")

    class NoneProvider(_Provider):
        async def generate(self, messages, schema=None):
            return Completion(text="NONE", provider=self.name, model=self.model, usage={})

    router = LLMRouter({"extractor": NoneProvider("extractor")}, {"extract": ["extractor"]})
    from agent.rag.text2cypher import build_text2cypher, run_text2cypher

    async def run():
        with capture_llm_metrics():
            return await run_text2cypher(build_text2cypher(router, object()), "private query sentinel")

    asyncio.run(run())
    record, = _trace_records(caplog)
    assert (record["purpose"], record["agent"], record["call_site"]) == (
        "text2cypher_generate", "graph_query", "text2cypher.n_generate")
    assert record["model"] == "extractor-model" and record["status"] == "success"
    assert "private query sentinel" not in caplog.text
