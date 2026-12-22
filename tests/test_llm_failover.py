"""LLM 라우터 장애 전환 회귀 시험(2026-12-22, fix/llm-failover).

origin/main 5da16fb에서 가짜 provider로 재현한 결함:
1. generate: 스키마 검증 실패(LLMOutputError)면 다음 provider로 넘기지 않고, 차단기도 세지 않는다.
2. HTTP 400 등 기타 4xx(LLMError)는 generate·스트림 열기 모두 다음 provider로 넘기지 않는다.
3. 같은 Pod의 두 provider(vllm_primary·vllm_notice)를 차단기가 이름별로만 봐서, 응답 없는 Pod를 한 요청에서 세 번 기다린다.
   요청 전체의 기다림 상한도 없다.
그리고 지켜야 할 것: 모델 하나만의 오류(404 등)는 같은 호스트의 다른 모델을 막지 않는다. 외부 모델을 막은 역할은
장애 전환으로도 외부로 가지 않는다. 첫 토큰이 온 뒤의 긴 생성은 상한으로 끊지 않는다.

네트워크·GPU 없이 돈다(가짜 provider와 httpx.MockTransport).
실행: python -m unittest tests.test_llm_failover -v
"""
import asyncio
import importlib.util
import time
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("openai", "httpx", "pydantic"))
SKIP = "openai·httpx·pydantic이 필요하다"
MSG = [{"role": "user", "content": "질문"}]


def _llm():
    from agent import llm

    return llm


class Fake:
    """Provider 프로토콜을 따르는 가짜. mode: ok·down·host_down·output·bad_request·not_found·hang·slow_tokens."""

    kind = "openai_compat"

    def __init__(self, name, mode="ok", host="pod-a", data_policy="self_hosted", text="정상 답변입니다."):
        self.name, self.mode, self.host, self.data_policy, self.text = name, mode, host, data_policy, text
        self.calls = 0

    def _raise(self):
        llm = _llm()
        m = self.mode
        if m == "down":
            raise llm.ProviderUnavailable(f"{self.name}: 503")
        if m == "host_down":
            raise llm.HostUnavailable(f"{self.name}: APITimeoutError")
        if m == "not_found":
            raise llm.ProviderUnavailable(f"{self.name}: NotFoundError")
        if m == "output":
            raise llm.LLMOutputError(f"{self.name}: 스키마 검증 실패")
        if m == "bad_request":
            raise llm.LLMError(f"{self.name}: HTTP 400")

    async def generate(self, messages, schema=None):
        self.calls += 1
        if self.mode == "hang":
            await asyncio.sleep(30)
        if self.mode == "slow_down":  # 0.1초 뒤 Pod 시간 초과(제 시간 초과가 상한보다 짧은 경우)
            await asyncio.sleep(0.1)
            raise _llm().HostUnavailable(f"{self.name}: APITimeoutError")
        self._raise()
        return _llm().Completion(text=self.text, provider=self.name)

    async def stream(self, messages, usage=None):
        self.calls += 1
        if self.mode == "hang":
            await asyncio.sleep(30)
        self._raise()
        if self.mode == "slow_tokens":
            for t in ("첫 문장. ", "둘째 ", "셋째 ", "끝."):
                yield t
                await asyncio.sleep(0.15)
            return
        yield self.text

    async def health(self):
        return self.mode == "ok"


def make_router(*provs, roles=None, allow_external=("answer", "answer_notice"), budget=None, **kw):
    llm = _llm()
    providers = {p.name: p for p in provs}
    providers.setdefault("rule_template", llm.TemplateProvider())
    names = [p.name for p in provs]
    roles = roles or {"answer": [*names, "rule_template"], "route": names}
    extra = {} if budget is None else {"request_budget_s": budget}
    return llm.LLMRouter(providers, roles, allow_external_roles=set(allow_external), **extra, **kw)


def run(coro):
    return asyncio.run(coro)


async def _stream_text(r, role):
    h = await r.open_stream(role, MSG)
    return h, "".join([t async for t in h.tokens()])


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestOutputAndRequestErrorsFailOver(unittest.TestCase):
    def test_schema_failure_moves_to_next_provider(self):
        a, b = Fake("vllm_primary", "output"), Fake("openai_default", host="openai", data_policy="external")
        r = make_router(a, b)
        c = run(r.generate("route", MSG))
        self.assertEqual(c.provider, "openai_default")
        self.assertEqual(r._breakers["vllm_primary"].failures, 1)  # 깨진 출력도 그 모델의 실패로 센다

    def test_all_schema_failures_raise_output_error(self):
        llm = _llm()
        r = make_router(Fake("vllm_primary", "output"), Fake("vllm_alt", "output", host="pod-b"))
        with self.assertRaises(llm.LLMOutputError):
            run(r.generate("route", MSG))

    def test_repeated_schema_failures_open_breaker(self):
        """깨진 JSON만 내는 모델을 매번 다시 부르지 않는다(장애 정답표 R04·R09: 14번·8번 호출)."""
        llm = _llm()
        a = Fake("vllm_primary", "output")
        r = make_router(a, fail_threshold=3, cooldown_s=30)
        for _ in range(6):
            with self.assertRaises(llm.LLMError):
                run(r.generate("route", MSG))
        self.assertEqual(a.calls, 3)

    def test_http_400_generate_moves_to_next_provider(self):
        b = Fake("vllm_alt", host="pod-b")
        c = run(make_router(Fake("vllm_primary", "bad_request"), b).generate("route", MSG))
        self.assertEqual(c.provider, "vllm_alt")

    def test_http_400_stream_open_moves_to_next_provider(self):
        h, text = run(_stream_text(make_router(Fake("vllm_primary", "bad_request"), Fake("vllm_alt", host="pod-b")),
                                   "answer"))
        self.assertEqual(h.provider, "vllm_alt")
        self.assertEqual(text, "정상 답변입니다.")


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestSharedHost(unittest.TestCase):
    def roles(self):
        return {"route": ["vllm_primary", "openai_default"],
                "answer_notice": ["vllm_notice", "vllm_primary", "openai_default", "rule_template"]}

    def test_host_timeout_skips_sibling_in_same_request(self):
        """route가 Pod 시간 초과를 겪으면 같은 요청의 answer_notice는 같은 Pod의 두 provider를 다시 기다리지 않는다."""
        llm = _llm()
        prim, notice = Fake("vllm_primary", "host_down"), Fake("vllm_notice", "host_down")
        ext = Fake("openai_default", host="openai", data_policy="external")
        r = make_router(prim, notice, ext, roles=self.roles())

        async def go():
            with llm.llm_request_scope():
                await r.generate("route", MSG)
                return await _stream_text(r, "answer_notice")

        h, _ = run(go())
        self.assertEqual(h.provider, "openai_default")
        self.assertEqual(prim.calls + notice.calls, 1)  # 첫 route 한 번만 기다린다(전에는 3번)

    def test_host_breaker_is_shared_across_requests(self):
        prim, notice = Fake("vllm_primary", "host_down"), Fake("vllm_notice", "host_down")
        ext = Fake("openai_default", host="openai", data_policy="external")
        r = make_router(prim, notice, ext, roles=self.roles(), fail_threshold=3, cooldown_s=30)
        for _ in range(5):
            run(r.generate("route", MSG))
            run(_stream_text(r, "answer_notice"))
        self.assertLessEqual(prim.calls + notice.calls, 3)  # 호스트 단위로 3번 실패하면 두 provider 모두 쉰다

    def test_model_only_error_does_not_block_sibling(self):
        """404처럼 모델 하나만의 오류는 같은 Pod의 다른 모델을 막지 않는다."""
        notice, prim = Fake("vllm_notice", "not_found"), Fake("vllm_primary")
        r = make_router(notice, prim, roles=self.roles(), fail_threshold=1)
        for _ in range(3):
            h, _ = run(_stream_text(r, "answer_notice"))
            self.assertEqual(h.provider, "vllm_primary")
        self.assertEqual(r.status()["vllm_primary"], "closed")

    def test_schema_failure_does_not_block_sibling(self):
        notice, prim = Fake("vllm_notice", "output"), Fake("vllm_primary")
        r = make_router(notice, prim, roles={"x": ["vllm_notice"], "route": ["vllm_primary"]}, fail_threshold=1)
        with self.assertRaises(_llm().LLMError):
            run(r.generate("x", MSG))
        self.assertEqual(run(r.generate("route", MSG)).provider, "vllm_primary")


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestRequestBudget(unittest.TestCase):
    def test_hanging_generate_is_cut_at_budget(self):
        """응답 없는 모델을 상한에서 끊고, 상한을 다 썼으므로 다른 모델은 부르지 않고 템플릿으로 끝낸다."""
        llm = _llm()
        hang, ext = Fake("vllm_primary", "hang"), Fake("openai_default", host="openai", data_policy="external")
        r = make_router(hang, ext, budget=0.3)

        async def go():
            with llm.llm_request_scope():
                t = time.perf_counter()
                c = await r.generate("answer", MSG)
                return c, time.perf_counter() - t

        c, took = run(go())
        self.assertEqual(c.provider, "rule_template")
        self.assertEqual(ext.calls, 0)
        self.assertLess(took, 2.0)

    def test_fallback_runs_when_budget_left(self):
        """제 시간 초과(운영 90초)가 상한(120초)보다 짧으면 남은 시간으로 다음 모델을 부른다."""
        llm = _llm()
        slow, ext = Fake("vllm_primary", "slow_down"), Fake("openai_default", host="openai", data_policy="external")
        r = make_router(slow, ext, budget=1.0)

        async def go():
            with llm.llm_request_scope():
                return await r.generate("route", MSG)

        self.assertEqual(run(go()).provider, "openai_default")

    def test_hanging_stream_before_first_token_goes_to_template(self):
        llm = _llm()
        r = make_router(Fake("vllm_primary", "hang"), budget=0.3)

        async def go():
            with llm.llm_request_scope():
                t = time.perf_counter()
                h = await r.open_stream("answer", MSG)
                return h, time.perf_counter() - t

        h, took = run(go())
        self.assertTrue(h.degraded)
        self.assertLess(took, 2.0)

    def test_exhausted_budget_skips_models_but_keeps_template(self):
        llm = _llm()
        a, b = Fake("vllm_primary", "hang"), Fake("vllm_alt", host="pod-b")
        r = make_router(a, b, budget=0.2)

        async def go():
            with llm.llm_request_scope():
                await r.open_stream("answer", MSG)       # 상한을 다 쓴다
                return await r.open_stream("answer", MSG)

        h = run(go())
        self.assertTrue(h.degraded)
        self.assertEqual(b.calls, 0)  # 상한을 다 쓴 뒤에는 다른 모델을 더 부르지 않는다

    def test_long_generation_after_first_token_is_not_cut(self):
        """상한은 첫 토큰까지의 기다림에만 건다. 받기 시작한 긴 답은 끊지 않는다."""
        llm = _llm()
        r = make_router(Fake("vllm_primary", "slow_tokens"), budget=0.3)

        async def go():
            with llm.llm_request_scope():
                return await _stream_text(r, "answer")

        h, text = run(go())
        self.assertFalse(h.degraded)
        self.assertEqual(text, "첫 문장. 둘째 셋째 끝.")

    def test_no_scope_means_no_budget(self):
        """요청 범위 밖(평가 도구·배치)에서는 상한을 걸지 않는다."""
        r = make_router(Fake("vllm_primary", "slow_tokens"), budget=0.01)
        h, _ = run(_stream_text(r, "answer"))
        self.assertEqual(h.provider, "vllm_primary")

    def test_load_router_reads_budget(self):
        llm = _llm()
        r = llm.load_router(env={"LLM_REQUEST_BUDGET_S": "45"}, env_file=None)
        self.assertEqual(r.request_budget_s, 45.0)
        self.assertEqual(llm.load_router(env={}, env_file=None).request_budget_s, 120.0)


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestDataPolicy(unittest.TestCase):
    def test_failover_never_reaches_blocked_external(self):
        """answer를 외부로 막은 구성: 9B가 400·깨진 출력·Pod 장애여도 OpenAI를 부르지 않고 템플릿으로 끝난다."""
        for mode in ("bad_request", "output", "host_down", "hang"):
            ext = Fake("openai_default", host="openai", data_policy="external")
            r = make_router(Fake("vllm_primary", mode), ext, allow_external=(), budget=0.2)

            async def go(r=r):
                with _llm().llm_request_scope():
                    h = await r.open_stream("answer", MSG)
                    c = await r.generate("answer", MSG)
                    return h, c

            h, c = run(go())
            self.assertTrue(h.degraded, mode)
            self.assertEqual(c.provider, "rule_template", mode)
            self.assertEqual(ext.calls, 0, mode)


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestProviderErrorMapping(unittest.TestCase):
    """OpenAICompatProvider: 연결 실패·시간 초과·게이트웨이 오류(502~504)는 호스트 장애, 404·500·429는 모델 장애, 400은 요청 오류."""

    def call(self, status=None, exc=None, stream=False):
        import httpx

        from agent.llm import OpenAICompatProvider

        def handler(request):
            if exc is not None:
                raise exc
            return httpx.Response(status, json={"error": {"message": "x"}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://pod-a")
        p = OpenAICompatProvider("vllm_primary", base_url="http://pod-a/v1", model="m", http_client=client)

        async def go():
            if stream:
                return [t async for t in p.stream(MSG)]
            return await p.generate(MSG)

        return p, go

    def assert_raises(self, cls, not_cls=None, **kw):
        for stream in (False, True):
            _, go = self.call(stream=stream, **kw)
            with self.assertRaises(cls) as cm:
                run(go())
            if not_cls is not None:
                self.assertNotIsInstance(cm.exception, not_cls)

    def test_provider_has_host_key(self):
        p, _ = self.call(status=200)
        self.assertEqual(p.host, "http://pod-a")

    def test_connect_error_is_host_unavailable(self):
        import httpx

        self.assert_raises(_llm().HostUnavailable, exc=httpx.ConnectError("refused"))

    def test_timeout_is_host_unavailable(self):
        import httpx

        self.assert_raises(_llm().HostUnavailable, exc=httpx.ReadTimeout("slow"))

    def test_gateway_errors_are_host_unavailable(self):
        for status in (502, 503, 504):
            self.assert_raises(_llm().HostUnavailable, status=status)

    def test_model_errors_are_not_host_wide(self):
        llm = _llm()
        for status in (404, 429, 500):
            self.assert_raises(llm.ProviderUnavailable, not_cls=llm.HostUnavailable, status=status)

    def test_bad_request_is_plain_llm_error(self):
        llm = _llm()
        self.assert_raises(llm.LLMError, not_cls=llm.ProviderUnavailable, status=400)


if __name__ == "__main__":
    unittest.main()
