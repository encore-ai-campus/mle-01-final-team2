"""API → Supabase 지연 측정 도구(tools/measure_supabase_latency.py) 시험. 네트워크 없이 가짜 클라이언트만 쓴다.

실행: python -m unittest tools.test_measure_supabase_latency -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import measure_supabase_latency as m  # noqa: E402


class Resp:
    def __init__(self, code):
        self.status_code = code


class FakeClient:
    opened = 0
    seen = []

    def __init__(self, codes):
        self.codes = codes
        FakeClient.opened += 1

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, headers=None, params=None):
        FakeClient.seen.append((url, dict(headers or {})))
        for suffix, code in self.codes.items():
            if url.endswith(suffix):
                if isinstance(code, Exception):
                    raise code
                return Resp(code)
        return Resp(404)


class MeasureTests(unittest.TestCase):
    def setUp(self):
        FakeClient.opened, FakeClient.seen = 0, []

    def run_fake(self, codes, publishable="pub", secret="sec"):
        return m.measure("https://proj.example.invalid/", publishable, secret, n=4, warmup=1,
                         client_factory=lambda: FakeClient(codes))

    def test_all_targets_and_cold_opens_new_connection(self):
        out = self.run_fake({"jwks.json": 200, "/settings": 200, "/ingest_runs": 200})
        for k in ("jwks_cold", "jwks_warm", "settings_cold", "rest_warm"):
            self.assertEqual(out[k]["status"], [200])
            self.assertEqual(out[k]["latency"]["n"], 4)
        self.assertEqual(FakeClient.opened, 5 + 1 + 5)  # cold: 매번 새 연결(워밍업 포함), warm: 1개
        self.assertFalse(any("//auth" in u for u, _ in FakeClient.seen))  # 끝 / 정리

    def test_missing_table_and_errors_are_recorded_not_timed(self):
        out = self.run_fake({"jwks.json": ConnectionError(), "/settings": 200, "/ingest_runs": 404})
        self.assertEqual(out["jwks_cold"]["status"], [0])
        self.assertIsNone(out["jwks_cold"]["latency"])
        self.assertEqual(out["rest_warm"]["status"], [404])
        self.assertIsNone(out["rest_warm"]["latency"])

    def test_skips_without_keys(self):
        out = self.run_fake({"jwks.json": 200}, publishable=None, secret=None)
        self.assertTrue(out["settings_cold"]["status"][0].startswith("SKIPPED"))
        self.assertTrue(out["rest_warm"]["status"][0].startswith("SKIPPED"))
        self.assertEqual([h for _, h in FakeClient.seen][0], {})  # 키가 없으면 apikey 머리도 없다

    def test_secret_only_used_for_rest_and_as_jwks_fallback(self):
        self.run_fake({"jwks.json": 200, "/ingest_runs": 200}, publishable=None)
        rest = [h for u, h in FakeClient.seen if u.endswith("/ingest_runs")]
        self.assertEqual(rest[0]["Authorization"], "Bearer sec")

    def test_verify_local(self):
        r = m.verify_local_ms(20)
        self.assertEqual(r["n"], 20)
        self.assertLess(r["p50_ms"], 50)


if __name__ == "__main__":
    unittest.main()
