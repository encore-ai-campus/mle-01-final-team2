"""서버 시작 때 무거운 의존성을 미리 만든다(api/main.warm_up)."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from api import main


class WarmUpTest(unittest.TestCase):
    def test_only_outside_local_by_default(self):
        with mock.patch.dict(os.environ, {"APP_WARMUP": ""}):
            self.assertFalse(main._should_warm_up(SimpleNamespace(environment="local")))
            self.assertTrue(main._should_warm_up(SimpleNamespace(environment="prod")))

    def test_flag_overrides(self):
        with mock.patch.dict(os.environ, {"APP_WARMUP": "0"}):
            self.assertFalse(main._should_warm_up(SimpleNamespace(environment="prod")))
        with mock.patch.dict(os.environ, {"APP_WARMUP": "1"}):
            self.assertTrue(main._should_warm_up(SimpleNamespace(environment="local")))

    def test_builds_each_dependency_and_survives_failures(self):
        from api import dependencies as d

        called = []

        def ok(name):
            return lambda: called.append(name)

        def boom():
            called.append("get_retriever")
            raise RuntimeError("no data")

        store = SimpleNamespace(available=lambda: called.append("review_store.available"))
        names = ("get_eligibility_service", "get_notice_service", "cleaned_raw", "data_snapshot")
        with mock.patch.multiple(d, get_retriever=boom, get_review_store=lambda: store, **{n: ok(n) for n in names}):
            main.warm_up()
        self.assertEqual(called, ["get_eligibility_service", "get_retriever", "get_notice_service", "cleaned_raw", "data_snapshot",
                                  "review_store.available"])


if __name__ == "__main__":
    unittest.main()
