"""Prometheus 지표(`GET /metrics`, api/core/metrics.py) 시험. 엔진·DB 없이 가짜 엔진만 쓴다.

실행: python -m unittest tests.test_metrics -v
"""
import importlib.util
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings", "prometheus_client"))
KST = timezone(timedelta(hours=9))


class FakeEngine:
    notices = [{"id": 1, "open": True}, {"id": 2, "open": False}, {"id": 3, "open": True}]

    def is_open(self, n):
        return n["open"]


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings·prometheus-client가 설치되지 않았다(uv sync)")
class CollectorTest(unittest.TestCase):
    def test_data_gauges_and_no_engine(self):
        from api.core.metrics import DataCollector, Metrics

        now = datetime(2026, 11, 29, 12, 0, tzinfo=KST)
        m = Metrics(DataCollector(lambda: FakeEngine(), lambda: "20261129",
                                  lambda notices: {"BIZINFO": "2026-11-29T00:00:00+09:00"}, now=lambda: now))
        text = m.render().decode()
        self.assertIn('jiwongak_notices{state="all"} 3.0', text)
        self.assertIn('jiwongak_notices{state="open"} 2.0', text)
        self.assertIn('jiwongak_data_age_hours{source="BIZINFO"} 12.0', text)
        self.assertIn("jiwongak_data_snapshot_date 2.0261129e+07", text)
        empty = Metrics(DataCollector(lambda: None, lambda: None, lambda n: {})).render().decode()
        self.assertNotIn("jiwongak_notices{", empty)


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings·prometheus-client가 설치되지 않았다(uv sync)")
class EndpointTest(unittest.TestCase):
    def make(self, **env):
        from fastapi import APIRouter, FastAPI
        from fastapi.testclient import TestClient

        from api.core.metrics import Metrics, install

        app = FastAPI()
        m = Metrics()
        install(app, m, env.get("token"), env.get("environment", "local"))
        r = APIRouter()

        @r.get("/api/notices/{notice_id}")
        def _n(notice_id: str):
            return {"id": notice_id}

        app.include_router(r)
        return TestClient(app), m

    def test_local_open_route_template_label(self):
        c, m = self.make()
        c.get("/api/notices/BIZINFO:SECRET-ID-123")
        c.get("/nope")
        body = c.get("/metrics").text
        self.assertIn('route="/api/notices/{notice_id}"', body)
        self.assertIn('route="unmatched"', body)
        self.assertNotIn("SECRET-ID-123", body)  # 실제 ID는 라벨에 넣지 않는다
        self.assertNotIn('route="/metrics"', body)

    def test_prod_without_token_is_closed_and_token_is_required(self):
        c, _ = self.make(environment="prod")
        self.assertEqual(c.get("/metrics").status_code, 404)
        c, _ = self.make(environment="prod", token="t0k")
        self.assertEqual(c.get("/metrics").status_code, 401)
        self.assertEqual(c.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code, 401)
        r = c.get("/metrics", headers={"Authorization": "Bearer t0k"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("jiwongak_http_requests_total", r.text)

    def test_verdict_counter(self):
        from api.core.metrics import Metrics

        m = Metrics()
        m.count_verdicts(["NEEDS_CHECK", "NEEDS_CHECK", "NOT_ELIGIBLE"])
        text = m.render().decode()
        self.assertIn('jiwongak_verdicts_total{verdict="NEEDS_CHECK"} 2.0', text)
        self.assertIn('jiwongak_verdicts_total{verdict="NOT_ELIGIBLE"} 1.0', text)

    def test_list_counts_the_four_verdicts_shown_on_screen(self):
        """관리자 화면은 확인 필요 97.7%, 사용자 화면은 기본 조건 충족 207건으로 서로 달랐다(2026-12-28)."""
        from types import SimpleNamespace as N
        from unittest.mock import MagicMock

        from api.core.metrics import Metrics
        from api.routers import eligibility as E

        m = Metrics()
        res = MagicMock(results=[N(verdict=v, basic_met=b) for v, b in (("ELIGIBLE", False), ("NEEDS_CHECK", True), ("NEEDS_CHECK", False), ("NOT_ELIGIBLE", False))])
        req = MagicMock(question=None)
        req.profile.model_dump.return_value = {}
        E.eligibility(req, N(app=N(state=N(metrics=m))), MagicMock(judge=lambda _: res), N(user_id="u"), MagicMock())
        text = m.render().decode()
        for v in ("ELIGIBLE", "BASIC_MET", "NEEDS_CHECK", "NOT_ELIGIBLE"):
            self.assertIn(f'jiwongak_verdicts_total{{verdict="{v}"}} 1.0', text)

    def test_chat_outcome_counter_and_summary(self):
        from api.core.metrics import Metrics
        from api.services.monitoring import summarize

        m = Metrics()
        m.count_chat({"agents": ["notice_qa"], "outcome": "answered", "reason_code": None})
        m.count_chat({"agents": ["notice_qa"], "outcome": "held", "reason_code": "NO_EVIDENCE"})
        m.count_chat({"agents": ["eligibility", "notice_qa"], "outcome": "held", "reason_code": "NO_EVIDENCE"})
        m.count_chat({"agents": [], "outcome": "refused", "reason_code": "INJECTION_BLOCKED"})
        text = m.render().decode()
        self.assertIn('jiwongak_chat_outcomes_total{agent="notice_qa",outcome="held",reason="NO_EVIDENCE"} 2.0', text)
        self.assertIn('agent="none",outcome="refused",reason="INJECTION_BLOCKED"', text)
        chat = summarize(m.registry, grafana={})["chat"]
        self.assertEqual(chat["total"], 4)
        self.assertEqual(chat["notice_qa"], {"total": 3, "no_evidence": 2, "no_evidence_rate": 0.6667})
        self.assertEqual(chat["by_outcome"], {"answered": 1, "held": 2, "refused": 1})

    def test_real_app_exposes_metrics_locally(self):
        from fastapi.testclient import TestClient

        from api.core.config import get_settings
        from api.main import create_app

        get_settings.cache_clear()
        c = TestClient(create_app())
        self.assertEqual(c.get("/health").status_code, 200)
        self.assertIn('route="/health"', c.get("/metrics").text)


if __name__ == "__main__":
    unittest.main()
