import unittest
from unittest import mock

from api.core import memory


class MemoryTrimTest(unittest.TestCase):
    def test_interval(self):
        fake = mock.Mock()
        fake.malloc_trim.return_value = 1
        with mock.patch.object(memory, "_libc", fake), mock.patch.object(memory, "_last", 0.0), \
                mock.patch.object(memory.threading, "Thread") as th:
            self.assertTrue(memory.maybe_trim(60, now=100.0))
            self.assertFalse(memory.maybe_trim(60, now=130.0))  # 1분이 안 지났다
            self.assertTrue(memory.maybe_trim(60, now=161.0))
            self.assertEqual(th.call_count, 2)
            self.assertTrue(memory.trim())

    def test_no_libc_is_noop(self):
        with mock.patch.object(memory, "_libc", None):
            self.assertFalse(memory.maybe_trim(0, now=1e9))
            self.assertFalse(memory.trim())

    def test_app_still_serves(self):
        from fastapi.testclient import TestClient

        from api.main import create_app

        r = TestClient(create_app()).get("/health")
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
