"""Langfuse 관측 시험: 무료 한도 상한·트레이스 밖 호출 무시·내용 미전송. 네트워크 없이 가짜 클라이언트를 쓴다.

실행: python -m unittest tests.test_observability -v
"""
import asyncio
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import observability as O  # noqa: E402

KEYS = {"LANGFUSE_PUBLIC_KEY": "pk-lf-test", "LANGFUSE_SECRET_KEY": "sk-lf-test", "LANGFUSE_BASE_URL": "https://example.invalid"}


class FakeObs:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def update(self, **kw):
        self.log.append(("update", self.name, kw))

    def end(self, **kw):
        self.log.append(("end", self.name))


class FakeClient:
    def __init__(self):
        self.log = []

    @contextmanager
    def _cm(self, name, kw):
        self.log.append(("start", name, kw))
        yield FakeObs(self.log, name)
        self.log.append(("exit", name))

    def start_as_current_observation(self, *, name, **kw):
        return self._cm(name, kw)

    def start_observation(self, *, name, **kw):
        self.log.append(("start", name, kw))
        return FakeObs(self.log, name)

    def flush(self):
        pass

    def shutdown(self):
        pass


def observer(monthly=100, daily=100, fetch=None, **env):
    c = FakeClient()
    b = O.Budget(monthly, daily, fetch, background=False)
    return O.Observer({**KEYS, **env}, client=c, budget=b), c


class BudgetTests(unittest.TestCase):
    def test_monthly_and_daily_caps_stop_sending(self):
        b = O.Budget(5, 100, None)
        self.assertTrue(b.allow(2))
        self.assertTrue(b.allow(3))
        self.assertFalse(b.allow(1))
        self.assertEqual(b.dropped, 1)
        d = O.Budget(100, 3, None)
        self.assertTrue(d.allow(3))
        self.assertFalse(d.allow(1))

    def test_remote_usage_counts_and_resets_local(self):
        b = O.Budget(10, 10, lambda: (9, 1), background=False)
        self.assertTrue(b.allow(1))   # 처음 읽음: 이번 달 9 → 1 더하면 10
        self.assertFalse(b.allow(1))
        self.assertEqual(b.used(), (10, 2))

    def test_month_change_resets(self):
        t = [1_798_675_200.0]  # 2026-12-31 UTC 무렵
        b = O.Budget(3, 3, None, clock=lambda: t[0])
        self.assertTrue(b.allow(3))
        self.assertFalse(b.allow(1))
        t[0] += 86_400 * 2   # 다음 달
        self.assertTrue(b.allow(1))

    def test_fetch_failure_keeps_local_counting(self):
        def boom():
            raise RuntimeError("down")
        b = O.Budget(2, 2, boom, background=False)
        self.assertTrue(b.allow(2))
        self.assertFalse(b.allow(1))
        self.assertEqual(b.refresh_error, "RuntimeError")


class ObserverTests(unittest.TestCase):
    def test_disabled_without_keys(self):
        o = O.Observer({})
        self.assertFalse(o.enabled)
        with o.trace("eligibility") as t:
            self.assertIs(t, O.NOOP)
        self.assertFalse(O.Observer({**KEYS, "LANGFUSE_ENABLED": "0"}).enabled)

    def test_child_outside_trace_sends_nothing(self):
        o, c = observer()
        with o.child("rag.search") as x:
            self.assertIs(x, O.NOOP)
        self.assertIs(o.start_child("llm.answer.stream"), O.NOOP)
        self.assertEqual(c.log, [])
        self.assertEqual(o.budget.used(), (0, 0))

    def test_trace_with_children_counts_units_and_hides_content(self):
        o, c = observer()
        with o.trace("eligibility", input={"question": "매출 10억 제조업"}, metadata={"top": 5}) as t:
            with o.child("rag.search", as_type="retriever", input="매출 10억") as s:
                s.update(output="원문", metadata={"hits": 3})
            t.update(metadata={"results": 2})
        starts = [e for e in c.log if e[0] == "start"]
        self.assertEqual([e[1] for e in starts], ["api.eligibility", "rag.search"])
        self.assertTrue(all(e[2]["input"] is None for e in starts))  # 내용은 기본으로 보내지 않는다
        self.assertNotIn("output", [k for e in c.log if e[0] == "update" for k in e[2]])
        self.assertEqual(o.budget.used(), (3, 3))  # 트레이스 2 + 하위 관측 1

    def test_capture_content_opt_in_clips(self):
        o, c = observer(LANGFUSE_CAPTURE_CONTENT="1")
        with o.trace("chat", input="가" * 3000):
            pass
        self.assertEqual(len(c.log[0][2]["input"]), O.MAX_CONTENT + 1)

    def test_over_budget_trace_is_noop(self):
        o, c = observer(monthly=1)
        with o.trace("eligibility") as t:
            self.assertIs(t, O.NOOP)
            with o.child("rag.search") as s:
                self.assertIs(s, O.NOOP)
        self.assertEqual(c.log, [])
        self.assertEqual(o.status()["dropped"], 1)

    def test_errors_mark_level_and_reraise(self):
        o, c = observer()
        with self.assertRaises(ValueError):
            with o.trace("eligibility"):
                raise ValueError("x")
        self.assertIn(("update", "api.eligibility", {"level": "ERROR", "status_message": "ValueError"}), c.log)

    def test_status_has_no_keys(self):
        o, _ = observer()
        s = str(o.status()) + repr(o)
        self.assertNotIn("sk-lf-test", s)
        self.assertNotIn("pk-lf-test", s)


class RouterObservationTests(unittest.TestCase):
    def test_generation_logged_inside_trace_only(self):
        from agent.llm.providers import Completion
        from agent.llm.router import LLMRouter

        class P:
            name, kind, data_policy = "fake", "openai_compat", "self_hosted"

            async def generate(self, messages, schema=None):
                return Completion(text="답", provider="fake", model="m", usage={"prompt_tokens": 3, "completion_tokens": 2})

        o, c = observer()
        O.set_observer(o)
        try:
            r = LLMRouter({"fake": P()}, {"answer": ["fake"]})
            asyncio.run(r.generate("answer", [{"role": "user", "content": "q"}]))
            self.assertEqual(c.log, [])  # 트레이스 밖(평가 스크립트 등)

            async def inside():
                with o.trace("chat"):
                    await r.generate("answer", [{"role": "user", "content": "q"}])
            asyncio.run(inside())
            gen = [e for e in c.log if e[0] == "update" and e[1] == "llm.answer"][0][2]
            self.assertEqual(gen["usage_details"], {"prompt_tokens": 3, "completion_tokens": 2})
            self.assertEqual(gen["metadata"]["provider"], "fake")
            self.assertNotIn("output", gen)
        finally:
            O.set_observer(None)


if __name__ == "__main__":
    unittest.main()
