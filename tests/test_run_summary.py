"""파이프라인·알림 실행 요약(tools/pipeline/run_summary.py, send_alerts.record_summary) 시험. 네트워크 없이 돈다.

실행: python -m unittest tests.test_run_summary -v
"""
import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.pipeline import run_summary as R  # noqa: E402

PLAN_OVER = {"diff": {"nodes_new": 148, "edges_new": 323, "delete_nodes": {"Condition": 194, "Requirement": 59},
                      "delete_edges": {}, "detached_edges": 539}}


class Db:
    """ingest_runs 한 표만 흉내 낸다. started_at은 ISO 문자열 비교."""

    def __init__(self, rows):
        self.rows = rows

    def select(self, table, columns="*", filters=None, **_):
        op, _, val = filters["started_at"].partition(".")
        assert table == "ingest_runs" and op == "gte"
        return [dict(r) for r in self.rows if r["started_at"] >= val]

    def update(self, table, filters, values, returning=True):
        rid = filters["id"].partition(".")[2]
        for r in self.rows:
            if r["id"] == rid:
                r.update(values)
        return []


class SummaryTest(unittest.TestCase):
    def test_aura_over_cap_is_reported(self):
        a = R.aura_summary({"step": "aura_sync", "status": "warn", "rc": 3}, PLAN_OVER, 500)
        self.assertEqual(a["delete_total"], 194 + 59 + 539)
        self.assertTrue(a["over_cap"])
        self.assertFalse(a["applied"])

    def test_pipeline_summary_picks_step_counts(self):
        steps = [{"step": "validate", "status": "ok", "notices": 5016, "open": {"BIZINFO": 1168}},
                 {"step": "archive_closed", "status": "ok", "newly_archived": 16, "archive_total": 4052},
                 {"step": "dense_index_summary", "status": "ok", "embedded_now": 439},
                 {"step": "aura_sync", "status": "ok", "rc": 0}]
        s = R.pipeline_summary(steps, "ok", "20261203", "20261204", {"diff": {"delete_nodes": {"Condition": 3},
                                                                                "detached_edges": 2}}, 500)
        self.assertEqual((s["notices"], s["newly_archived"], s["embedded_now"]), (5016, 16, 439))
        self.assertEqual(s["aura"]["delete_total"], 5)
        self.assertTrue(s["aura"]["applied"])
        self.assertEqual(s["warn_steps"], [])

    def test_attach_merges_into_rows_since(self):
        db = Db([{"id": "1", "started_at": "2026-12-03T20:30:05+00:00", "steps": {"run_id": "r1"}},
                 {"id": "2", "started_at": "2026-12-02T20:30:05+00:00", "steps": {"run_id": "r0"}}])
        n = R.attach(db, "pipeline", {"status": "ok"}, "2026-12-03T20:30:00+00:00")
        self.assertEqual(n, 1)
        self.assertEqual(db.rows[0]["steps"], {"run_id": "r1", "pipeline": {"status": "ok"}})  # run_id 그대로
        self.assertEqual(db.rows[1]["steps"], {"run_id": "r0"})


class AlertsSummaryTest(unittest.TestCase):
    def test_record_summary_attaches_to_today_kst(self):
        from tools import send_alerts

        db = Db([{"id": "1", "started_at": "2026-12-03T20:30:05+00:00", "steps": {}},   # 12-04 05:30 KST
                 {"id": "2", "started_at": "2026-12-03T14:00:00+00:00", "steps": {}}])  # 12-03 23:00 KST
        buf = io.StringIO()
        with redirect_stdout(buf):
            send_alerts.record_summary(db, {"users": 0, "DEADLINE": 0, "NEW_NOTICE": 0},
                                       datetime(2026, 12, 4, 0, 0, 1, tzinfo=timezone.utc))
        self.assertEqual(db.rows[0]["steps"]["alerts"]["users"], 0)
        self.assertNotIn("alerts", db.rows[1]["steps"])
        self.assertIn('"recorded_rows": 1', buf.getvalue())
        self.assertTrue(buf.getvalue().startswith("요약 "))

    def test_record_failure_does_not_raise(self):
        from tools import send_alerts

        class Bad:
            def select(self, *a, **k):
                raise RuntimeError("down")

        buf = io.StringIO()
        with redirect_stdout(buf):
            send_alerts.record_summary(Bad(), {"users": 1}, datetime(2026, 12, 4, tzinfo=timezone.utc))
        self.assertIn("record_error", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
