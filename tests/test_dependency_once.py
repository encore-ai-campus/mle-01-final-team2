"""의존성 싱글턴은 첫 요청이 겹쳐도 한 번만 만든다(api/dependencies._once)."""
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from api.dependencies import _once


class OnceTest(unittest.TestCase):
    def test_concurrent_first_calls_build_once(self):
        built = []
        start = threading.Barrier(8)

        @_once
        def heavy():
            built.append(1)
            time.sleep(0.2)  # 엔진 로딩처럼 오래 걸리는 동안 다른 요청이 들어온다
            return object()

        def call(_):
            start.wait()
            return heavy()

        with ThreadPoolExecutor(8) as ex:
            got = list(ex.map(call, range(8)))
        self.assertEqual(len(built), 1)
        self.assertTrue(all(g is got[0] for g in got))
        self.assertEqual(heavy.cache_info().currsize, 1)

    def test_cache_clear_rebuilds(self):
        built = []

        @_once
        def f():
            built.append(1)
            return len(built)

        self.assertEqual(f(), 1)
        self.assertEqual(f(), 1)
        f.cache_clear()
        self.assertEqual(f(), 2)

    def test_failure_is_not_cached(self):
        calls = []

        @_once
        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("first fails")
            return "ok"

        with self.assertRaises(RuntimeError):
            flaky()
        self.assertEqual(flaky(), "ok")


if __name__ == "__main__":
    unittest.main()
