"""Supabase로 옮긴 검수 큐·수집 기록 시험. 가짜 DB(메모리)만 쓴다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_supabase_stores -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.repositories import review_queue_supabase as RQ
from api.repositories.supabase_rest import SupabaseRest, base_url
from api.services.admin_status import build_status, latest_runs
from tests.test_requirement_review_queue import row
from tools import record_ingest_runs as R
from tools import sync_review_queue_supabase as SQ

UID = "0b6f3c1e-1111-4a2b-9c3d-123456789abc"


class FakeDb:
    """select·insert·update만 흉내 낸다. 필터는 eq.만, 열 선택은 무시하고 전체 행(+별칭 run_id·reviewer_label)을 준다."""

    def __init__(self, tables=None):
        self.t = {k: [dict(r) for r in v] for k, v in (tables or {}).items()}
        self.calls = []

    def _match(self, r, filters):
        return all(str(r.get(k)) == v[3:] for k, v in (filters or {}).items())

    def select(self, table, columns="*", filters=None, order=None, limit=None):
        self.calls.append(("select", table, columns))
        rows = [r for r in self.t.get(table, []) if self._match(r, filters)]
        out = []
        for r in rows:
            x = dict(r)
            if "run_id" in columns:
                x["run_id"] = (r.get("steps") or {}).get("run_id")
            if "reviewer_label" in columns:
                x["reviewer_label"] = (r.get("payload") or {}).get("reviewer_label")
            if columns != "*":
                x.pop("payload", None) if "payload," not in columns and not columns.startswith("payload") else None
            out.append(x)
        if order and order.startswith("started_at.desc"):
            out.sort(key=lambda r: r.get("started_at") or "", reverse=True)
        return out[:limit] if limit else out

    def insert(self, table, rows, returning=False):
        self.calls.append(("insert", table, len(rows)))
        self.t.setdefault(table, []).extend(dict(r) for r in rows)
        return []

    def update(self, table, filters, values, returning=True):
        self.calls.append(("update", table, dict(filters)))
        out = []
        for r in self.t.get(table, []):
            if self._match(r, filters):
                r.update(values)
                out.append(dict(r))
        return out


class MappingTests(unittest.TestCase):
    def test_roundtrip_keeps_every_key(self):
        r = {**row(), "reviewer": "검수자A", "priority_rank": 3, "prefill_candidates": [{"a": 1}, {"b": 2}]}
        db = RQ.to_db(r)
        self.assertIsNone(db["reviewer"])  # uuid가 아니면 열에 넣지 않는다(auth.users 외래 키)
        self.assertEqual(db["payload"]["reviewer_label"], "검수자A")
        self.assertEqual(db["notice_meta"]["n_prefill"], 2)
        self.assertNotIn("title", db["payload"])
        back = RQ.from_db(db)
        for k, v in r.items():
            self.assertEqual(back[k], v, k)

    def test_uuid_reviewer_goes_to_column(self):
        db = RQ.to_db({**row(), "reviewer": UID})
        self.assertEqual(db["reviewer"], UID)
        self.assertNotIn("reviewer_label", db["payload"])

    def test_base_url_strips_rest_path(self):
        self.assertEqual(base_url("https://x.supabase.co/rest/v1/"), "https://x.supabase.co")


class StoreTests(unittest.TestCase):
    def setUp(self):
        a = RQ.to_db({**row(), "priority_rank": 1})
        b = RQ.to_db({**row(), "notice_id": "KSTARTUP:2", "title": "다른 공고", "priority_rank": 2})
        self.db = FakeDb({"review_queue": [a, b]})
        self.now = [0.0]
        self.store = RQ.SupabaseReviewQueueStore(self.db, Path("svc"), ttl_s=60, clock=lambda: self.now[0])
        self.pending = []  # 뒤에서 새로 읽기를 시험에서는 손으로 돌린다
        self.store._spawn = self.pending.append

    def run_pending(self):
        while self.pending:
            self.pending.pop(0)()

    def selects(self):
        return sum(1 for c in self.db.calls if c[0] == "select")

    def test_stale_rows_served_while_refreshing(self):
        self.store.rows()
        self.db.t["review_queue"][1]["review_status"] = "VERIFIED"
        self.now[0] = 61
        self.assertNotEqual(self.store.rows()[1]["review_status"], "VERIFIED")  # 기다리지 않고 옛 값
        self.store.rows()
        self.assertEqual(len(self.pending), 1)  # 새로 읽기는 한 번만 건다
        self.run_pending()
        self.assertEqual(self.store.rows()[1]["review_status"], "VERIFIED")
        self.assertEqual(self.pending, [])  # 새로 읽은 뒤엔 TTL 안

    def test_refresh_does_not_overwrite_concurrent_update(self):
        self.store.rows()
        self.now[0] = 61
        self.store.rows()  # 새로 읽기 예약
        self.store.update("KSTARTUP:2", lambda r: {**r, "review_status": "NEEDS_REVIEW"})
        refresh = self.pending.pop()
        self.db.t["review_queue"][1]["review_status"] = "옛 값"  # 고치기 전에 읽힌 것처럼
        refresh()
        self.assertEqual(self.store.rows()[1]["review_status"], "NEEDS_REVIEW")
        self.assertEqual(len(self.pending), 1)  # 버리고 다음 요청 때 다시 읽는다

    def test_refresh_failure_keeps_old_rows(self):
        self.store.rows()
        self.now[0] = 61
        self.store.rows()
        self.db.select = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
        self.run_pending()
        self.assertEqual(len(self.store.rows()), 2)

    def test_list_get_update_and_cache(self):
        self.assertTrue(self.store.available())
        rows = self.store.rows()
        self.assertEqual([r["notice_id"] for r in rows], [row()["notice_id"], "KSTARTUP:2"])
        self.assertEqual(rows[1]["title"], "다른 공고")
        n_select = sum(1 for c in self.db.calls if c[0] == "select")
        self.store.rows()
        self.assertEqual(sum(1 for c in self.db.calls if c[0] == "select"), n_select)  # TTL 안에서는 다시 읽지 않는다
        saved = self.store.update("KSTARTUP:2", lambda r: {**r, "review_status": "NEEDS_REVIEW", "reviewer": "검수자A"})
        self.assertEqual(saved["review_status"], "NEEDS_REVIEW")
        self.assertEqual(saved["reviewer"], "검수자A")
        self.assertEqual(self.store.rows()[1]["review_status"], "NEEDS_REVIEW")  # 캐시도 고친다
        self.assertIsNone(self.store.update("없음", lambda r: r))
        self.now[0] = 61
        self.store.rows()
        self.run_pending()
        self.assertGreater(sum(1 for c in self.db.calls if c[0] == "select"), n_select)

    def test_export_only_verified(self):
        self.store.update("KSTARTUP:2", lambda r: {**r, "review_status": "VERIFIED", "reviewed_at": "2026-11-30T00:00:00+00:00"})
        self.assertEqual([r["notice_id"] for r in self.store.export_rows()], ["KSTARTUP:2"])

    def test_unavailable_when_db_fails(self):
        class Broken:
            def select(self, *a, **k):
                raise RuntimeError("down")
        self.assertFalse(RQ.SupabaseReviewQueueStore(Broken(), Path("svc")).available())


class IngestRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _biz(self, name, items, complete=True):
        d = self.root / "biz" / name
        d.mkdir(parents=True)
        (d / "manifest.json").write_text(json.dumps({"collected_at": f"{name[:4]}-{name[4:6]}-{name[6:8]}T01:00:00+09:00", "finished_at": None,
                                                     "complete": complete, "totCnt_reported": len(items) + 1, "rows_retrieved": len(items)}))
        (d / "page_001.json").write_text(json.dumps({"jsonArray": [{"pblancId": k, "updtPnttm": v} for k, v in items.items()]}))

    def test_counts_against_previous_run_and_push_once(self):
        self._biz("20261124_000000", {"A": "1", "B": "1", "C": "1"})
        self._biz("20261129_000000", {"A": "1", "B": "2", "D": "1"}, complete=False)
        recs = [r for r in R.build_records({"BIZINFO": self.root / "biz", "KSTARTUP": self.root / "none"})]
        self.assertEqual(len(recs), 2)
        first, second = recs
        self.assertIsNone(first["counts"]["new"])
        self.assertEqual({k: second["counts"][k] for k in ("new", "changed", "removed", "failed")},
                         {"new": 1, "changed": 1, "removed": 1, "failed": 1})
        self.assertEqual(second["status"], "PARTIAL")
        self.assertEqual(second["counts"]["compared_with"], "20261124_000000")
        db = FakeDb({"ingest_runs": []})
        self.assertEqual(R.push(recs, db)["inserted"], 2)
        self.assertEqual(R.push(recs, db)["inserted"], 0)  # 이미 올린 실행은 다시 넣지 않는다
        runs = latest_runs(db)
        self.assertEqual(runs["BIZINFO"]["run_id"], "20261129_000000")

    def test_status_uses_runs(self):
        notices = [{"source": "BIZINFO", "fetched_at": "2026-11-29T01:00:00+09:00", "notice_id": "x"}]
        runs = {"BIZINFO": {"run_id": "r1", "status": "SUCCESS", "counts": {"fetched": 10, "new": 2, "changed": 1, "failed": 0}}}
        s = build_status(notices, queue_rows=None, raw=None, cleaning_report=None, extraction=None, runs=runs)
        self.assertEqual(s["sources"][0]["last_run"], {"run_id": "r1", "status": "SUCCESS", "fetched": 10, "new": 2, "changed": 1, "failed": 0})
        s2 = build_status(notices, queue_rows=None, raw=None, cleaning_report=None, extraction=None)
        self.assertIsNone(s2["sources"][0]["last_run"]["new"])


class RestTests(unittest.TestCase):
    def test_select_pages_with_range(self):
        class Resp:
            def __init__(self, data):
                self.status_code, self._d = 200, data

            def json(self):
                return self._d

        class Client:
            def __init__(self):
                self.ranges = []

            def get(self, url, params, headers):
                self.ranges.append(headers["Range"])
                start = int(headers["Range"].split("-")[0])
                return Resp([{"i": i} for i in range(start, min(start + 1000, 1500))])

        c = Client()
        rows = SupabaseRest("https://x.supabase.co", "k", client=c).select("t")
        self.assertEqual(len(rows), 1500)
        self.assertEqual(c.ranges, ["0-999", "1000-1999"])


class SyncQueueTests(unittest.TestCase):
    def test_plan_keeps_review_work(self):
        a, b, c = row(), {**row(), "notice_id": "KSTARTUP:2"}, {**row(), "notice_id": "KSTARTUP:3"}
        existing = [{"notice_id": a["notice_id"], "review_status": "UNREVIEWED", "source_hash": a["source_hash"]},
                    {"notice_id": "KSTARTUP:2", "review_status": "VERIFIED", "source_hash": "old"},
                    {"notice_id": "KSTARTUP:9", "review_status": "VERIFIED", "source_hash": "x"}]
        p = SQ.plan([a, b, c], existing)
        self.assertEqual([r["notice_id"] for r in p["insert"]], ["KSTARTUP:3"])
        self.assertEqual([r["notice_id"] for r in p["replace"]], [a["notice_id"]])
        self.assertEqual(p["touch"][0]["notice_id"], "KSTARTUP:2")
        self.assertTrue(p["touch"][0]["stale_source"])  # 원문이 바뀌면 다시 보라고 표시
        self.assertNotIn("gold_conditions", p["touch"][0])  # 검수 내용은 건드리지 않는다
        self.assertEqual(p["only_in_table"], 1)

    def test_changed_only_skips_rows_already_written(self):
        a, b = row(), {**row(), "notice_id": "KSTARTUP:2"}
        written = SQ.plan([a, b], [])["insert"]
        have = [{"notice_id": r["notice_id"], "review_status": "UNREVIEWED", "source_hash": r["source_hash"],
                 "sync_sha": r["notice_meta"]["sync_sha"]} for r in written]
        moved = [{**a, "priority_rank": 7}, {**b, "title": "바뀐 제목"}]  # 순위만 밀린 행은 쓰지 않는다
        p = SQ.plan(moved, have, changed_only=True)
        self.assertEqual((p["same"], [r["notice_id"] for r in p["replace"]]), (1, ["KSTARTUP:2"]))
        self.assertEqual(len(SQ.plan(moved, have)["replace"]), 2)  # 매일 실행은 전부 다시 쓴다

    def test_manual_edit_clears_sync_mark(self):
        rec = SQ.plan([row()], [])["insert"][0]
        self.assertIn("sync_sha", rec["notice_meta"])
        again = RQ.to_db(RQ.from_db(rec))
        self.assertNotIn("sync_sha", {**again["notice_meta"], **again["payload"]})


if __name__ == "__main__":
    unittest.main()
