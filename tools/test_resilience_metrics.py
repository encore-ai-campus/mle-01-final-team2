"""예비 전환·저장소 실패·준비 상태·서버 자원 지표 시험(2026-12-22). 네트워크·실제 데이터 없이 가짜만 쓴다.

실행: python -m unittest tools.test_resilience_metrics -v
"""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from api.core import dependency_metrics as dm
from api.core.host_metrics import HostCollector
from api.core.metrics import DataCollector, Metrics, StateCollector
from api.core.readiness import Readiness

ROOT = Path(__file__).resolve().parents[1]


def value(counter, *labels) -> float:
    return counter.labels(*labels)._value.get()


class Delta:
    """전역 카운터라 시험 전후 차이만 본다."""

    def __init__(self, counter, *labels):
        self.args, self.before = (counter, *labels), value(counter, *labels)

    def __call__(self):
        return value(*self.args) - self.before


class LlmTests(unittest.TestCase):
    def router(self, *down):
        from agent.llm.providers import Completion, ProviderUnavailable, TemplateProvider
        from agent.llm.router import LLMRouter

        class P:
            kind = "openai_compat"

            def __init__(self, name, policy):
                self.name, self.data_policy = name, policy

            async def generate(self, messages, schema=None):
                if self.name in down:
                    raise ProviderUnavailable(self.name)
                return Completion(text="답", provider=self.name)

            async def stream(self, messages, usage=None):
                if self.name in down:
                    raise ProviderUnavailable(self.name)
                yield "답"

        ps = {"own": P("own", "self_hosted"), "alt": P("alt", "self_hosted"), "paid": P("paid", "external"),
              "tpl": TemplateProvider("tpl")}
        return dm.watch_router(LLMRouter(ps, {"route": ["own", "alt", "paid"], "answer": ["own", "paid", "tpl"],
                                              "draft_example": ["paid", "own"]}, allow_external_roles={"answer"}))

    def test_generate_and_stream_results(self):
        async def run(*down, role="route", stream=False):
            r = self.router(*down)
            if not stream:
                return await r.generate(role, [{"role": "user", "content": "비밀 질문"}])
            h = await r.open_stream(role, [{"role": "user", "content": "비밀 질문"}])
            return [t async for t in h.tokens()]

        for down, role, stream, provider, result in (
                ((), "route", False, "own", "primary"), (("own",), "route", False, "alt", "fallback"),
                (("own", "alt"), "route", False, "paid", "external_fallback"),
                (("own",), "answer", True, "paid", "external_fallback"), (("own", "paid"), "answer", True, "tpl", "template"),
                ((), "draft_example", False, "paid", "primary")):  # 처음부터 외부가 먼저인 역할은 전환이 아니다
            with self.subTest(role=role, result=result):
                d = Delta(dm.LLM_CALLS, role, provider, result)
                asyncio.run(run(*down, role=role, stream=stream))
                self.assertEqual(d(), 1)

    def test_all_failed_is_counted_and_raised(self):
        from agent.llm import AllProvidersFailed

        d = Delta(dm.LLM_CALLS, "route", "none", "failed")
        with self.assertRaises(AllProvidersFailed):
            asyncio.run(self.router("own", "alt", "paid").generate("route", []))
        self.assertEqual(d(), 1)

    def test_counting_error_does_not_break_answer(self):
        r = self.router()
        with mock.patch.object(dm, "_classify", side_effect=RuntimeError), self.assertLogs("jiwongak.metrics", "WARNING"):
            self.assertEqual(asyncio.run(r.generate("route", [])).text, "답")


class SearchAndStoreTests(unittest.TestCase):
    def test_search_modes(self):
        r = SimpleNamespace(dense_ready=True, last_error=None, search_detailed=lambda q: {"mode": q, "hits": []})
        dm.watch_retriever(r)
        hybrid, err, nr = (Delta(dm.SEARCHES, *x) for x in (("hybrid", "none"), ("bm25", "error"), ("bm25", "not_ready")))
        r.search_detailed("hybrid")
        r.search_detailed("bm25")  # 빈 질의 등. 오류가 없으면 전환으로 세지 않는다
        self.assertEqual((hybrid(), err(), nr()), (1, 0, 0))
        r.last_error = "X"
        r.search_detailed("bm25")
        r.dense_ready = False
        r.search_detailed("bm25")
        self.assertEqual((hybrid(), err(), nr()), (1, 1, 1))

    def test_real_retriever_search_goes_through_counter(self):
        from agent.rag.hybrid import HybridRetriever

        chunk = {"chunk_id": "c", "notice_id": "n", "text": "지원"}
        r = dm.watch_retriever(HybridRetriever([chunk], SimpleNamespace(search=lambda *a, **k: [(1.0, chunk)])))
        d = Delta(dm.SEARCHES, "bm25", "not_ready")
        self.assertEqual(len(r.search("지원")), 1)
        self.assertEqual(d(), 1)

    def test_neo4j_outage_vs_bad_query(self):
        class Repo:
            err = None

            def _read(self, q):
                if self.err:
                    raise RuntimeError("wrapped") from self.err
                return [1]

            read_cypher = _read

        from neo4j.exceptions import AuthError, CypherSyntaxError, ServiceUnavailable

        repo = dm.watch_graph(Repo())
        ok, down, bad = (Delta(dm.DEPENDENCY_CALLS, "neo4j", x) for x in dm.RESULTS)
        self.assertEqual(repo._read("q"), [1])
        for e in (ServiceUnavailable(), AuthError(), ConnectionResetError(), CypherSyntaxError()):
            repo.err = e
            with self.assertRaises(RuntimeError):
                repo.read_cypher("q")
        self.assertEqual((ok(), down(), bad()), (1, 3, 1))
        self.assertIsNone(dm.watch_graph(None))

    def test_supabase_client(self):
        import httpx

        from api.repositories.supabase_rest import SupabaseError, SupabaseRest

        codes = iter([200, 503, 401, 409, None])

        def handler(req):
            code = next(codes)
            if code is None:
                raise httpx.ConnectError("x")
            return httpx.Response(code, json=[])

        db = SupabaseRest("https://x.invalid", "k", client=httpx.Client(transport=httpx.MockTransport(handler)))
        ok, down, bad = (Delta(dm.DEPENDENCY_CALLS, "supabase", x) for x in dm.RESULTS)
        self.assertEqual(db.select("t"), [])
        # 연결 실패를 SupabaseError로 감싸는 버전(PR 470)에서도 세는 결과는 같아야 한다
        for exc in (SupabaseError, SupabaseError, SupabaseError, (SupabaseError, httpx.ConnectError)):
            with self.assertRaises(exc):
                db.select("t")
        self.assertEqual((ok(), down(), bad()), (1, 3, 1))


class SnapshotTests(unittest.TestCase):
    def test_30min_snapshot_name(self):
        engine = SimpleNamespace(notices=[], is_open=lambda n: True)
        for name, want in (("20261216", True), ("20261216_1045", True), ("bad", False), ("20261216_x", False), (None, False)):
            text = Metrics(DataCollector(lambda: engine, lambda name=name: name, lambda n: {})).render().decode()
            self.assertEqual("jiwongak_data_snapshot_date 2.0261216e+07" in text, want, name)


class StateTests(unittest.TestCase):
    def test_state_and_one_broken_part(self):
        def boom():
            raise RuntimeError

        router = SimpleNamespace(status=lambda: {"own": "open", "paid": "closed"})
        with self.assertLogs("jiwongak.metrics", "WARNING"):
            text = Metrics(None, StateCollector(lambda: router, boom, lambda: "NO_NOTICES")).render().decode()
        self.assertIn('jiwongak_llm_breaker_open{provider="own"} 1.0', text)
        self.assertIn('jiwongak_llm_breaker_open{provider="paid"} 0.0', text)
        self.assertIn("jiwongak_ready 0.0", text)
        self.assertNotIn("jiwongak_search_dense_ready 0", text)

    def test_host_and_tasks(self):
        with tempfile.TemporaryDirectory() as t:
            data = Path(t)
            (data / "pipeline/status").mkdir(parents=True)
            (data / "pipeline/status/daily.ok").write_text("1000\n")
            (data / "pipeline/status/daily.last").write_text("2 1500\n")
            (data / "pipeline/status/collect_30min.fails").write_text("3\n")
            (data / "pipeline/status/send_alerts.ok").write_text("깨짐", encoding="utf-8")
            (data / "pipeline/pending_load.json").write_text(json.dumps({"steps": ["aura_sync", "모르는 값"], "blocked": []}), encoding="utf-8")
            (data / "meminfo").write_text("MemTotal: 2000 kB\nMemAvailable: 500 kB\n")
            text = Metrics(None, HostCollector(data, data / "meminfo")).render().decode()
        self.assertIn('jiwongak_task_last_success_timestamp_seconds{task="daily"} 1000.0', text)
        self.assertIn('jiwongak_task_last_exit_code{task="daily"} 2.0', text)
        self.assertIn('jiwongak_task_consecutive_failures{task="collect_30min"} 3.0', text)
        self.assertNotIn('timestamp_seconds{task="send_alerts"}', text)
        self.assertIn('jiwongak_load_pending{step="aura_sync"} 1.0', text)
        self.assertIn('jiwongak_load_pending{step="graph_export"} 0.0', text)
        self.assertNotIn("모르는 값", text)
        self.assertIn("jiwongak_host_memory_available_ratio 0.25", text)
        self.assertIn("jiwongak_host_disk_free_ratio", text)


class ReadinessTests(unittest.TestCase):
    def test_load_failure_is_not_repeated_until_retry(self):
        now, calls = [0.0], []

        def load():
            calls.append(1)
            raise FileNotFoundError

        r = Readiness(load, lambda: False, clock=lambda: now[0])
        self.assertEqual([r.check(), r.check()], ["ENGINE_LOAD_FAILED"] * 2)
        self.assertEqual(len(calls), 1)
        now[0] = 61
        r.check()
        self.assertEqual(len(calls), 2)
        self.assertEqual(r.peek(), "NOT_LOADED")
        self.assertEqual(len(calls), 2)  # 지표는 엔진을 올리지 않는다

    def test_checks_engine_once_and_reports_problem(self):
        eng = SimpleNamespace(notices=[], chunks=[1])
        r = Readiness(lambda: SimpleNamespace(_engine=eng), lambda: True)
        self.assertEqual(r.check(), "NO_NOTICES")
        with mock.patch("api.core.readiness.engine_problem", return_value=None) as p:
            self.assertEqual([r.check(), r.check(), r.peek()], [None] * 3)
        self.assertEqual(p.call_count, 1)

    def test_second_caller_does_not_wait_for_loading(self):
        started, go, out = threading.Event(), threading.Event(), []

        def load():
            started.set()
            go.wait(5)
            raise RuntimeError

        r = Readiness(load, lambda: False)
        t = threading.Thread(target=lambda: out.append(r.check()))
        t.start()
        started.wait(5)
        self.assertEqual(r.check(), "LOADING")
        go.set()
        t.join()
        self.assertEqual(out, ["ENGINE_LOAD_FAILED"])

    def test_real_evaluator(self):
        from api.core.readiness import engine_problem

        eng = SimpleNamespace(notices=[{"notice_id": "x"}], chunks=[1], rg=None, reference_date=None,
                              bm25=SimpleNamespace(search=lambda *a, **k: []))
        with mock.patch("tools.graphrag.evaluator.evaluate_notice", return_value={"verdict": "NEEDS_CHECK"}):
            self.assertIsNone(engine_problem(eng))
        with mock.patch("tools.graphrag.evaluator.evaluate_notice", side_effect=KeyError("x")):
            self.assertEqual(engine_problem(eng), "EVALUATE_FAILED")

    def test_endpoints(self):
        from fastapi.testclient import TestClient

        from api import dependencies
        from api.main import create_app

        c = TestClient(create_app())
        self.assertEqual(c.get("/health/live").json(), {"status": "ok"})
        for problem, code in ((None, 200), ("NO_NOTICES", 503)):
            with mock.patch.object(dependencies, "readiness", SimpleNamespace(check=lambda p=problem: p)):
                r = c.get("/health/ready")
            self.assertEqual((r.status_code, r.json()["reason"]), (code, problem))


class AlertRuleTests(unittest.TestCase):
    def test_rules_use_existing_metrics_and_floors(self):
        rules = json.loads((ROOT / "deploy/aws/grafana/alert-rules.json").read_text(encoding="utf-8"))["rules"]
        src = "".join((ROOT / f"api/core/{f}.py").read_text(encoding="utf-8") for f in ("metrics", "dependency_metrics", "host_metrics"))
        for r in rules:
            expr = r["data"][0]["model"]["expr"]
            for name in re.findall(r"jiwongak_\w+", expr):
                self.assertIn(f'"{name}"', src, r["uid"])
            if "increase(" in expr:  # 비율 알림은 최소 건수가 있어야 한두 건으로 울리지 않는다
                self.assertRegex(expr, r">= \d+\)$", r["uid"])
            else:  # 상태 알림은 API가 멈춰 지표가 끊겨도 "해결됨"으로 바뀌면 안 된다(2026-12-26)
                self.assertIn(r["noDataState"], ("OK",) if r["uid"] == "jiwongak-5xx" else ("KeepLast", "Alerting"), r["uid"])
        self.assertEqual(len({r["uid"] for r in rules}), len(rules))


if __name__ == "__main__":
    unittest.main()
