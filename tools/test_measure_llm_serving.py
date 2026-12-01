"""서빙 벤치마크(tools/measure_llm_serving.py) 시험. 지표 계산은 정해 둔 시각으로, 스트리밍 경로는 이 프로세스 안의
가짜 OpenAI 호환 스트리밍 서버(127.0.0.1)로 잰다. GPU·외부 네트워크 없이 돈다.

실행: python -m unittest tools.test_measure_llm_serving -v
"""
import asyncio
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import measure_llm_serving as m  # noqa: E402

HAS_HTTPX = importlib.util.find_spec("httpx") is not None
SLO = {"ttft_ms": 100, "tpot_ms": 20, "e2e_s": None}


def rec(ttft, tpot, n, ok=True):
    """TTFT·TPOT·출력 토큰 수로 만든 요청 기록(조각은 TPOT 간격)."""
    times = [ttft + i * tpot for i in range(n)]
    r = m.request_metrics(0.0, times, times[-1], n)
    return {"ok": ok, "error": None if ok else "X", **r}


class MathTests(unittest.TestCase):
    def test_percentile_linear(self):
        self.assertEqual(m.percentile([], 50), None)
        self.assertEqual(m.percentile([3.0], 95), 3.0)
        self.assertAlmostEqual(m.percentile([1, 2, 3, 4], 50), 2.5)
        self.assertAlmostEqual(m.percentile(list(range(1, 101)), 95), 95.05)

    def test_request_metrics(self):
        r = m.request_metrics(10.0, [10.2, 10.25, 10.3, 10.35], 10.4, usage_tokens=5)
        self.assertAlmostEqual(r["ttft_s"], 0.2)
        self.assertAlmostEqual(r["e2e_s"], 0.4)
        self.assertAlmostEqual(r["tpot_s"], 0.05)  # (0.4 - 0.2) / (5 - 1)
        self.assertEqual([round(x, 3) for x in r["itl_s"]], [0.05, 0.05, 0.05])
        self.assertEqual((r["output_tokens"], r["output_tokens_source"]), (5, "usage"))
        no_usage = m.request_metrics(0.0, [0.1, 0.2], 0.2, None)
        self.assertEqual((no_usage["output_tokens"], no_usage["output_tokens_source"]), (2, "chunks"))
        one = m.request_metrics(0.0, [0.1], 0.1, 1)
        self.assertIsNone(one["tpot_s"])
        empty = m.request_metrics(0.0, [], 0.5, None)
        self.assertIsNone(empty["ttft_s"])

    def test_summarize_goodput_and_cost(self):
        recs = [rec(0.05, 0.01, 11), rec(0.05, 0.01, 11),  # SLO 통과
                rec(0.5, 0.01, 11),                         # TTFT 초과
                rec(0.05, 0.05, 11),                        # TPOT 초과
                {"ok": False, "error": "HTTP 500", "e2e_s": 0.1}]
        sm = m.summarize(recs, wall_s=2.0, slo=SLO, gpu_hourly_usd=0.36)
        self.assertEqual((sm["requests"], sm["ok"], sm["errors"]), (5, 4, 1))
        self.assertEqual(sm["error_kinds"], ["HTTP 500"])
        self.assertEqual(sm["output_tokens"], 44)
        self.assertAlmostEqual(sm["output_tok_per_s"], 22.0)
        self.assertAlmostEqual(sm["request_per_s"], 2.0)
        self.assertAlmostEqual(sm["goodput_req_per_s"], 1.0)  # 2건 ÷ 2초
        self.assertAlmostEqual(sm["goodput_ratio"], 0.4)  # 2건 ÷ 5건(실패 포함)
        self.assertAlmostEqual(sm["ttft_ms"]["p50"], 50.0)
        self.assertAlmostEqual(sm["tpot_ms"]["p95"], 44.0, places=3)  # [10, 10, 10, 50]의 선형 보간 p95
        # 0.36달러/시 ÷ (22 tok/s × 3600) × 1e6 = 4.5455달러
        self.assertAlmostEqual(sm["cost_per_1m_output_tokens_usd"], 4.5455, places=3)
        self.assertIsNone(m.summarize(recs, 2.0, SLO)["cost_per_1m_output_tokens_usd"])
        self.assertAlmostEqual(m.cost_per_million(1.0, 1000 / 3600), 1000.0)
        e2e = m.summarize([rec(0.05, 0.01, 11)], 1.0, {**SLO, "e2e_s": 0.1})
        self.assertEqual(e2e["goodput_ratio"], 0.0)  # e2e 0.15초 > 0.1초

    def test_prefix_cache_metrics_and_compare(self):
        text = ("# HELP x\nvllm:prefix_cache_queries_total{model_name=\"m\"} 100.0\n"
                "vllm:prefix_cache_hits_total{model_name=\"m\"} 40.0\nvllm:other 1\n")
        before = m.parse_prefix_cache(text)
        after = m.parse_prefix_cache(text.replace("100.0", "300.0").replace("40.0", "190.0"))
        self.assertEqual(before, {"hits": 40.0, "queries": 100.0})
        self.assertAlmostEqual(m.hit_rate(before, after), 0.75)
        self.assertEqual(m.parse_prefix_cache("nothing 1"), {})
        self.assertIsNone(m.hit_rate({}, after))
        a = {"label": "off", "levels": [{"concurrency": 1, "summary": m.summarize([rec(0.2, 0.01, 11)], 1.0, SLO)}]}
        b = {"label": "on", "levels": [{"concurrency": 1, "summary": m.summarize([rec(0.1, 0.01, 11)], 1.0, SLO)}]}
        row = m.compare_runs(a, b)[0]
        self.assertAlmostEqual(row["ttft_p50_b_over_a"], 0.5)
        self.assertAlmostEqual(row["output_tok_per_s_b_over_a"], 1.0)

    def test_guard_blocks_paid_endpoints(self):
        self.assertIsNotNone(m.guard("gpt-4o", "http://localhost:8000/v1", False))
        self.assertIsNotNone(m.guard("qwen", "https://api.openai.com/v1", False))
        self.assertIsNone(m.guard("Qwen/Qwen3-4B", "http://localhost:8000/v1", False))
        self.assertIsNone(m.guard("gpt-4o", "https://api.openai.com/v1", True))


# ----------------------------------------------------------------------------- 가짜 스트리밍 서버
FIRST_DELAY, TOKEN_GAP, TOKENS = 0.05, 0.01, 6


class _Handler(BaseHTTPRequestHandler):
    bodies: list = []
    hits = 0.0

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        text = f"vllm:prefix_cache_queries_total 100\nvllm:prefix_cache_hits_total {_Handler.hits}\n".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.bodies.append(body)
        if body["model"] == "broken":
            self.send_error(500)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(obj):
            self.wfile.write(f"data: {json.dumps(obj)}\n\n".encode())
            self.wfile.flush()

        send({"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]})
        time.sleep(FIRST_DELAY)
        for i in range(TOKENS):
            if i:
                time.sleep(TOKEN_GAP)
            send({"choices": [{"index": 0, "delta": {"content": f"t{i}"}}]})
        send({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": TOKENS}})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


@unittest.skipUnless(HAS_HTTPX, "httpx가 필요하다")
class FakeServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_bench_measures_stream(self):
        _Handler.bodies.clear()
        prompts = [[{"role": "user", "content": "업력 7년 이내"}], [{"role": "user", "content": "서울 소재"}]]
        ep = m.Endpoint("fake", self.url, "qwen-fake", api_key="k", max_tokens=32, structured="json_schema")
        out = asyncio.run(m.bench(ep, prompts, levels=[1, 2], requests_per_level=4, warmup=1,
                                  slo={"ttft_ms": 5000, "tpot_ms": 5000, "e2e_s": None}, gpu_hourly_usd=1.0))
        self.assertEqual([lv["concurrency"] for lv in out["levels"]], [1, 2])
        sm = out["levels"][0]["summary"]
        self.assertEqual((sm["ok"], sm["errors"], sm["output_tokens"]), (4, 0, 4 * TOKENS))
        self.assertEqual(sm["output_tokens_source"], ["usage"])
        self.assertGreaterEqual(sm["ttft_ms"]["p50"], FIRST_DELAY * 1000 * 0.9)
        self.assertGreaterEqual(sm["tpot_ms"]["p50"], TOKEN_GAP * 1000 * 0.5)
        self.assertLess(sm["tpot_ms"]["p50"], 1000)
        self.assertEqual(sm["goodput_ratio"], 1.0)
        self.assertIsNotNone(sm["cost_per_1m_output_tokens_usd"])
        self.assertEqual(len(_Handler.bodies), 1 + 4 + 4)  # 데우기 1 + 단계마다 4
        b = _Handler.bodies[-1]
        self.assertTrue(b["stream"])
        self.assertEqual(b["stream_options"], {"include_usage": True})
        self.assertEqual(b["response_format"]["type"], "json_schema")
        self.assertEqual(out["levels"][0]["prefix_cache_hit_rate"], None)  # 카운터가 안 바뀌면(조회 0) 비운다
        self.assertNotIn("127.0.0.1", json.dumps(out))  # 주소를 남기지 않는다

    def test_errors_are_counted(self):
        ep = m.Endpoint("broken", self.url, "broken")
        out = asyncio.run(m.bench(ep, [[{"role": "user", "content": "x"}]], levels=[2], requests_per_level=3, warmup=0,
                                  slo=SLO, gpu_hourly_usd=None))
        sm = out["levels"][0]["summary"]
        self.assertEqual((sm["ok"], sm["errors"], sm["error_kinds"]), (0, 3, ["HTTP 500"]))
        self.assertEqual(sm["goodput_ratio"], 0.0)

    def test_cli_writes_json_and_compares(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "r.json"
            rc = m.main(["--base-url", self.url, "--model", "qwen-fake", "--label", "cache-off",
                         "--compare-base-url", self.url, "--compare-label", "cache-on", "--concurrency", "1,4",
                         "--requests-per-level", "4", "--warmup", "0", "--gpu-hourly-usd", "0.5", "--out", str(out)])
            self.assertEqual(rc, 0)
            r = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual([x["label"] for x in r["runs"]], ["cache-off", "cache-on"])
            self.assertEqual([c["concurrency"] for c in r["comparison"]], [1, 4])
            self.assertEqual(r["prompts"]["split"], "test")
            self.assertGreater(r["prompts"]["unique_prompts"], 0)
            self.assertNotIn("127.0.0.1", out.read_text(encoding="utf-8"))
            self.assertEqual(m.main(["--compare-files", str(out), str(out)]), 0)
        self.assertEqual(m.main(["--base-url", self.url, "--model", "gpt-4o", "--out", str(Path(d) / "x.json")]), 3)


if __name__ == "__main__":
    unittest.main()
