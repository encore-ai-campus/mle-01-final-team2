"""keepalive_ping 단위 시험(가짜 접속만 쓴다). 실행: python -m unittest tools.test_keepalive_ping"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from keepalive_ping import ping_neo4j, ping_supabase, run  # noqa: E402


class FakeResponse:
    def __init__(self, code):
        self.code = code

    def raise_for_status(self):
        if self.code >= 400:
            raise RuntimeError(f"HTTP {self.code}")


class FakeDriver:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute_query(self, q, **kw):
        self.calls.append((q, kw))


class KeepaliveTests(unittest.TestCase):
    def test_missing_secrets_are_skipped_not_failed(self):
        res = run({"SUPABASE_URL": "https://x.supabase.co"})
        self.assertEqual([(r["target"], r["status"]) for r in res], [("supabase", "SKIPPED"), ("aura", "SKIPPED")])

    def test_failure_is_reported_by_type_only_and_others_still_run(self):
        def boom(env):
            raise ValueError("secret-host.example")

        ran = []
        res = run({"A": "1", "B": "1"}, {"a": (("A",), boom), "b": (("B",), lambda env: ran.append(1))})
        self.assertEqual(res[0], {"target": "a", "status": "FAILED", "error": "ValueError"})
        self.assertEqual((res[1]["status"], ran), ("OK", [1]))

    def test_supabase_reads_one_row_with_secret_key(self):
        seen = {}

        def get(url, **kw):
            seen.update(url=url, **kw)
            return FakeResponse(200)

        ping_supabase({"SUPABASE_URL": "https://x.supabase.co/", "SUPABASE_SECRET_KEY": "k"}, get=get)
        self.assertEqual(seen["url"], "https://x.supabase.co/rest/v1/ingest_runs")
        self.assertEqual(seen["params"], {"select": "id", "limit": "1"})
        self.assertEqual(seen["headers"]["Authorization"], "Bearer k")
        with self.assertRaises(RuntimeError):
            ping_supabase({"SUPABASE_URL": "u", "SUPABASE_SECRET_KEY": "k"}, get=lambda *a, **k: FakeResponse(401))

    def test_supabase_rest_url_from_dashboard_is_not_doubled(self):
        seen = {}
        for raw in ("https://x.supabase.co/rest/v1/", "https://x.supabase.co/rest/v1", " https://x.supabase.co/auth/v1 "):
            ping_supabase({"SUPABASE_URL": raw, "SUPABASE_SECRET_KEY": "k"}, get=lambda url, **kw: seen.update(url=url) or FakeResponse(200))
            self.assertEqual(seen["url"], "https://x.supabase.co/rest/v1/ingest_runs")

    def test_neo4j_runs_a_read_query(self):
        calls = []
        ping_neo4j({"NEO4J_URI": "neo4j+s://x", "NEO4J_USERNAME": "u", "NEO4J_PASSWORD": "p"},
                   driver_factory=lambda uri, auth: FakeDriver(calls))
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][0].startswith("MATCH"))
        self.assertNotRegex(calls[0][0].upper(), r"\b(CREATE|MERGE|SET|DELETE)\b")


if __name__ == "__main__":
    unittest.main()
