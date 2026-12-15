"""자체 호스팅 모델 동시 요청 상한(VLLM_MAX_CONCURRENCY, 2026-12-15)."""
import asyncio
import unittest
from types import SimpleNamespace

from agent.llm.providers import OpenAICompatProvider


class _Fake:
    def __init__(self):
        self.now = self.peak = 0

    async def create(self, **kw):
        self.now += 1
        self.peak = max(self.peak, self.now)
        try:
            await asyncio.sleep(0.02)
            if kw.get("stream"):
                return _Stream(self)
            msg = SimpleNamespace(content="ok", tool_calls=None)
            return SimpleNamespace(model="m", choices=[SimpleNamespace(message=msg, finish_reason="stop")],
                                   usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1))
        finally:
            if not kw.get("stream"):
                self.now -= 1


class _Stream:
    def __init__(self, fake):
        self.fake, self.i = fake, 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.sleep(0.01)
        self.i += 1
        if self.i > 3:
            raise StopAsyncIteration
        delta = SimpleNamespace(content="가")
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=delta)])

    async def close(self):
        self.fake.now -= 1


def _provider(n):
    p = OpenAICompatProvider("v", base_url="http://x/v1", model="m", max_concurrency=n)
    fake = _Fake()
    p._client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return p, fake


async def _mixed(p):
    async def gen():
        return await p.generate([{"role": "user", "content": "q"}])

    async def stream():
        return "".join([t async for t in p.stream([{"role": "user", "content": "q"}])])

    return await asyncio.gather(stream(), *[gen() for _ in range(5)], stream())


class ConcurrencyTest(unittest.TestCase):
    def test_limit_one_serializes_generate_and_stream(self):
        p, fake = _provider(1)
        out = asyncio.run(_mixed(p))
        self.assertEqual(fake.peak, 1)
        self.assertEqual(out[0], "가가가")

    def test_default_is_unlimited(self):
        p, fake = _provider(0)
        asyncio.run(_mixed(p))
        self.assertGreater(fake.peak, 1)


if __name__ == "__main__":
    unittest.main()
