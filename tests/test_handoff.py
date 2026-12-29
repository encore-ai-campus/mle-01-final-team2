"""채팅의 유보·복구 실패를 사람 검수로 넘기는 일(api/services/handoff.py)과 검수자 역할. 네트워크·모델 없이 돈다."""
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from api.core.config import Settings
from api.dependencies import (
    get_notice_service,
    get_orchestrator,
    get_report_store,
    get_review_store,
)
from api.dependencies.auth import CurrentUser, get_current_user
from api.main import create_app
from api.repositories.error_reports import ErrorReportStore
from api.repositories.review_queue import ReviewQueueStore
from api.services import handoff

NID = "BIZINFO:1"
HELD = {"type": "verdict", "notice_id": NID, "verdict": "NEEDS_CHECK", "reasons": ["REQ_UNPARSED"]}


def done(outcome="answered", *codes):
    return {"type": "done", "outcome": outcome, "reason_code": None, "runs": [{"name": "notice_qa", "reason_code": c} for c in codes]}


class ReasonTest(unittest.TestCase):
    def pick(self, nid, *events):
        w = handoff.Watcher(nid)
        for e in events:
            w.see(e)
        return w.reasons(events[-1])

    def test_reasons(self):
        self.assertEqual(self.pick(NID, done()), [])
        self.assertEqual(self.pick(NID, done("refused")), [])
        self.assertEqual(self.pick(NID, done("held", "INSUFFICIENT_PROFILE")), [])  # 사용자가 조건을 더 넣으면 풀린다
        self.assertEqual(self.pick(NID, done("held", "NO_EVIDENCE")), ["NO_EVIDENCE"])
        self.assertEqual(self.pick(None, done("held", "NO_EVIDENCE")), [])  # 볼 공고가 없다
        self.assertEqual(self.pick(NID, done("answered", "NO_EVIDENCE", None)), [])  # 다른 단계가 답했다
        self.assertEqual(self.pick(None, done("degraded")), ["RECOVERY_FAILED"])
        self.assertEqual(self.pick(NID, done("answered", "OUTPUT_BLOCKED")), ["OUTPUT_BLOCKED"])

    def test_unreviewed_verdict_only_for_asked_notice(self):
        self.assertEqual(self.pick(NID, HELD, done()), ["VERDICT_HELD"])
        self.assertEqual(self.pick(None, HELD, done()), [])
        self.assertEqual(self.pick("BIZINFO:2", HELD, done()), [])
        self.assertEqual(self.pick(NID, {**HELD, "reasons": ["MISSING_INPUT"]}, done()), [])


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ErrorReportStore(Path(tmp.name) / "reports.jsonl")
        queue = Path(tmp.name) / "queue.jsonl"
        queue.write_text("", encoding="utf-8")
        self.user = CurrentUser(f"user-{uuid.uuid4()}", "user")  # 사용자별 요청 한도에 서로 걸리지 않게
        self.app = create_app()
        self.app.dependency_overrides.update({
            get_report_store: lambda: self.store, get_review_store: lambda: ReviewQueueStore(queue), get_orchestrator: lambda: None,
            get_current_user: lambda: self.user,
            get_notice_service: lambda: SimpleNamespace(get=lambda n: SimpleNamespace(title="시험 공고") if n == NID else None)})
        self.c = TestClient(self.app)


class ChatHandoffTest(Base):
    def ask(self, *events, notice_id=NID, fail=False):
        async def fake(_graph, _req):
            for e in events:
                yield e
            if fail:
                raise RuntimeError("x")

        with mock.patch("agent.orchestrator.run_orchestrated", fake):
            r = self.c.post("/api/chat", json={"question": "비밀 질문입니다", "notice_id": notice_id})
        self.assertEqual(r.status_code, 200)
        return [json.loads(x[6:]) for x in r.text.splitlines() if x.startswith("data: ")]

    def test_timing_trace_is_opt_in_and_does_not_change_sse_payload(self):
        with mock.patch.dict(os.environ, {"LLM_CALL_TRACE_ENABLED": "1"}), \
                self.assertLogs("jiwongak.llm.call_trace", level="INFO") as captured:
            events = self.ask(done())
        self.assertEqual(events[-1]["type"], "done")
        self.assertIn("handoff", events[-1])
        self.assertNotIn("first_sse_event_ms", events[-1])
        record_line = next(line for line in captured.output if "llm_call_trace " in line)
        record = json.loads(record_line.split("llm_call_trace ", 1)[1])
        self.assertEqual(record["event"], "chat_timing")
        self.assertIsNotNone(record["first_sse_event_ms"])
        self.assertIsNotNone(record["handoff_wait_ms"])
        self.assertEqual(record["event_count"], 1)

    def test_saved_without_question_or_user(self):
        self.assertIs(self.ask(HELD, done())[-1]["handoff"], True)
        row, = self.store.rows()
        self.assertEqual((row["kind"], row["notice_id"], row["user_id"], row["reason_codes"]), ("AUTO_HANDOFF", NID, None, ["VERDICT_HELD"]))
        self.assertNotIn("비밀", json.dumps(row, ensure_ascii=False))
        self.assertNotIn(self.user.user_id, json.dumps(row))

    def test_open_item_is_not_repeated(self):
        for _ in range(3):
            self.assertIs(self.ask(HELD, done())[-1]["handoff"], True)
        self.assertEqual(len(self.store.rows()), 1)
        self.ask(HELD, done("degraded"))  # 새 사유만 더한다
        self.assertEqual([r["reason_codes"] for r in self.store.rows()], [["VERDICT_HELD"], ["RECOVERY_FAILED"]])
        for r in self.store.rows():
            self.store.update(r["report_id"], lambda x: {**x, "status": "RESOLVED"})
        self.ask(HELD, done())  # 처리한 뒤 다시 생기면 다시 넣는다
        self.assertEqual(len(self.store.rows()), 3)

    def test_unknown_notice_and_normal_answer(self):
        self.assertIs(self.ask(done("degraded"), notice_id="아무 글")[-1]["handoff"], False)
        self.assertIs(self.ask(done())[-1]["handoff"], False)
        self.assertEqual(self.store.rows(), [])

    def test_store_failure_keeps_answer(self):
        self.store.add = mock.Mock(side_effect=OSError)
        self.assertIs(self.ask(HELD, done())[-1]["handoff"], False)

    def test_stream_error_is_recorded(self):
        self.assertEqual(self.ask(HELD, fail=True)[-1]["type"], "error")
        self.assertEqual(self.store.rows()[0]["reason_codes"], ["RECOVERY_FAILED"])

    def test_switch_off(self):
        with mock.patch.dict("os.environ", {"CHAT_HANDOFF": "0"}):
            self.assertIs(self.ask(HELD, done())[-1]["handoff"], False)
        self.assertEqual(self.store.rows(), [])

    def test_user_cannot_send_this_kind(self):
        self.assertEqual(self.c.post(f"/api/notices/{NID}/reports", json={"kind": "AUTO_HANDOFF"}).status_code, 422)


class ReviewerRoleTest(Base):
    def test_role_from_id_list_only(self):
        s = Settings(_env_file=None, ADMIN_USER_IDS="a", REVIEWER_USER_IDS="a, r,x@y.z")
        self.assertEqual([s.role_of(u, e) for u, e in (("a", None), ("r", None), ("u", "x@y.z"))], ["admin", "reviewer", "user"])

    def test_reviewer_reach(self):
        row = self.store.add(notice_id=NID, user_id="sender", kind="OTHER", message="", evaluation_id=None, reason_codes=[])
        want = {"user": (403, 403, 403, 403, 403), "reviewer": (200, 200, 403, 403, 403)}
        for role, codes in want.items():
            self.user = CurrentUser("p", role)
            got = (self.c.get("/api/admin/reviews"), self.c.get("/api/admin/reports"), self.c.post("/api/admin/reviews/ingest"),
                   self.c.get("/api/admin/status"), self.c.get("/api/admin/monitoring"))
            self.assertEqual(tuple(r.status_code for r in got), codes, role)
        self.assertIsNone(self.c.get("/api/admin/reports").json()["items"][0]["user_id"])
        r = self.c.patch(f"/api/admin/reports/{row['report_id']}", json={"status": "RESOLVED"})
        self.assertEqual((r.status_code, r.json()["report"]["user_id"]), (200, None))
        self.assertEqual(self.store.rows()[0]["user_id"], "sender")  # 저장된 값은 그대로다
        self.user = CurrentUser("p", "admin")
        self.assertEqual(self.c.get("/api/admin/reports").json()["items"][0]["user_id"], "sender")


if __name__ == "__main__":
    unittest.main()
