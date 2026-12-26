"""서버 시작 때 무거운 의존성을 미리 만든다(api/main.warm_up)."""
import asyncio
import os
import threading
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

    def ask(self, run, env="", build=lambda *a: "app"):
        """서버 루프를 흉내 낸 루프 하나를 돌려 두고, 다른 스레드(여기)에서 연습 질문을 던진다."""
        from api import dependencies as d

        loop = asyncio.new_event_loop()
        t = threading.Thread(target=loop.run_forever)
        t.start()
        try:
            with mock.patch.multiple(d, get_eligibility_service=lambda: 1, get_llm_router=lambda: 2, get_graph_repo=lambda: 3,
                                     get_agent_graph=lambda *a: 4, get_orchestrator=build), \
                    mock.patch("agent.orchestrator.run_orchestrated", run), mock.patch.dict(os.environ, {"APP_WARMUP_QUESTIONS": env}):
                main.warm_questions(loop)
        finally:
            loop.call_soon_threadsafe(loop.stop)
            t.join()
            loop.close()
        return loop

    def test_questions_run_on_the_server_loop(self):
        seen = []

        async def run(graph, body):
            seen.append((graph, body["question"], asyncio.get_running_loop()))
            yield {"type": "done", "outcome": "answered"}

        loop = self.ask(run)
        self.assertEqual([(g, q) for g, q, _ in seen], [("app", w["question"]) for w in main.WARM_QUESTIONS])
        self.assertTrue(all(used is loop for *_, used in seen))  # 다른 루프에서 돌리면 모델 연결을 다시 쓰지 못한다
        seen.clear()
        self.ask(run, env="1")
        self.assertEqual(len(seen), 1)
        seen.clear()
        self.ask(run, env="0")
        self.assertEqual(seen, [])

    def test_question_failure_stops_quietly(self):
        calls = []

        async def broken(graph, body):
            calls.append(body)
            raise RuntimeError("model down")
            yield

        self.ask(broken)
        self.assertEqual(len(calls), 1)

        async def slow(graph, body):
            calls.append(body)
            await asyncio.sleep(30)
            yield

        with mock.patch.object(main, "WARM_QUESTION_WAIT_S", 0.05):
            self.ask(slow)
        self.assertEqual(len(calls), 2)

        def no_build(*a):
            raise RuntimeError("no data")

        self.ask(broken, build=no_build)
        self.assertEqual(len(calls), 2)

    def test_questions_are_valid_requests(self):
        from api.schemas.chat import ChatRequest

        for body in main.WARM_QUESTIONS:
            ChatRequest(**body)


if __name__ == "__main__":
    unittest.main()
