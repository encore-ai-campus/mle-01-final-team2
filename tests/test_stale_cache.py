"""느린 외부 조회 캐시(api/core/stale.py)."""
import unittest

from api.core.stale import StaleCache


class StaleCacheTest(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.calls = 0
        self.value = "v1"
        self.fail = False

        def fetch():
            self.calls += 1
            if self.fail:
                raise RuntimeError("down")
            return self.value

        self.c = StaleCache(fetch, ttl_s=60, clock=lambda: self.now[0])
        self.pending = []
        self.c._spawn = self.pending.append

    def run_pending(self):
        while self.pending:
            self.pending.pop(0)()

    def test_first_call_waits_then_cached(self):
        self.assertEqual(self.c.get(), "v1")
        self.assertEqual(self.c.get(), "v1")
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.pending, [])

    def test_expired_serves_old_and_refreshes_once(self):
        self.c.get()
        self.value, self.now[0] = "v2", 61
        self.assertEqual(self.c.get(), "v1")
        self.assertEqual(self.c.get(), "v1")
        self.assertEqual(len(self.pending), 1)
        self.run_pending()
        self.assertEqual(self.c.get(), "v2")
        self.assertEqual(self.pending, [])

    def test_refresh_failure_keeps_old(self):
        self.c.get()
        self.now[0], self.fail = 61, True
        self.c.get()
        self.run_pending()
        self.assertEqual(self.c.get(), "v1")
        self.assertEqual(len(self.pending), 1)  # 다음 요청 때 다시 시도

    def test_first_failure_not_cached(self):
        self.fail = True
        with self.assertRaises(RuntimeError):
            self.c.get()
        self.fail = False
        self.assertEqual(self.c.get(), "v1")


if __name__ == "__main__":
    unittest.main()
