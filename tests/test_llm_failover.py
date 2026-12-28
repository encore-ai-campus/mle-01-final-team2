"""LLM 라우터 장애 전환 회귀 시험(2026-12-22, fix/llm-failover).

가짜 provider로 재현한 결함:
1. HTTP 400 등 기타 4xx(LLMError)는 generate·스트림 열기 모두 다음 provider로 넘기지 않는다.
2. 같은 Pod의 두 provider(vllm_primary·vllm_notice)를 차단기가 이름별로만 봐서, 응답 없는 Pod를 한 요청에서 세 번 기다린다.
   요청 전체의 기다림 상한도 없다.
3. (검토 결함) 요청 상한 때문에 끊은 호출을 서버 장애로 세어, 남은 시간이 적은 요청 몇 건이면 정상 서버의 차단기가 열린다.
4. (검토 결함) 호스트 차단기의 쿨다운이 끝나면 같은 호스트의 다른 모델로 요청이 한꺼번에 간다.
5. main의 요청 단위 형식 오류 한도(_bad_lock)와 요청 상한·취소가 만나도 잠금이 남지 않아야 한다.
그리고 지켜야 할 것: 모델 하나만의 오류(404 등)는 같은 호스트의 다른 모델을 막지 않는다. 형식 오류(LLMOutputError)는
프로세스 전체 차단기에 세지 않는다(한 사용자가 점검 모델 출력을 깨뜨려 다른 사용자의 점검을 끄지 못하게, PR 476).
외부 모델을 막은 역할은 장애 전환으로도 외부로 가지 않는다. 첫 토큰이 온 뒤의 긴 생성은 상한으로 끊지 않는다.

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
        if self.mode == "slow_ok":  # 정상 서버지만 0.3초 걸린다
            await asyncio.sleep(0.3)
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
    def test_output_errors_do_not_open_process_breaker(self):
        """형식 오류는 요청 안에서만 센다(PR 476). 사용자 A의 깨진 점검 3건이 사용자 B의 점검 모델을 끄면 안 된다."""
        llm = _llm()
        a = Fake("vllm_primary", "output")
        r = make_router(a, fail_threshold=3, cooldown_s=30)
        for _ in range(3):
            with self.assertRaises(llm.LLMError):
                run(r.generate("route", MSG))
        self.assertEqual(r.status()["vllm_primary"], "closed")
        a.mode = "ok"
        self.assertEqual(run(r.generate("route", MSG)).provider, "vllm_primary")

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


class Probed(Fake):
    """서버 확인(responds)에 답하는 가짜. alive는 확인마다 하나씩 꺼내 쓰고 마지막 값을 되풀이한다."""

    def __init__(self, *a, alive=(True,), **kw):
        super().__init__(*a, **kw)
        self.alive, self.probes = list(alive), 0

    async def responds(self, timeout_s):
        self.probes += 1
        return self.alive.pop(0) if len(self.alive) > 1 else self.alive[0]


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestStalledServer(unittest.TestCase):
    """멈춘 서버는 짧은 확인으로 가려내 바로 넘기고, 느리지만 살아 있는 서버의 답은 끊지 않는다(2026-12-28)."""

    def go(self, own, ext=None):
        ext = ext or Fake("openai_default", host="openai", data_policy="external")
        r = make_router(own, ext, stall_after_s=0.05)

        async def calls():
            with _llm().llm_request_scope():
                c = await r.generate("answer", MSG)
                h, _ = await _stream_text(r, "answer")
                return c.provider, h.provider
        t = time.monotonic()
        return run(calls()), time.monotonic() - t

    def test_stalled_server_hands_over_fast(self):
        own = Probed("vllm_primary", "hang", alive=(False,))
        got, took = self.go(own)
        self.assertEqual(got, ("openai_default", "openai_default"))
        self.assertLess(took, 2)
        self.assertEqual((own.calls, own.probes), (1, 2))  # 같은 요청에서 멈춘 서버를 다시 부르지 않는다

    def test_stalled_stream_hands_over_fast(self):
        r = make_router(Probed("vllm_primary", "hang", alive=(False,)), Fake("b", host="pod-b"), stall_after_s=0.05)
        t = time.monotonic()
        h, _ = run(_stream_text(r, "answer"))
        self.assertEqual(h.provider, "b")
        self.assertLess(time.monotonic() - t, 2)

    def test_slow_but_alive_server_is_not_cut(self):
        own = Probed("vllm_primary", "slow_ok")
        got, _ = self.go(own)
        self.assertEqual(got[0], "vllm_primary")
        self.assertGreater(own.probes, 1)

    def test_one_failed_check_is_not_enough(self):
        own = Probed("vllm_primary", "slow_ok", alive=(False, True))
        self.assertEqual(self.go(own)[0][0], "vllm_primary")

    def test_own_error_passes_through_and_external_is_not_checked(self):
        ext = Probed("openai_default", "slow_ok", host="openai", data_policy="external", alive=(False,))
        self.assertEqual(self.go(Probed("vllm_primary", "bad_request"), ext)[0][0], "openai_default")
        self.assertEqual(ext.probes, 0)

    def test_setting(self):
        llm = _llm()
        self.assertEqual(llm.load_router(env={}, env_file=None).stall_after_s, 4)
        self.assertEqual(llm.load_router(env={"LLM_STALL_CHECK_S": "0"}, env_file=None).stall_after_s, 0)

    def test_real_provider_check(self):
        """오류 코드라도 돌아오면 살아 있다. 게이트웨이 오류·연결 실패·무응답은 멈춘 것이다."""
        import httpx

        from agent.llm import OpenAICompatProvider

        async def check(status=None, exc=None, wait=0):
            async def handler(request):
                await asyncio.sleep(wait)
                if exc:
                    raise exc
                return httpx.Response(status, json={"object": "list", "data": []})
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            p = OpenAICompatProvider("v", base_url="http://pod-a/v1", model="m", http_client=client)
            return await p.responds(1.5)
        for want, kw in ((True, {"status": 200}), (True, {"status": 401}), (True, {"status": 404}), (False, {"status": 502}),
                         (False, {"exc": httpx.ConnectError("x")}), (False, {"status": 200, "wait": 5})):
            self.assertEqual(run(check(**kw)), want, kw)


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestDataPolicy(unittest.TestCase):
    def test_failover_never_reaches_blocked_external(self):
        """answer를 외부로 막은 구성: 9B가 400·Pod 장애·상한 초과여도 OpenAI를 부르지 않고 템플릿으로 끝난다."""
        for mode in ("bad_request", "host_down", "hang"):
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


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestBudgetCutIsNotServerFailure(unittest.TestCase):
    """요청 상한 때문에 끊은 호출은 provider·호스트 실패로 세지 않는다(검토 결함, 2026-12-22)."""

    # 상한은 BUDGET_MARGIN_S(0.05초)보다 커야 모델을 실제로 부른 뒤 끊는다
    def test_short_budget_requests_do_not_open_healthy_breaker(self):
        a = Fake("vllm_primary", "slow_ok")
        r = make_router(a, budget=0.15, fail_threshold=3)

        async def one():
            with _llm().llm_request_scope():
                return await r.generate("answer", MSG)

        for _ in range(3):
            self.assertEqual(run(one()).provider, "rule_template")
        self.assertEqual(r._breakers["vllm_primary"].failures, 0)
        self.assertEqual(r.status()["vllm_primary"], "closed")
        self.assertEqual(run(r.generate("answer", MSG)).provider, "vllm_primary")  # 범위 밖(상한 없음)은 정상 서버를 그대로 쓴다

    def test_parallel_sentence_checks_cut_by_budget(self):
        a = Fake("vllm_primary", "slow_ok")
        r = make_router(a, budget=0.15, fail_threshold=3)

        async def go():
            with _llm().llm_request_scope():
                return await asyncio.gather(*[r.generate("answer", MSG) for _ in range(4)])

        self.assertEqual({c.provider for c in run(go())}, {"rule_template"})
        self.assertEqual(r._breakers["vllm_primary"].failures, 0)
        self.assertNotIn("pod-a", run(self._down_hosts(r)))

    @staticmethod
    async def _down_hosts(r):
        return {h for h, b in r._host_breakers.items() if b.failures}

    def test_budget_cut_stream_not_counted(self):
        a = Fake("vllm_primary", "hang")
        r = make_router(a, budget=0.15, fail_threshold=1)

        async def go():
            with _llm().llm_request_scope():
                return await r.open_stream("answer", MSG)

        self.assertTrue(run(go()).degraded)
        self.assertEqual(r._breakers["vllm_primary"].failures, 0)

    def test_real_server_timeout_still_counts(self):
        """서버 자체 시간 초과(HostUnavailable)는 상한 안에서 나도 그대로 센다."""
        a = Fake("vllm_primary", "slow_down")
        r = make_router(a, budget=5, fail_threshold=3)

        async def one():
            with _llm().llm_request_scope():
                return await r.generate("answer", MSG)

        run(one())
        self.assertEqual(r._breakers["vllm_primary"].failures, 1)


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestHostProbeIsSingle(unittest.TestCase):
    """호스트 차단기의 쿨다운이 끝나면 같은 호스트의 provider를 통틀어 회복 시도는 한 건이다(검토 결함)."""

    def test_one_probe_across_sibling_models(self):
        now = [0.0]
        prim, notice = Fake("vllm_primary", "host_down"), Fake("vllm_notice", "host_down")
        ext = Fake("openai_default", host="openai", data_policy="external")
        roles = {"route": ["vllm_primary", "openai_default"], "draft": ["vllm_notice", "openai_default"]}
        r = make_router(prim, notice, ext, roles=roles, fail_threshold=3, cooldown_s=30, clock=lambda: now[0])
        for _ in range(3):
            run(r.generate("route", MSG))
        self.assertEqual(r.status()["vllm_notice"], "open")  # 같은 Pod라 함께 막힌다
        now[0] = 31.0
        prim.mode = notice.mode = "slow_ok"
        before = prim.calls + notice.calls

        async def burst():
            return await asyncio.gather(*[r.generate("route" if i % 2 else "draft", MSG) for i in range(20)])

        out = run(burst())
        self.assertEqual(prim.calls + notice.calls - before, 1)
        self.assertEqual(sum(c.provider == "openai_default" for c in out), 19)
        self.assertEqual(r.status()["vllm_notice"], "closed")  # 회복 시도가 성공하면 다시 연다

    def test_failed_probe_reopens(self):
        now = [0.0]
        prim, notice = Fake("vllm_primary", "host_down"), Fake("vllm_notice", "host_down")
        ext = Fake("openai_default", host="openai", data_policy="external")
        roles = {"route": ["vllm_primary", "openai_default"], "draft": ["vllm_notice", "openai_default"]}
        r = make_router(prim, notice, ext, roles=roles, fail_threshold=3, cooldown_s=30, clock=lambda: now[0])
        for _ in range(3):
            run(r.generate("route", MSG))
        now[0] = 31.0
        run(r.generate("draft", MSG))  # 회복 시도(vllm_notice) 실패
        calls = prim.calls + notice.calls
        run(r.generate("route", MSG))
        run(r.generate("draft", MSG))
        self.assertEqual(prim.calls + notice.calls, calls)  # 다시 막혔다

    def test_model_error_on_probe_releases_it(self):
        """회복 시도가 모델 하나만의 오류(404)로 끝나면 시도 표식을 풀어 다음 요청이 다시 시도할 수 있다."""
        now = [0.0]
        prim, notice = Fake("vllm_primary", "host_down"), Fake("vllm_notice", "host_down")
        ext = Fake("openai_default", host="openai", data_policy="external")
        roles = {"route": ["vllm_primary", "openai_default"], "draft": ["vllm_notice", "openai_default"]}
        r = make_router(prim, notice, ext, roles=roles, fail_threshold=3, cooldown_s=30, clock=lambda: now[0])
        for _ in range(3):
            run(r.generate("route", MSG))
        now[0] = 31.0
        notice.mode, prim.mode = "not_found", "ok"
        run(r.generate("draft", MSG))
        self.assertEqual(run(r.generate("route", MSG)).provider, "vllm_primary")


@unittest.skipUnless(HAS_DEPS, SKIP)
class TestBadLockWithBudget(unittest.TestCase):
    """main의 요청 단위 형식 오류 한도(_bad_lock)와 요청 상한·취소가 만나도 잠금이 남지 않는다."""

    def setUp(self):
        from pydantic import BaseModel

        class Out(BaseModel):
            ok: bool = True

        self.Out = Out

    def _router(self):
        self.a = Fake("vllm_primary", "output")
        self.b = Fake("vllm_alt", "hang", host="pod-b")
        return make_router(self.a, self.b, roles={"route": ["vllm_primary", "vllm_alt"]}, budget=0.2)

    def test_budget_cut_releases_lock(self):
        llm = _llm()
        r = self._router()

        async def go():
            with llm.llm_request_scope(), llm.router.capture_llm_metrics() as m:
                with self.assertRaises(llm.LLMError):
                    await r.generate("route", MSG, schema=self.Out)  # 형식 오류 1회: 이 요청에서 잠금 모드가 켜진다
                self.a.mode = "hang"
                started = time.monotonic()
                out = await asyncio.gather(*[r.generate("route", MSG, schema=self.Out) for _ in range(4)],
                                           return_exceptions=True)
                return m, out, time.monotonic() - started

        m, out, took = run(go())
        self.assertTrue(all(isinstance(x, llm.LLMError) for x in out), out)
        self.assertFalse(m["_bad_lock"].locked())
        self.assertLess(took, 2.0)

    def test_cancel_releases_lock(self):
        llm = _llm()
        r = self._router()

        async def go():
            with llm.router.capture_llm_metrics() as m:  # 상한 없이 취소만
                with self.assertRaises(llm.LLMError):
                    await r.generate("route", MSG, schema=self.Out)
                self.a.mode = "hang"
                tasks = [asyncio.create_task(r.generate("route", MSG, schema=self.Out)) for _ in range(4)]
                await asyncio.sleep(0.05)
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                return m

        self.assertFalse(run(go())["_bad_lock"].locked())
