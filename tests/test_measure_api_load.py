"""tools/measure_api_load.py: 요약·지어낸 출처 찾기·중계기의 네 상태."""
import http.client
import threading
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, HTTPServer

from tools import measure_api_load as m


def row(ok=True, s=1.0, provider="vllm_primary", error=None):
    return {"ok": ok, "total_s": s, "first_s": s / 2, "provider": provider, "outcome": "answered", "error": error}


class TestSummary(unittest.TestCase):
    def test_failures_are_counted_apart_from_times(self):
        s = m.summarize([row(s=1), row(s=3), row(ok=False, s=99, error="TimeoutError")])
        self.assertEqual((s["n"], s["failed"], s["max_s"], s["errors"]), (3, 1, 3, {"TimeoutError": 1}))
        self.assertIsNone(m.summarize([row(ok=False)])["p95_s"])

    def test_unknown_citation(self):
        text = "지원합니다 [KSTARTUP:1#support:0]. 받습니다 [KSTARTUP:1#none:9]."
        self.assertEqual(m.unknown_citations(text, {"KSTARTUP:1#support:0"}), ["KSTARTUP:1#none:9"])
        self.assertEqual(len(m.unknown_citations(text, {"KSTARTUP:1#support:0", "KSTARTUP:1#none:9"}, "KSTARTUP:2")), 2)

    def test_gap(self):
        def g(text, reason="OUTPUT_BLOCKED"):
            return m.gap({"text": text, "reason": reason})
        self.assertEqual(g("지원합니다 [A:1#x:0].", None), "none")
        self.assertEqual(g("지원합니다 [A:1#x:0]."), "lost")
        self.assertEqual(g("· 지원 내용 원문: 최대 3회 [A:1#x:0]"), "filled")
        self.assertEqual(g(f"자세한 내용은 {m.SAFE_TEXT} 주세요."), "replaced")

    def test_refuses_outside_separate_container(self):
        with unittest.mock.patch.dict("os.environ", {"APP_ENV": "prod"}), self.assertRaises(SystemExit), m.api():
            pass


class TestRelay(unittest.TestCase):
    def test_modes(self):
        class Up(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(self.path.encode())

        up = HTTPServer(("127.0.0.1", 0), Up)
        threading.Thread(target=up.serve_forever, daemon=True).start()
        with HTTPServer(("127.0.0.1", 0), Up) as spare:
            port = spare.server_port
        relay = m.Relay(f"http://127.0.0.1:{up.server_port}/v1", port)

        def get(timeout=5):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
            c.request("GET", "/v1/models")
            r = c.getresponse()
            return r.status, r.read()

        self.assertEqual(get(), (200, b"/v1/models"))
        relay.set("http502")
        self.assertEqual(get()[0], 502)
        relay.set("hang")
        with self.assertRaises(TimeoutError):
            get(.5)
        relay.set("refused")
        with self.assertRaises(OSError):
            get(3)
        relay.set("ok")
        self.assertEqual(get()[0], 200)
        relay.set("refused")
        up.shutdown()
        up.server_close()


if __name__ == "__main__":
    unittest.main()
