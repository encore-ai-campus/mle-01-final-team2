import asyncio

from agent.llm.providers import Completion, ProviderUnavailable
from agent.llm.router import LLMRouter, capture_llm_metrics, summarize_llm_metrics


class _Provider:
    kind = "openai_compat"
    data_policy = "self_hosted"

    def __init__(self, name, *, fail=False, usage=None):
        self.name, self.fail, self.usage = name, fail, usage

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
