"""오류 제보의 Supabase 저장(REPORT_STORE=supabase) 시험. 가짜 표와 임시 파일만 쓴다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_error_reports_supabase -v
"""
import sys
import tempfile
import threading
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
from api.repositories.error_reports import ErrorReportStore  # noqa: E402
from api.repositories.error_reports_supabase import SupabaseReportStore  # noqa: E402
from api.repositories.supabase_rest import SupabaseError  # noqa: E402
from api.routers import reports  # noqa: E402

A = "00000000-0000-0000-0000-00000000000a"
GONE = "00000000-0000-0000-0000-0000000000ff"  # 탈퇴한 사용자(auth.users에 없음)
URL = "/api/notices/BIZINFO:1/reports"
NO_TABLE = SupabaseError(404, "PGRST205", "error_reports")


class FakeTable:
    """기본 키 덮어쓰기와 user_id 외래 키만 흉내 낸다. fail이 있으면 그 예외를 낸다. lost면 쓰고 나서 답을 잃는다."""

    def __init__(self):
        self.t, self.fail, self.lost = {}, None, False
        self.orders, self.hold = [], None  # hold: 다음 쓰기 한 번을 멈춘다(보낸 요청이 늦게 도착한 것처럼)
        self.held = threading.Event()

    def select(self, table, columns="*", **kw):
        self.orders.append(kw.get("order"))
        if self.fail:
            raise self.fail
        return [dict(r) for r in self.t.values()]

    def upsert(self, table, rows, on_conflict, **kw):
        assert on_conflict == "report_id"
        hold, self.hold = self.hold, None
        if hold is not None:
            self.held.set()
            assert hold.wait(10)
        if self.fail:
            raise self.fail
        if any(r["user_id"] == GONE for r in rows):
            raise SupabaseError(409, "23503", table)
        self.t.update({r["report_id"]: dict(r) for r in rows})
        if self.lost:
            raise httpx.ReadTimeout("lost")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sub" / "error_reports.jsonl"
        self.table = FakeTable()
        self.file = ErrorReportStore(self.path)
        self.store = SupabaseReportStore(self.table, self.file)

    def add(self, user=A, **kw):
        return self.store.add(**{"notice_id": "BIZINFO:1", "user_id": user, "kind": "OTHER", "message": "m", "evaluation_id": None,
                                 "reason_codes": [], **kw})

    def resolve(self, rid):
        return self.store.update(rid, lambda r: {**r, "status": "RESOLVED", "handled_at": "2026-12-22T01:00:00+00:00",
                                                 "handled_by": A, "admin_note": "", "history": [{"to": "RESOLVED"}]})


class StoreTest(Base):
    def test_report_goes_to_file_and_table(self):
        row = self.add()
        self.assertEqual([r["report_id"] for r in self.file.rows()], [row["report_id"]])
        self.assertEqual(self.table.t[row["report_id"]]["user_id"], A)
        self.assertEqual(self.store.read(), ([row], False))

    def test_report_survives_in_file_when_table_missing_or_down(self):
        for fail in (NO_TABLE, httpx.ConnectError("x"), httpx.ReadTimeout("x")):
            with self.subTest(fail=type(fail).__name__):
                self.table.fail = fail
                row = self.add()
                rows, partial = self.store.read()
                self.assertIn(row, rows)
                self.assertTrue(partial)

    def test_missed_and_old_reports_are_copied_later(self):
        old = self.file.add(notice_id="N:0", user_id="local-dev", kind="OTHER", message="", evaluation_id=None, reason_codes=[])
        self.table.fail = NO_TABLE
        missed = self.add()
        self.assertFalse(self.store.sync())
        self.table.fail = None
        new = self.add()
        self.assertEqual(set(self.table.t), {old["report_id"], missed["report_id"], new["report_id"]})
        self.assertIsNone(self.table.t[old["report_id"]]["user_id"])  # uuid가 아닌 개발용 사용자

    def test_lost_answer_does_not_duplicate(self):
        self.table.lost = True
        row = self.add()
        self.table.lost = False
        self.assertTrue(self.store.sync())
        self.assertEqual(list(self.table.t), [row["report_id"]])
        self.assertEqual(len(self.store.rows()), 1)

    def test_new_server_reads_and_updates_from_table(self):
        row = self.add()
        self.path.unlink()
        self.assertEqual([r["report_id"] for r in self.store.rows()], [row["report_id"]])
        self.assertEqual(self.resolve(row["report_id"])["status"], "RESOLVED")
        self.assertEqual(self.table.t[row["report_id"]]["status"], "RESOLVED")

    def test_status_changed_during_outage_wins_and_is_copied(self):
        row = self.add()
        self.table.fail = httpx.ConnectError("x")
        self.resolve(row["report_id"])
        self.table.fail = None
        self.assertEqual(self.store.rows()[0]["status"], "RESOLVED")
        self.assertTrue(self.store.sync())
        self.assertEqual(self.table.t[row["report_id"]]["status"], "RESOLVED")

    def test_deleted_user_does_not_block_other_reports(self):
        self.table.fail = NO_TABLE
        gone, ok = self.add(user=GONE), self.add()
        self.table.fail = None
        self.assertTrue(self.store.sync())
        self.assertIsNone(self.table.t[gone["report_id"]]["user_id"])
        self.assertEqual(self.table.t[ok["report_id"]]["user_id"], A)


class ConcurrentCopyTest(Base):
    """늦게 도착한 옛 쓰기가 표를 되돌리지 않고, 멈춘 표 쓰기가 다른 요청을 막지 않는다."""

    def run_in_thread(self, fn):
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        return t

    def hold_next_write(self):
        self.table.hold = release = threading.Event()
        self.addCleanup(release.set)
        return release

    def test_late_sync_does_not_revert_a_handled_report(self):
        row = self.file.add(notice_id="N:1", user_id=A, kind="OTHER", message="", evaluation_id=None, reason_codes=[])
        release = self.hold_next_write()
        syncing = self.run_in_thread(self.store.sync)  # NEW로 읽고 보내는 중
        self.assertTrue(self.table.held.wait(5))
        updating = self.run_in_thread(lambda: self.resolve(row["report_id"]))
        updating.join(2)
        self.assertFalse(updating.is_alive(), "멈춘 동기화가 관리자의 처리를 막았다")
        release.set()
        syncing.join(5)
        self.assertFalse(syncing.is_alive())
        self.assertEqual(self.table.t[row["report_id"]]["status"], "RESOLVED")

    def test_late_first_copy_does_not_revert_a_handled_report(self):
        self.store.sync()
        release = self.hold_next_write()
        adding = self.run_in_thread(self.add)
        self.assertTrue(self.table.held.wait(5))
        rid = self.file.rows()[0]["report_id"]
        updating = self.run_in_thread(lambda: self.resolve(rid))
        updating.join(2)
        self.assertFalse(updating.is_alive())
        release.set()
        adding.join(5)
        self.assertEqual(self.table.t[rid]["status"], "RESOLVED")

    def test_new_report_does_not_wait_and_is_copied_when_the_slow_write_ends(self):
        self.file.add(notice_id="N:1", user_id=A, kind="OTHER", message="", evaluation_id=None, reason_codes=[])
        release = self.hold_next_write()
        syncing = self.run_in_thread(self.store.sync)
        self.assertTrue(self.table.held.wait(5))
        adding = self.run_in_thread(self.add)
        adding.join(2)
        self.assertFalse(adding.is_alive(), "멈춘 동기화가 새 제보를 막았다")
        release.set()
        syncing.join(5)
        self.assertEqual(set(self.table.t), {r["report_id"] for r in self.file.rows()})

    def test_parallel_adds_and_updates_all_reach_the_table(self):
        def work():
            for _ in range(5):
                self.resolve(self.add()["report_id"])
        ts = [self.run_in_thread(work) for _ in range(6)]
        for t in ts:
            t.join(20)
            self.assertFalse(t.is_alive(), "교착")
        self.assertEqual(len(self.table.t), 30)
        self.assertEqual({r["status"] for r in self.table.t.values()}, {"RESOLVED"})

    def test_table_is_read_in_a_fixed_order(self):
        """1,000건을 넘으면 나눠 읽으므로 순서가 고정돼야 빠지거나 겹치지 않는다."""
        self.store.sync()
        self.store.read()
        self.assertEqual(self.table.orders, ["report_id.asc", "report_id.asc"])


class ApiTest(Base):
    def setUp(self):
        super().setUp()
        app = create_app()
        app.dependency_overrides[deps.get_report_store] = lambda: self.store
        app.dependency_overrides[deps.get_notice_service] = lambda: SimpleNamespace(get=lambda nid: None)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(A, "admin")
        self.c = TestClient(app, raise_server_exceptions=False)
        reports._hits.clear()
        self.addCleanup(reports._hits.clear)

    def test_outage_keeps_accepting_and_list_says_partial(self):
        self.assertFalse(self.c.get("/api/admin/reports").json()["partial"])
        self.table.fail = httpx.ConnectError("x")
        self.assertEqual(self.c.post(URL, json={"kind": "OTHER"}).status_code, 201)
        d = self.c.get("/api/admin/reports").json()
        self.assertEqual((d["total"], d["partial"]), (1, True))

    def test_not_stored_anywhere_is_503(self):
        self.table.fail = httpx.ConnectError("x")
        with mock.patch.object(self.file, "append", side_effect=OSError("disk")):
            r = self.c.post(URL, json={"kind": "OTHER"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (503, "REPORTS_UNAVAILABLE"))

    def test_file_failure_is_covered_by_table(self):
        with mock.patch.object(self.file, "append", side_effect=OSError("disk")):
            r = self.c.post(URL, json={"kind": "OTHER"})
        self.assertEqual(r.status_code, 201)
        self.assertIn(r.json()["report_id"], self.table.t)

    def test_update_unknown_report(self):
        path = "/api/admin/reports/r_none"
        self.assertEqual(self.c.patch(path, json={"status": "NEW"}).status_code, 404)
        self.table.fail = httpx.ConnectError("x")  # 표에만 있는 제보일 수 있어 없다고 답하지 않는다
        self.assertEqual(self.c.patch(path, json={"status": "NEW"}).status_code, 503)

    def test_file_only_store_disk_failure_is_503(self):
        self.store = self.file
        with mock.patch.object(self.file, "append", side_effect=OSError("disk")):
            self.assertEqual(self.c.post(URL, json={"kind": "OTHER"}).status_code, 503)


class SettingTest(unittest.TestCase):
    def store(self, **env):
        deps.get_report_store.cache_clear()
        self.addCleanup(deps.get_report_store.cache_clear)
        with mock.patch.object(deps, "get_settings", return_value=Settings(_env_file=None, **env)):
            return deps.get_report_store()

    def test_default_is_file(self):
        self.assertIsInstance(self.store(SUPABASE_URL="https://x.supabase.co", SUPABASE_SECRET_KEY="k"), ErrorReportStore)

    def test_supabase(self):
        self.assertIsInstance(self.store(REPORT_STORE="supabase", SUPABASE_URL="https://x.supabase.co", SUPABASE_SECRET_KEY="k"),
                              SupabaseReportStore)

    def test_supabase_without_keys_stays_on_file(self):
        self.assertIsInstance(self.store(REPORT_STORE="supabase", SUPABASE_URL=None, SUPABASE_SECRET_KEY=None), ErrorReportStore)


if __name__ == "__main__":
    unittest.main()
