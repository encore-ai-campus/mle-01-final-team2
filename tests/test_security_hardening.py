"""보안 점검(2026-12-02, docs/reviews/SECURITY_점검보고서_v0.1.md)에서 고친 것의 시험. 네트워크·로컬 데이터 없이 돈다.

실행: python -m unittest tests.test_security_hardening -v
"""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from api.core import ratelimit  # noqa: E402
from api.core.config import Settings, get_settings  # noqa: E402
from api.core.deploy_check import problems  # noqa: E402
from api.core.security import BodyLimitMiddleware  # noqa: E402


def app_with(**env):
    """설정을 바꿔 앱을 만든다(create_app이 만들 때 읽는 설정과 의존성 설정을 모두 바꾼다)."""
    from api import main

    s = Settings(_env_file=None, **env)
    with mock.patch.object(main, "get_settings", return_value=s):
        app = main.create_app()
    app.dependency_overrides[get_settings] = lambda: s
    return app


class Body(BaseModel):
    text: str


def small_app(limit: int) -> FastAPI:
    app = FastAPI()

    @app.post("/echo")
    def echo(b: Body) -> dict:
        return {"n": len(b.text)}

    app.add_middleware(BodyLimitMiddleware, max_bytes=limit)
    return app


class BodyLimitTest(unittest.TestCase):
    def test_content_length_over_limit_is_413(self):
        c = TestClient(small_app(100))
        self.assertEqual(c.post("/echo", json={"text": "x" * 10}).json(), {"n": 10})
        r = c.post("/echo", json={"text": "x" * 500})
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.json()["detail"]["error"]["code"], "TOO_LARGE")

    def test_streamed_body_without_length_is_413(self):
        """길이를 알리지 않는 본문(chunked)도 읽으면서 세다가 끊는다."""
        app = small_app(100)
        sent: list[dict] = []
        chunks = [b'{"text": "' + b"x" * 80, b"x" * 80 + b'"}']

        async def receive():
            body = chunks.pop(0) if chunks else b""
            return {"type": "http.request", "body": body, "more_body": bool(chunks)}

        async def send(msg):
            sent.append(msg)

        scope = {"type": "http", "method": "POST", "path": "/echo", "raw_path": b"/echo", "query_string": b"", "root_path": "",
                 "headers": [(b"content-type", b"application/json")], "scheme": "http", "server": ("t", 80), "client": ("c", 1),
                 "http_version": "1.1", "asgi": {"version": "3.0"}}
        asyncio.run(app(scope, receive, send))
        self.assertEqual(sent[0]["status"], 413)

    def test_bad_content_length_is_rejected(self):
        sent: list[dict] = []

        async def inner(scope, receive, send):  # 닿으면 안 된다
            raise AssertionError("inner app called")

        async def send(msg):
            sent.append(msg)

        mw = BodyLimitMiddleware(inner, 100)
        asyncio.run(mw({"type": "http", "headers": [(b"content-length", b"abc")]}, None, send))
        self.assertEqual(sent[0]["status"], 413)

    def test_api_app_has_body_limit(self):
        c = TestClient(app_with(APP_MAX_BODY_BYTES=200))
        r = c.post("/api/eligibility", content=b"{" + b" " * 1000 + b"}", headers={"content-type": "application/json"})
        self.assertEqual(r.status_code, 413)  # 로그인 확인보다 먼저 막는다


class DocsTest(unittest.TestCase):
    def test_docs_only_in_local(self):
        local = TestClient(app_with(APP_ENV="local"))
        self.assertEqual(local.get("/openapi.json").status_code, 200)
        prod = TestClient(app_with(APP_ENV="prod", SUPABASE_URL="https://example.supabase.co"))
        for path in ("/docs", "/redoc", "/openapi.json"):
            with self.subTest(path):
                self.assertEqual(prod.get(path).status_code, 404)


class ChatLimiterTest(unittest.TestCase):
    def test_per_minute_and_per_day(self):
        t = [0.0]
        lim = ratelimit.RequestLimiter(per_min=2, per_day=3, now=lambda: t[0])
        lim.hit("u")
        lim.hit("u")
        with self.assertRaises(Exception) as e:
            lim.hit("u")
        self.assertEqual(e.exception.status_code, 429)
        lim.hit("other")  # 사용자마다 따로 센다
        t[0] = 61
        lim.hit("u")  # 1분이 지나면 다시
        with self.assertRaises(Exception) as e:
            lim.hit("u")  # 하루 3번
        self.assertEqual(e.exception.detail["error"]["retry_after_min"], 24 * 60)
        t[0] = 86400 + 62
        lim.hit("u")  # 하루가 지나면 다시

    def test_zero_disables(self):
        lim = ratelimit.RequestLimiter(per_min=0, per_day=0)
        for _ in range(100):
            lim.hit("u")

    def test_chat_endpoint_returns_429(self):
        from api.dependencies import get_orchestrator

        app = app_with(APP_ENV="local", APP_DEV_AUTH="1")
        app.dependency_overrides[get_orchestrator] = lambda: object()
        lim = ratelimit.RequestLimiter(per_min=1, per_day=0)
        lim.hit("local-dev")
        with mock.patch.object(ratelimit, "_chat_limiter", lim):
            r = TestClient(app).post("/api/chat", json={"question": "청년 창업 지원 공고 알려줘"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["detail"]["error"]["code"], "RATE_LIMITED")


class HealthLlmCacheTest(unittest.TestCase):
    def test_provider_health_is_cached(self):
        from api.dependencies import get_llm_router
        from api.routers import health

        class FakeRouter:
            roles = {"answer": ["openai"]}
            calls = 0

            async def health(self):
                FakeRouter.calls += 1
                return {"openai": True}

            def status(self):
                return {"openai": "closed"}

        fake = FakeRouter()
        app = app_with(APP_ENV="local")
        app.dependency_overrides[get_llm_router] = lambda: fake
        c = TestClient(app)
        with mock.patch.dict(health._llm_health, {"at": 0.0, "router": None, "providers": None}):
            for _ in range(5):
                self.assertEqual(c.get("/health/llm").json()["providers"], {"openai": True})
            self.assertEqual(FakeRouter.calls, 1)  # 30초 안에는 모델 서버를 다시 부르지 않는다


class DeployCheckTest(unittest.TestCase):
    def test_langfuse_content_capture_is_error_in_prod(self):
        s = Settings(_env_file=None, SUPABASE_URL="https://x.supabase.co")
        msgs = [m for lv, m in problems(s, "prod", {"LANGFUSE_CAPTURE_CONTENT": "1"}) if lv == "ERROR"]
        self.assertTrue(any("LANGFUSE_CAPTURE_CONTENT" in m for m in msgs))
        self.assertFalse(any("LANGFUSE_CAPTURE_CONTENT" in m for _, m in problems(s, "local", {"LANGFUSE_CAPTURE_CONTENT": "1"})))


class ReviewQueryLengthTest(unittest.TestCase):
    def test_long_query_rejected(self):
        app = app_with(APP_ENV="local", APP_DEV_AUTH="1")
        r = TestClient(app).get("/api/admin/reviews", params={"q": "가" * 101}, headers={"X-Dev-Role": "admin"})
        self.assertEqual(r.status_code, 422)


class WebProxyIdTest(unittest.TestCase):
    """web/lib/upstream.ts pathId와 같은 규칙(공고 ID 모양)을 파이썬 쪽 검사(alerts.NOTICE_ID)와 맞춘다."""

    def test_same_pattern_as_api(self):
        from api.routers.alerts import NOTICE_ID

        ts = (ROOT / "web" / "lib" / "upstream.ts").read_text(encoding="utf-8")
        self.assertIn(f"/{NOTICE_ID.pattern}/", ts)
        for bad in (".", "..", "../admin", "a/b", ""):
            self.assertIsNone(NOTICE_ID.match(bad), bad)
        self.assertIsNotNone(NOTICE_ID.match("BIZINFO:PBLN_000000000123456"))


if __name__ == "__main__":
    unittest.main()
