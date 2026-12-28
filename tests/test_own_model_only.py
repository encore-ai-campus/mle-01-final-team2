"""'우리 모델만 쓰기'(2026-12-28): 켠 요청에서는 우리 모델이 모두 실패해도 외부 모델을 한 번도 부르지 않는다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_own_model_only -v
"""
import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml
from fastapi.testclient import TestClient

from agent.llm import (AllProvidersFailed, Completion, HostUnavailable, LLMOutputError, LLMRouter, TemplateProvider,
                       llm_request_scope, load_router, own_models_only)
from agent.orchestrator import build_orchestrator, run_orchestrated
from api.dependencies import get_form_store, get_llm_router
from api.dependencies.auth import CurrentUser, get_current_user
from api.main import create_app
from api.routers import applications
from api.services import application_draft as ad
from tests.test_application_draft import NID, ROWS

CFG = yaml.safe_load((Path(__file__).parents[1] / "config" / "models.yaml").read_text(encoding="utf-8"))
MSG = [{"role": "user", "content": "질문"}]
USER_ROLES = [r for r in CFG["roles"] if r != "form_fields"]  # 양식 칸 정리는 공개 첨부만 쓰는 묶음 작업이다


class Fake:
    kind = "openai_compat"

    def __init__(self, name, policy, down):
        self.name, self.data_policy, self.down, self.calls = name, policy, down, 0
        self.host = policy

    def _hit(self):
        self.calls += 1
        if self.down:
            raise HostUnavailable(f"{self.name} down")

    async def generate(self, messages, schema=None):
        await asyncio.sleep(0)
        self._hit()
        parsed = None
        if schema is ad.ExampleOut:
            parsed = ad.ExampleOut.model_validate({"items": [{"field_id": "p1-f07", "text": "○○ 분야 부품"}]})
        elif schema is ad.PolishOut:
            parsed = ad.PolishOut(text="다듬은 문장입니다.")
        elif schema is ad.ReviewOut:
            parsed = ad.ReviewOut(fixes=[])
        elif schema is not None:
            raise LLMOutputError("이 시험이 모르는 형식")
        return Completion(text="답", provider=self.name, parsed=parsed)

    async def stream(self, messages, usage=None):
        self._hit()
        yield "답변입니다."


def real_router(own_down=True):
    """운영 설정(config/models.yaml)의 역할 순서 그대로. provider만 가짜다."""
    prov = {n: TemplateProvider(n) if p["type"] == "template" else Fake(n, p["data_policy"], own_down and p["data_policy"] != "external")
            for n, p in CFG["providers"].items()}
    roles = {r: [v["primary"], *v.get("fallbacks", [])] for r, v in CFG["roles"].items()}
    return LLMRouter(prov, roles, allow_external_roles={"answer", "answer_notice"})


def external_calls(router):
    return sum(p.calls for p in router.providers.values() if p.data_policy == "external")


class RouterTest(unittest.TestCase):
    def test_no_role_reaches_external(self):
        for role in USER_ROLES:
            for stream in (False, True):
                with self.subTest(role=role, stream=stream):
                    r = real_router()

                    async def go(r=r, role=role, stream=stream):
                        with llm_request_scope(), own_models_only():
                            if stream:
                                h = await r.open_stream(role, MSG)
                                return "".join([t async for t in h.tokens()])
                            return await r.generate(role, MSG)

                    try:
                        asyncio.run(go())
                    except AllProvidersFailed:
                        pass
                    self.assertEqual(external_calls(r), 0)

    def test_off_keeps_fallback(self):
        """끄면 지금처럼 OpenAI가 대신 답한다(위 시험이 헛돌지 않는다는 확인이기도 하다)."""
        for role in USER_ROLES:
            with self.subTest(role=role):
                r = real_router()
                self.assertEqual(asyncio.run(r.generate(role, MSG)).provider, "openai_default")

    def test_example_uses_own_model(self):
        r = real_router(own_down=False)
        self.assertEqual(asyncio.run(r.generate("draft_example", MSG)).provider, "openai_default")
        with own_models_only():
            self.assertEqual(asyncio.run(r.generate("draft_example", MSG)).provider, "vllm_example")

    def test_penalty_only_on_example_provider(self):
        env = {"VLLM_BASE_URL": "http://pod/v1", "VLLM_MODEL": "ft", "OPENAI_API_KEY": "x"}
        r = load_router(env=env, env_file=None)
        self.assertEqual({n: p.frequency_penalty for n, p in r.providers.items() if p.kind != "template"},
                         {"vllm_primary": None, "vllm_notice": None, "vllm_example": 0.4, "openai_default": None})
        self.assertEqual(r.providers["vllm_example"].model, r.providers["vllm_notice"].model)
        sent = []

        async def create(**kw):
            sent.append(kw)
            raise RuntimeError("stop")

        for name in ("vllm_example", "vllm_notice"):
            r.providers[name]._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
            with self.assertRaises(RuntimeError):
                asyncio.run(r.providers[name].generate(MSG))
        self.assertEqual([k.get("frequency_penalty") for k in sent], [0.4, None])

    def test_concurrent_requests_do_not_mix(self):
        r = real_router(own_down=False)

        async def one(on):
            with own_models_only(on):
                out = []
                for _ in range(5):
                    out.append((await r.generate("draft_example", MSG)).provider)
                    await asyncio.sleep(0)
                # 안에서 새로 만든 작업에도 이어진다
                out += [c.provider for c in await asyncio.gather(*[r.generate("draft_example", MSG) for _ in range(3)])]
                return on, set(out)

        async def go():
            return await asyncio.gather(*[one(i % 2 == 0) for i in range(10)])

        for on, got in asyncio.run(go()):
            self.assertEqual(got, {"vllm_example"} if on else {"openai_default"})

    def test_inner_off_does_not_undo(self):
        r = real_router()
        with own_models_only(True), own_models_only(False):
            self.assertTrue(all(p.data_policy != "external" for p in r.chain("route")))
        self.assertTrue(any(p.data_policy == "external" for p in r.chain("route")))


class ChatTest(unittest.TestCase):
    def chat(self, **req):
        """계획·점검은 실제 오케스트레이터가, 답은 하위 에이전트 대역이 같은 라우터로 부른다."""
        router = real_router()

        async def qa(_req):
            for role in ("route", "extract", "answer_notice"):
                try:
                    await router.generate(role, MSG)
                except AllProvidersFailed:
                    pass
            yield {"type": "done", "outcome": "degraded", "reason_code": "SERVICE_DEGRADED", "tools_used": []}

        app = build_orchestrator(dict.fromkeys(("eligibility", "notice_qa", "definition", "graph_query"), qa), router=router)

        async def go():
            return [e async for e in run_orchestrated(app, {"question": "요즘 괜찮은 거 뭐 있나요", **req})]

        return asyncio.run(go())[-1], external_calls(router)

    def test_on(self):
        done, ext = self.chat(own_model_only=True)
        self.assertEqual((done["own_model_only"], ext), (True, 0))

    def test_off(self):
        done, ext = self.chat()
        self.assertFalse(done["own_model_only"])
        self.assertGreater(ext, 0)


class DraftApiTest(unittest.TestCase):
    def post(self, path, router, **body):
        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser("u", "user")
        app.dependency_overrides[get_form_store] = lambda: ad.FormStore(ROWS)
        app.dependency_overrides[get_llm_router] = lambda: router
        app.dependency_overrides[applications.get_notice_context] = lambda: lambda _nid: {"title": "t", "organization": None, "text": "본문"}
        r = TestClient(app).post(path, json={"notice_id": NID, **body})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    CASES = [("/api/applications/draft/example", {"form_id": "ATT:abc:p1", "field_id": "p1-f07"}),
             ("/api/applications/draft/polish", {"form_id": "ATT:abc:p2", "field_id": "p2-f01", "current_text": "설치가 쉬운 센서이다."}),
             ("/api/applications/draft", {"form_id": "ATT:abc:p1", "company_facts": {"주요상품": "센서"}})]

    def test_on_never_external(self):
        for path, body in self.CASES:
            with self.subTest(path=path):
                r = real_router()
                self.post(path, r, own_model_only=True, **body)
                self.assertEqual(external_calls(r), 0)
                self.assertGreater(r.providers["vllm_primary"].calls + r.providers["vllm_example"].calls, 0)

    def test_off_falls_back(self):
        for path, body in self.CASES:
            with self.subTest(path=path):
                r = real_router()
                self.post(path, r, **body)
                self.assertGreater(external_calls(r), 0)

    def test_on_own_model_writes_example(self):
        d = self.post(self.CASES[0][0], real_router(own_down=False), own_model_only=True, **self.CASES[0][1])
        self.assertEqual((d["example"], d["text"]), ("OK", "○○ 분야 부품"))

    def test_on_runaway_example_is_cut(self):
        """되풀이에 빠진 첫 시도는 끊고, 두 번째 시도의 답을 쓴다."""
        r = real_router(own_down=False)
        p, normal = r.providers["vllm_example"], r.providers["vllm_example"].generate

        async def generate(messages, schema=None):
            if p.calls == 0:
                p.calls += 1
                await asyncio.sleep(30)
            return await normal(messages, schema)

        p.generate = generate
        with mock.patch.object(applications, "OWN_EXAMPLE_TRY_S", 0.2):
            d = self.post(self.CASES[0][0], r, own_model_only=True, **self.CASES[0][1])
        self.assertEqual((d["example"], p.calls, external_calls(r)), ("OK", 2, 0))


if __name__ == "__main__":
    unittest.main()
