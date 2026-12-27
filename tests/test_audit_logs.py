"""감사 로그(FR-N12, MR-N5) 시험: 바꾼 일과 거절된 접근이 남는지, 관리자만 보는지, 기록 실패가 작업을 막지 않는지. 네트워크를 쓰지 않는다.

실행: python -m unittest tests.test_audit_logs -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api import dependencies as deps  # noqa: E402
from api.core.config import Settings  # noqa: E402
from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.main import create_app  # noqa: E402
from api.repositories.audit_logs import MemoryAuditStore, SupabaseAuditStore  # noqa: E402
from api.repositories.error_reports import ErrorReportStore  # noqa: E402
from api.repositories.review_queue import ReviewQueueStore  # noqa: E402
from api.repositories.supabase_rest import SupabaseRest  # noqa: E402
from api.routers import admin  # noqa: E402
from api.services import audit as audit_mod  # noqa: E402
from api.services.audit import AuditLog  # noqa: E402
from api.services.reprocess import ReprocessJobs  # noqa: E402
from tests.test_requirement_review_queue import NID, row  # noqa: E402
from tools import requirement_review_queue as Q  # noqa: E402

ADMIN = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-2222-3333-4444-555555555555"
URL = "/api/admin/audit-logs"


class AuditLogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.row = row()
        Q.write_jsonl(d / "queue.jsonl", [self.row])
        self.reports = ErrorReportStore(d / "reports.jsonl")
        jobs = ReprocessJobs(d / "jobs.jsonl")
        self.audit = AuditLog(MemoryAuditStore())
        self.user = CurrentUser(ADMIN, "admin", email="someone@example.org")
        engine = mock.Mock()
        engine.reload_reviews.return_value = {"before": 1, "after": 2, "reviewed": 1}
        self.app = create_app()
        o = self.app.dependency_overrides
        o[deps.get_audit_log] = lambda: self.audit
        o[get_current_user] = lambda: self.user
        o[deps.get_review_store] = lambda: ReviewQueueStore(d / "queue.jsonl")
        o[deps.get_report_store] = lambda: self.reports
        o[deps.get_eligibility_service] = lambda: SimpleNamespace(_engine=engine)
        o[admin.get_reprocess_jobs] = lambda: jobs
        self.c = TestClient(self.app)

    def logs(self, q=""):
        self.audit.flush()
        r = self.c.get(URL + q)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def seen(self, q=""):
        return [(x["action"], x["target_type"], x["target_id"], x["allowed"]) for x in reversed(self.logs(q)["items"])]

    def change_everything(self):
        s = self.row["source_text"].index("창업 3년 이내")
        cond = {"condition_type": "ELIGIBILITY", "field": "BUSINESS_AGE", "operator": "LTE", "value": 3, "start_char": s, "end_char": s + 8}
        for body, code in (({"action": "save", "conditions": [cond], "review_comment": "비밀 메모"}, 200),
                           ({"action": "verify", "conditions": [], "none_in_text": True, "whole_notice_conditions_complete": True}, 200),
                           ({"action": "reopen"}, 200)):
            self.assertEqual(self.c.put(f"/api/admin/reviews/{NID}", json=body).status_code, code)
        self.assertEqual(self.c.post("/api/admin/reviews/ingest").status_code, 200)
        self.assertEqual(self.c.post("/api/admin/reviews/reload").status_code, 200)
        with mock.patch("api.services.reprocess.failed_extractions", return_value=[{"run": "r", "file": "a.pdf", "notice_id": NID, "status": "FAILED"}]):
            job = self.c.post("/api/admin/reprocess", json={"stage": "EXTRACT"})
        self.assertEqual(job.status_code, 202, job.text)
        rid = self.reports.add(notice_id=NID, user_id=OTHER, kind="OTHER", message="제보 내용", evaluation_id=None, reason_codes=[])["report_id"]
        self.assertEqual(self.c.patch(f"/api/admin/reports/{rid}", json={"status": "RESOLVED", "note": "비밀 메모"}).status_code, 200)
        return job.json()["job_id"], rid

    def test_every_change_is_recorded_without_content(self):
        job, rid = self.change_everything()
        self.assertEqual(self.seen(), [("review.save", "notice", NID, True), ("review.verify", "notice", NID, True), ("review.reopen", "notice", NID, True),
                                       ("review.ingest", "review_queue", None, True), ("engine.reload", "engine", None, True),
                                       ("reprocess.create", "job", job, True), ("report.update", "report", rid, True)])
        d = self.logs()
        self.assertEqual({x["actor_id"] for x in d["items"]}, {ADMIN})
        self.assertTrue({x["action"] for x in d["items"]} <= set(d["actions"]))
        text = json.dumps(d["items"], ensure_ascii=False)
        for secret in ("비밀 메모", "someone@", "제보 내용", "창업 3년"):
            self.assertNotIn(secret, text)

    def test_failed_verify_is_recorded_as_saved_draft(self):
        with mock.patch("tools.requirement_review_queue.check_row", return_value=["문제"]):
            r = self.c.put(f"/api/admin/reviews/{NID}", json={"action": "verify", "conditions": [], "none_in_text": True})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.seen(), [("review.save", "notice", NID, True)])

    def test_rejected_change_is_not_recorded_as_done(self):
        self.assertEqual(self.c.put("/api/admin/reviews/none", json={"action": "reopen"}).status_code, 404)
        self.assertEqual(self.c.patch("/api/admin/reports/none", json={"status": "RESOLVED"}).status_code, 404)
        self.assertEqual(self.seen(), [])

    def test_denied_access_is_recorded_once_a_minute_without_query(self):
        self.user = CurrentUser(OTHER, "user")
        for _ in range(3):
            self.assertEqual(self.c.get(f"/api/admin/reviews/{NID}?q=검색어").status_code, 403)
        self.assertEqual(self.c.post("/api/admin/reviews/ingest").status_code, 403)
        self.user = CurrentUser(ADMIN, "admin")
        self.assertEqual(self.seen(), [("admin.access", "route", "GET /api/admin/reviews/{notice_id}", False),
                                       ("admin.access", "route", "POST /api/admin/reviews/ingest", False)])
        self.assertEqual(self.logs()["items"][0]["actor_id"], OTHER)

    def test_only_admin_reads_logs(self):
        for role in ("user", "reviewer"):
            self.user = CurrentUser(OTHER, role)
            r = self.c.get(URL)
            self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (403, "ROLE_DENIED"))
        del self.app.dependency_overrides[get_current_user]
        with mock.patch.dict("os.environ", {"APP_DEV_AUTH": "0"}):
            self.assertEqual(self.c.get(URL).status_code, 401)

    def test_filters_and_pages(self):
        for i in range(5):
            self.audit.record(ADMIN, "review.save", "notice", f"N:{i}")
        self.audit.record(OTHER, "admin.access", "route", "GET /x", allowed=False)
        self.audit.flush()
        rows = self.audit.store._rows
        rows[0]["created_at"] = "2026-12-24T14:59:59+00:00"  # 한국 시각 24일 23:59:59
        rows[1]["created_at"] = "2026-12-24T15:00:00+00:00"  # 한국 시각 25일 00:00
        page = self.logs("?action=review.save&offset=2&limit=2")
        self.assertEqual((page["total"], [x["target_id"] for x in page["items"]]), (5, ["N:2", "N:1"]))
        self.assertEqual([x[2] for x in self.seen("?from=2026-12-24&to=2026-12-24")], ["N:0"])
        self.assertEqual([x[2] for x in self.seen("?from=2026-12-25&to=2026-12-25")], ["N:1"])
        self.assertEqual([x[2] for x in self.seen("?allowed=false")], ["GET /x"])
        self.assertEqual([x[2] for x in self.seen(f"?actor={OTHER}")], ["GET /x"])
        for bad in ("?from=2026-12-26&to=2026-12-25", "?from=어제", "?actor=someone@example.org", "?limit=1000", "?to=9999-12-31"):
            self.assertEqual(self.c.get(URL + bad).status_code, 422, bad)

    def test_storage_failure_does_not_block_the_change(self):
        self.audit.store.add = mock.Mock(side_effect=httpx.ConnectError("x"))
        with self.assertLogs("jiwongak.audit", "ERROR") as logs:
            r = self.c.put(f"/api/admin/reviews/{NID}", json={"action": "reopen"})
            self.audit.flush()
        self.assertEqual(r.status_code, 200)
        self.assertIn("review.reopen", logs.output[0])

    def test_full_queue_drops_and_logs(self):
        with mock.patch.object(audit_mod, "MAX_PENDING", 0), self.assertLogs("jiwongak.audit", "ERROR"):
            self.audit.record(ADMIN, "review.save")
        self.assertEqual(self.seen(), [])

    def test_dev_user_has_no_actor(self):
        self.audit.record("local-dev", "review.save")
        self.assertIsNone(self.logs()["items"][0]["actor_id"])


class SupabaseAuditTest(unittest.TestCase):
    def db(self, handler):
        return SupabaseRest("https://example.supabase.co", "k", client=httpx.Client(transport=httpx.MockTransport(handler)))

    def test_query_and_total(self):
        got = []

        def handler(req):
            got.append(req)
            return httpx.Response(206, json=[{"id": "1"}], headers={"content-range": "50-50/51"})

        from datetime import datetime, timezone
        t = datetime(2026, 12, 25, tzinfo=timezone.utc)
        rows, total = SupabaseAuditStore(self.db(handler)).page(since=t, until=t, action="review.save", allowed=False, actor=ADMIN, offset=50, limit=50)
        self.assertEqual((rows, total), ([{"id": "1"}], 51))
        q = dict(got[0].url.params)
        self.assertEqual(q["and"], "(created_at.gte.2026-12-25T00:00:00+00:00,created_at.lt.2026-12-25T00:00:00+00:00)")
        self.assertEqual((q["action"], q["allowed"], q["actor_id"], q["offset"], q["limit"]), ("eq.review.save", "is.false", f"eq.{ADMIN}", "50", "50"))
        self.assertIn("%2B00", str(got[0].url))
        self.assertEqual(got[0].headers["prefer"], "count=exact")

    def test_page_past_the_end(self):
        def handler(req):
            if req.url.params["offset"] == "0":
                return httpx.Response(206, json=[{"id": "1"}], headers={"content-range": "0-0/7"})
            return httpx.Response(416, json={"code": "PGRST103"})

        self.assertEqual(self.db(handler).page("audit_logs", offset=100), ([], 7))

    def test_only_deployed_server_writes_to_supabase(self):
        keys = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SECRET_KEY": "k"}
        for env, extra, persistent in (("local", keys, False), ("prod", keys, True), ("prod", {}, False)):
            deps.get_audit_log.cache_clear()
            s = Settings(_env_file=None, APP_ENV=env, **{"SUPABASE_URL": None, "SUPABASE_SECRET_KEY": None, **extra})
            with mock.patch.object(deps, "get_settings", return_value=s):
                self.assertIs(deps.get_audit_log().store.persistent, persistent)
        deps.get_audit_log.cache_clear()


if __name__ == "__main__":
    unittest.main()
