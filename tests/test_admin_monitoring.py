"""관리자 모니터링 요약(`GET /api/admin/monitoring`, api/services/monitoring.py) 시험. 엔진·DB·LLM 없이 가짜만 쓴다.

실행: python -m unittest tests.test_admin_monitoring -v
"""
import importlib.util
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings", "prometheus_client"))


class FakeEngine:
    notices = [{"id": 1, "open": True}, {"id": 2, "open": False}]

    def is_open(self, n):
        return n["open"]


class FakeRouter:
    providers = {"openai": object(), "rule_template": object()}
    roles = {"explain": ["openai", "rule_template"]}

    def status(self):
        return {"openai": "open", "rule_template": "closed"}


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings·prometheus-client가 설치되지 않았다(uv sync)")
class SummaryTest(unittest.TestCase):
    def test_quantile_interpolates_like_prometheus(self):
        from api.services.monitoring import quantile

        b = [(0.1, 50), (0.5, 100), (math.inf, 100)]
        self.assertAlmostEqual(quantile(0.5, b), 0.1)
        self.assertAlmostEqual(quantile(0.75, b), 0.3)
        self.assertIsNone(quantile(0.5, [(0.1, 0), (math.inf, 0)]))
        self.assertEqual(quantile(0.99, [(0.1, 1), (math.inf, 10)]), 0.1)  # +Inf에 걸리면 마지막 유한 경계

    def test_summary_shape_and_values(self):
        from api.core.metrics import DataCollector, Metrics
        from api.services.monitoring import llm_summary, summarize

        m = Metrics(DataCollector(lambda: FakeEngine(), lambda: "20261201", lambda n: {"BIZINFO": "2026-12-01T00:00:00+09:00",
                                                                                      "KSTARTUP": "2026-11-20T00:00:00+09:00"}))
        for _ in range(8):
            m.observe("GET", "/api/notices", 200, 0.05)
        m.observe("GET", "/api/notices", 404, 0.02)
        m.observe("POST", "/api/eligibility/{notice_id}", 500, 2.0)
        m.count_verdicts(["ELIGIBLE", "NEEDS_CHECK", "NEEDS_CHECK"])
        out = summarize(m.registry, stale_hours=48, llm=llm_summary(FakeRouter()), grafana={"dashboard_url": None, "embed_url": None},
                        now=1000.0, started_at=400.0)
        self.assertEqual(out["process"]["uptime_seconds"], 600.0)
        req = out["requests"]
        self.assertEqual((req["total"], req["errors_5xx"], req["errors_4xx"]), (10, 1, 1))
        self.assertAlmostEqual(req["error_rate"], 0.1)
        first = out["routes"][0]
        self.assertEqual((first["route"], first["requests"], first["errors_4xx"]), ("/api/notices", 9, 1))
        self.assertTrue(25 <= first["p50_ms"] <= 50)
        self.assertEqual(out["routes"][1]["errors_5xx"], 1)
        self.assertEqual(out["verdicts"], {"ELIGIBLE": 1, "NEEDS_CHECK": 2})
        data = out["data"]
        self.assertEqual(data["notices"], {"all": 2, "open": 1})
        self.assertEqual(data["snapshot"], "20261201")
        self.assertTrue(data["stale"])  # KSTARTUP이 48시간보다 오래됨
        self.assertEqual(out["llm"]["open_breakers"], ["openai"])
        self.assertEqual(out["llm"]["providers"], ["openai", "rule_template"])

    def test_empty_registry_and_no_router(self):
        from api.core.metrics import Metrics
        from api.services.monitoring import llm_summary, summarize

        out = summarize(Metrics().registry, grafana={})
        self.assertEqual(out["requests"]["total"], 0)
        self.assertIsNone(out["requests"]["error_rate"])
        self.assertIsNone(out["requests"]["p95_ms"])
        self.assertFalse(out["data"]["loaded"])
        self.assertFalse(llm_summary(None)["loaded"])

    def test_grafana_links_only_http(self):
        from api.services.monitoring import grafana_links

        self.assertEqual(grafana_links({}), {"dashboard_url": None, "embed_url": None})
        g = grafana_links({"GRAFANA_DASHBOARD_URL": " https://x.grafana.net/d/abc ", "GRAFANA_EMBED_URL": "javascript:alert(1)"})
        self.assertEqual(g, {"dashboard_url": "https://x.grafana.net/d/abc", "embed_url": None})


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings·prometheus-client가 설치되지 않았다(uv sync)")
class EndpointTest(unittest.TestCase):
    def test_admin_only_and_shape(self):
        from fastapi.testclient import TestClient

        from api.core.config import Settings, get_settings
        from api.main import create_app
        from api.routers.monitoring import llm_router_or_none

        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_DEV_AUTH=True)
        app.dependency_overrides[llm_router_or_none] = lambda: FakeRouter()
        c = TestClient(app)
        self.assertEqual(c.get("/api/admin/monitoring").status_code, 403)  # 일반 사용자
        c.get("/health")
        r = c.get("/api/admin/monitoring", headers={"X-Dev-Role": "admin"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(set(body), {"generated_at", "process", "requests", "routes", "verdicts", "chat", "data", "llm", "grafana"})
        self.assertGreaterEqual(body["requests"]["total"], 2)
        self.assertIn("/health", {x["route"] for x in body["routes"]})
        self.assertEqual(set(body["grafana"]), {"dashboard_url", "embed_url"})
        self.assertNotIn("base_url", r.text)


if __name__ == "__main__":
    unittest.main()
