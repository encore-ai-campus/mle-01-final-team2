"""일일 파이프라인 끝에서 끝 시험: daily.main()을 바깥 단계(수집·도구 실행·Aura·Supabase·메일)를 모두 가짜로 바꿔 돌린다.

- 성공: data/cleaned/LATEST가 새 스냅숏으로 원자적으로(같은 폴더 임시 파일 → os.replace) 바뀐다
- 검증 실패: 어제 LATEST 그대로, 종료 코드 1, 알림
- 그래프 내보내기 실패: LATEST는 바뀌고 degraded(종료 코드 2), 실행 요약에 degraded_steps, 알림 훅 호출
- 예상 못 한 오류: 어제 LATEST로 되돌림, 종료 코드 1
- 수집 일시 실패: 종료 코드 75, --retry-pending이면 알림을 미룬다

네트워크(Neo4j·Supabase·AWS·수집 사이트)에는 닿지 않는다. 임시 폴더만 쓴다.
실행: python -m unittest tests.test_pipeline_daily_e2e -v
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.pipeline import archive as A
from tools.pipeline import daily as D

PREV, PREV_RAW, NEW_RAW, NEW = "20261203", "20261203_053000", "20261204_053000", "20261204"


def notice(nid, source="KSTARTUP", is_open=True):
    return {"notice_id": nid, "source_system": source, "is_open": is_open, "application_end": "2026-12-31",
            "apply_status_kind": "DATE_RANGE", "title": nid}


def write_snapshot(d: Path, ids, report_extra=None):
    d.mkdir(parents=True, exist_ok=True)
    ns = [notice(i) for i in ids]
    (d / "notices.jsonl").write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in ns), encoding="utf-8")
    (d / "chunks.jsonl").write_text("".join(json.dumps({"chunk_id": f"{i}#0", "notice_id": i, "source_system": "KSTARTUP",
                                                         "text": "본문", "is_open": True}, ensure_ascii=False) + "\n" for i in ids),
                                    encoding="utf-8")
    v = {"notice_count": len(ids), "chunk_count": len(ids), "open_by_source": {"KSTARTUP": len(ids)},
         "notices_by_source": {"KSTARTUP": len(ids)}, **(report_extra or {})}
    (d / "cleaning_report.json").write_text(json.dumps({"validation": v}), encoding="utf-8")


class DailyEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        data = self.tmp / "data"
        self.biz, self.ks, self.cleaned = data / "bizinfo", data / "kstartup", data / "cleaned"
        self.archive_dir = data / "archive" / "closed"
        # 어제 상태: 서비스 중인 스냅숏과 기업마당 원본
        write_snapshot(self.cleaned / PREV, [f"K:{i}" for i in range(30)])
        (self.cleaned / "LATEST").write_text(PREV, encoding="utf-8")
        (self.biz / "raw" / PREV_RAW).mkdir(parents=True)
        (self.biz / "raw" / PREV_RAW / "manifest.json").write_text(json.dumps({"complete": True}), encoding="utf-8")
        (self.biz / "raw" / "LATEST").write_text(PREV_RAW, encoding="utf-8")
        # 도구별 가짜 동작: 이름 → 종료 코드(또는 예외)
        self.rc: dict[str, object] = {}
        self.calls: list[str] = []
        self.report_extra: dict = {}
        self.bizinfo_complete = True
        self.alerts: list[tuple[str, str]] = []
        self.summaries: list[dict] = []
        self.runs: list = []
        runs = self.runs

        class Run(D.Run):
            def __init__(self, out):
                super().__init__(out)
                runs.append(self)

        real_split = A.split
        patches = [
            mock.patch.object(D, "DATA", data), mock.patch.object(D, "BIZ", self.biz), mock.patch.object(D, "KS", self.ks),
            mock.patch.object(D, "CLEANED", self.cleaned), mock.patch.object(D, "RUNS", data / "pipeline" / "runs"),
            mock.patch.object(D, "Run", Run), mock.patch("sys.stdout", new_callable=io.StringIO),  # 진행 출력은 감춘다
            mock.patch.object(D.subprocess, "run", side_effect=self.fake_run),
            mock.patch.object(D.archive, "split", side_effect=lambda snap, today: real_split(snap, today, self.archive_dir)),
            mock.patch.object(D, "aura_host", return_value="aura.invalid"),
            mock.patch.object(D, "push_summary", side_effect=lambda run, key, s: self.summaries.append(s)),
            mock.patch.object(D.notify, "send_alert", side_effect=lambda subj, body: self.alerts.append((subj, body)) or "sent"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        for r in self.runs:
            r.log.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- 가짜 하위 도구 ----------
    def fake_run(self, cmd, **kw):
        args = cmd[1:]
        name = args[1] if args[0] == "-m" else args[0]
        self.calls.append(name)
        self.last_cmd = list(cmd)
        rc = self.rc.get(name, 0)
        if isinstance(rc, BaseException):
            raise rc
        if rc == 0:
            self.side_effect(name)
        return subprocess.CompletedProcess(cmd, rc, "", "")

    def side_effect(self, name):
        if name == "tools/collect_bizinfo.py":
            d = self.biz / "raw" / NEW_RAW
            d.mkdir(parents=True, exist_ok=True)
            (d / "manifest.json").write_text(json.dumps({"complete": self.bizinfo_complete}), encoding="utf-8")
            (self.biz / "raw" / "LATEST").write_text(NEW_RAW, encoding="utf-8")
        elif name == "tools/collect_kstartup_full.py":
            d = self.ks / "raw" / f"{NEW}_full"
            d.mkdir(parents=True, exist_ok=True)
            (d / "manifest.json").write_text(json.dumps({"complete": True}), encoding="utf-8")
        elif name == "tools/preprocess_notices.py":
            out = self.last_cmd[self.last_cmd.index("--out-name") + 1] if "--out-name" in self.last_cmd else NEW
            write_snapshot(self.cleaned / out, [f"K:{i}" for i in range(32)], self.report_extra)

    def latest(self) -> str:
        return (self.cleaned / "LATEST").read_text(encoding="utf-8").strip()

    def main(self, *extra) -> int:
        return D.main(["--skip-attachments", "--no-embed", *extra])

    def report(self) -> dict:
        return json.loads((self.runs[-1].out / "report.json").read_text(encoding="utf-8"))

    # ---------- 시험 ----------
    def test_success_swaps_latest_atomically(self):
        with mock.patch.object(D.os, "replace", wraps=os.replace) as rep:
            rc = self.main()
        self.assertEqual(rc, D.EXIT_OK)
        self.assertEqual(self.latest(), NEW)
        self.assertIn(self.cleaned / "LATEST", [Path(c.args[1]) for c in rep.call_args_list])
        src = [Path(c.args[0]) for c in rep.call_args_list if Path(c.args[1]) == self.cleaned / "LATEST"][0]
        self.assertEqual(src.parent, self.cleaned)  # 같은 폴더의 임시 파일에서 바꿔 끼운다
        self.assertEqual([p.name for p in self.cleaned.iterdir() if p.name.endswith(".tmp")], [])
        self.assertEqual(self.alerts, [])
        r = self.report()
        self.assertEqual((r["status"], r["degraded_steps"]), ("ok", []))
        self.assertEqual(self.summaries[-1]["degraded_steps"], [])
        self.assertIn("tools/sync_graph_neo4j.py", self.calls)
        self.assertIn("tools/record_ingest_runs.py", self.calls)

    def test_smes24_runs_once_a_day_and_failure_does_not_stop(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        self.assertNotIn("tools/smes24_auto.py", self.calls)  # 기본은 꺼짐
        self.rc["tools/smes24_auto.py"] = 1
        with mock.patch.dict(D.os.environ, {"SMES24_ENABLED": "1", "SMES24_API_KEY": "x"}):
            self.assertEqual(self.main("--if-changed", "--no-load"), D.EXIT_OK)
            self.assertNotIn("tools/smes24_auto.py", self.calls)
            self.assertEqual(self.main(), D.EXIT_OK)
        self.assertLess(self.calls.index("tools/smes24_auto.py"), len(self.calls) - 1 - self.calls[::-1].index("tools/preprocess_notices.py"))
        self.assertEqual((self.report()["status"], self.alerts), ("warn", []))

    def test_guard_scan_is_off_by_default_and_failure_does_not_stop(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        self.assertNotIn("tools/scan_notice_orders.py", self.calls)
        self.rc["tools/scan_notice_orders.py"] = 1
        with mock.patch.dict(D.os.environ, {"GUARD_SCAN_ENABLED": "1"}):
            self.assertEqual(self.main(), D.EXIT_OK)
        self.assertIn("tools/scan_notice_orders.py", self.calls)
        self.assertEqual((self.report()["status"], self.alerts), ("warn", []))

    def test_validation_failure_keeps_yesterday(self):
        self.report_extra = {"notice_id_duplicates": 2}
        rc = self.main()
        self.assertEqual(rc, D.EXIT_FAIL)
        self.assertEqual(self.latest(), PREV)
        self.assertNotIn("tools/graphrag/build.py", self.calls)
        self.assertEqual(self.report()["status"], "fail")
        self.assertFalse(self.report()["transient"])  # 검증 실패는 다시 돌리지 않는다
        self.assertEqual(len(self.alerts), 1)

    def mass_close(self, seen) -> int:
        """어제 모집 중이던 기업마당 공고 40개(마감일 없음)가 오늘 목록에서 모두 빠지고 5개만 남았다."""
        rows = [{**notice(f"BIZINFO:P{i}", source="BIZINFO"), "application_end": None} for i in range(45)]
        prev = self.cleaned / PREV
        with (prev / "notices.jsonl").open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        rep = json.loads((prev / "cleaning_report.json").read_text(encoding="utf-8"))
        rep["validation"]["open_by_source"]["BIZINFO"] = 45
        (prev / "cleaning_report.json").write_text(json.dumps(rep), encoding="utf-8")
        self.report_extra = {"open_by_source": {"KSTARTUP": 32, "BIZINFO": 5}}
        with mock.patch.object(D.closed_check, "confirm", return_value={"closed": 0, "retry": False, **seen}) as c:
            rc = self.main()
        self.assertEqual(len(c.call_args.args[0]), 45)
        return rc

    def test_mass_close_confirmed_on_the_site_goes_through(self):
        self.assertEqual(self.mass_close({"closed": 40}), D.EXIT_OK)
        self.assertEqual(self.latest(), NEW)

    def test_mass_close_not_confirmed_keeps_yesterday(self):
        self.assertEqual(self.mass_close({}), D.EXIT_FAIL)
        self.assertEqual(self.latest(), PREV)

    def test_mass_close_with_site_down_is_tried_again(self):
        self.assertEqual(self.mass_close({"retry": True}), D.EXIT_TRANSIENT)
        self.assertEqual(self.latest(), PREV)

    def test_failed_run_still_cleans_old_snapshots(self):
        for h in range(10, 18):  # 앞서 실패한 실행이 남긴 스냅숏
            write_snapshot(self.cleaned / f"20261203_{h}00", ["K:0"])
        self.report_extra = {"chunk_id_duplicates": 1}
        self.assertEqual(self.main("--cleanup"), 1)
        left = sorted(p.name for p in self.cleaned.iterdir() if p.is_dir())
        self.assertIn(PREV, left)  # 서비스 중인 스냅숏은 남긴다
        self.assertLessEqual(len(left), D.RETAIN["cleaned"] + 1)
        self.assertEqual((self.cleaned / "LATEST").read_text(encoding="utf-8"), PREV)

    def test_graph_failure_is_degraded_and_alerts(self):
        self.rc["tools/graphrag/build.py"] = 1
        rc = self.main()
        self.assertEqual(rc, D.EXIT_DEGRADED)
        self.assertEqual(self.latest(), NEW)  # 새 공고는 서비스한다(이유는 daily.py 머리말)
        r = self.report()
        self.assertEqual(r["status"], "degraded")
        self.assertEqual(r["degraded_steps"], ["graph_export", "aura_sync"])  # 그래프가 없으니 Aura도 못 씀
        self.assertNotIn("tools/sync_graph_neo4j.py", self.calls)
        self.assertEqual(self.summaries[-1]["status"], "degraded")
        self.assertEqual(self.summaries[-1]["degraded_steps"], ["graph_export", "aura_sync"])
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("degraded", self.alerts[0][0])
        self.assertIn("graph_export", self.alerts[0][1])

    def test_supabase_failure_is_degraded(self):
        self.rc["tools/sync_review_queue_supabase.py"] = 1
        self.assertEqual(self.main(), D.EXIT_DEGRADED)
        self.assertEqual(self.report()["degraded_steps"], ["review_queue_supabase"])
        self.assertEqual(len(self.alerts), 1)

    def test_unexpected_exception_restores_yesterday(self):
        self.rc["tools/graphrag/build.py"] = RuntimeError("boom")  # LATEST를 바꾼 뒤 터진다
        rc = self.main()
        self.assertEqual(rc, D.EXIT_FAIL)
        self.assertEqual(self.latest(), PREV)
        self.assertEqual(self.report()["status"], "fail")
        self.assertEqual(len(self.alerts), 1)

    def test_transient_collect_failure_defers_alert_when_retry_pending(self):
        self.rc["tools/collect_bizinfo.py"] = 1
        self.assertEqual(self.main("--retry-pending"), D.EXIT_TRANSIENT)
        self.assertEqual(self.latest(), PREV)
        self.assertEqual((self.biz / "raw" / "LATEST").read_text(encoding="utf-8"), PREV_RAW)
        self.assertEqual(self.alerts, [])  # pipeline.sh가 다시 돌린 결과로 알린다
        self.assertEqual(self.main(), D.EXIT_TRANSIENT)  # 마지막 시도
        self.assertEqual(len(self.alerts), 1)

    def test_incomplete_collect_restores_raw_latest(self):
        self.bizinfo_complete = False
        self.assertEqual(self.main("--retry-pending"), D.EXIT_TRANSIENT)
        self.assertEqual((self.biz / "raw" / "LATEST").read_text(encoding="utf-8"), PREV_RAW)
        self.assertNotIn("tools/parse_bizinfo.py", self.calls)


class WriteLatestTests(unittest.TestCase):
    def test_replaces_without_leftover(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "LATEST").write_text("old", encoding="utf-8")
        D.write_latest(d / "LATEST", "new")
        self.assertEqual((d / "LATEST").read_text(encoding="utf-8"), "new")
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["LATEST"])


class NotifyTests(unittest.TestCase):
    def test_skip_without_settings(self):
        from tools.pipeline import notify

        self.assertEqual(notify.send_alert("s", "b", env={}), "skip")
        self.assertEqual(notify.send_alert("s", "b", env={"PIPELINE_ALERT_TO": "a@example.com"}), "skip")  # 보내는 주소 없음
        self.assertEqual(notify.recipients({"PIPELINE_ALERT_TO": " a@example.com, ,b@example.com "}),
                         ["a@example.com", "b@example.com"])

    def test_send_uses_ses_and_swallows_errors(self):
        from tools.pipeline import notify

        client = mock.MagicMock()
        fake_boto3 = mock.MagicMock(client=mock.MagicMock(return_value=client))
        env = {"PIPELINE_ALERT_TO": "a@example.com", "ALERT_EMAIL_FROM": "alerts@example.com"}
        with mock.patch.dict(sys.modules, {"boto3": fake_boto3}):
            self.assertEqual(notify.send_alert("제목", "본문", env=env), "sent")
            kw = client.send_email.call_args.kwargs
            self.assertEqual(kw["Destination"], {"ToAddresses": ["a@example.com"]})
            client.send_email.side_effect = RuntimeError("x")
            self.assertEqual(notify.send_alert("제목", "본문", env=env), "error:RuntimeError")


if __name__ == "__main__":
    unittest.main()


class ThirtyMinuteTests(DailyEndToEndTests):
    """30분 수집(2026-12-16): 원본이 같으면 정리·적재 없이 끝내고, 같은 날 두 번째 스냅숏은 YYYYMMDD_HHMM."""

    def test_if_changed_skips_when_inputs_same(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        first = self.latest()
        self.calls.clear()
        self.assertEqual(self.main("--if-changed"), D.EXIT_OK)
        self.assertEqual(self.latest(), first)
        self.assertNotIn("tools/preprocess_notices.py", self.calls)
        self.assertTrue(self.report().get("no_change"))

    def test_same_day_second_snapshot_gets_time_suffix(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        self.assertEqual(self.main(), D.EXIT_OK)
        self.assertRegex(self.latest(), rf"^{NEW}_\d{{4}}$")
        self.assertTrue((self.cleaned / NEW / "notices.jsonl").exists())  # 앞 스냅숏은 덮어쓰지 않는다

    def test_if_changed_runs_when_kstartup_changes(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        first = self.latest()
        kfile = self.ks / "raw" / f"{NEW}_full" / "announcements_all.jsonl"
        kfile.write_text('{"pbanc_sn": 1}\n', encoding="utf-8")
        self.assertEqual(self.main("--if-changed"), D.EXIT_OK)
        self.assertNotEqual(self.latest(), first)

    # ---------- 적재만 다시 시도(2026-12-22) ----------
    def pending(self) -> dict | None:
        p = D.pending_path()
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def retry(self) -> int:
        self.calls.clear()
        self.alerts.clear()
        return self.main("--if-changed")

    def test_only_failed_load_is_retried_then_cleared(self):
        self.rc["tools/sync_graph_neo4j.py"] = 1
        self.assertEqual(self.main(), D.EXIT_DEGRADED)
        snap = self.latest()
        self.assertEqual((self.pending()["steps"], self.pending()["attempts"]), (["aura_sync"], 0))
        self.rc.clear()
        self.assertEqual(self.retry(), D.EXIT_OK)
        self.assertIn("tools/sync_graph_neo4j.py", self.calls)
        for other in ("tools/preprocess_notices.py", "tools/graphrag/build.py", "tools/sync_review_queue_supabase.py",
                      "tools/record_ingest_runs.py"):
            self.assertNotIn(other, self.calls)
        self.assertEqual(self.latest(), snap)
        self.assertIsNone(self.pending())
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("복구", self.alerts[0][0])
        self.assertEqual(self.retry(), D.EXIT_OK)
        self.assertNotIn("tools/sync_graph_neo4j.py", self.calls)
        self.assertEqual(self.alerts, [])

    def test_dependent_step_runs_after_failed_parent(self):
        self.rc["tools/graphrag/build.py"] = 1
        self.assertEqual(self.main(), D.EXIT_DEGRADED)
        self.assertEqual((self.pending()["steps"], self.pending()["blocked"]), (["graph_export", "aura_sync"], []))
        self.rc = {"tools/requirement_review_queue.py": 0}
        self.assertEqual(self.retry(), D.EXIT_OK)
        self.assertLess(self.calls.index("tools/graphrag/build.py"), self.calls.index("tools/sync_graph_neo4j.py"))

    def test_retry_is_capped_and_alerts_once(self):
        self.rc["tools/sync_review_queue_supabase.py"] = 1
        self.assertEqual(self.main(), D.EXIT_DEGRADED)
        alerts = []
        for _ in range(D.MAX_LOAD_RETRIES):
            self.assertEqual(self.retry(), D.EXIT_DEGRADED)
            self.assertIn("tools/sync_review_queue_supabase.py", self.calls)
            alerts += self.alerts
        self.assertEqual(len(alerts), 1)
        self.assertEqual(self.retry(), D.EXIT_OK)
        self.assertNotIn("tools/sync_review_queue_supabase.py", self.calls)
        self.assertEqual(self.pending()["steps"], ["review_queue_supabase"])  # 지표에는 계속 남는다

    def test_aura_delete_cap_is_never_retried(self):
        self.rc["tools/sync_graph_neo4j.py"] = D.AURA_SAFETY_STOP
        self.assertEqual(self.main(), D.EXIT_DEGRADED)
        self.assertEqual((self.pending()["steps"], self.pending()["blocked"]), ([], ["aura_sync"]))
        self.assertEqual(self.retry(), D.EXIT_OK)
        self.assertNotIn("tools/sync_graph_neo4j.py", self.calls)

    def test_missing_neo4j_setting_is_blocked(self):
        with mock.patch.object(D, "aura_host", return_value=None):
            self.assertEqual(self.main(), D.EXIT_DEGRADED)
        self.assertEqual((self.pending()["steps"], self.pending()["blocked"]), ([], ["aura_sync"]))

    def test_vector_retry_asks_for_api_reload(self):
        env = {"SUPABASE_URL": "https://db.invalid", "SUPABASE_SECRET_KEY": "test"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.main(), D.EXIT_OK)
            D.save_pending(self.latest(), "r", ["vector_push"], [])
            self.assertEqual(self.retry(), D.EXIT_RELOAD)
        self.assertIn("agent.rag.vector_store", self.calls)
        self.assertIsNone(self.pending())

    def test_old_pending_is_ignored(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        D.pending_path().write_text(json.dumps({"snapshot": "20200101", "steps": ["aura_sync"]}), encoding="utf-8")
        self.assertEqual(self.retry(), D.EXIT_OK)
        self.assertNotIn("tools/sync_graph_neo4j.py", self.calls)

    def test_broken_pending_never_retries_and_alerts_once(self):
        """횟수·막힌 단계를 알 수 없으니 자동으로 적재하지 않는다(재시도 상한·Aura 삭제 안전장치가 풀리지 않게)."""
        self.assertEqual(self.main(), D.EXIT_OK)
        snap = self.latest()
        for text in ("", "{", "[]", "null", '{"snapshot": "' + snap + '", "steps": ["aura_sync"], "attempts": "x"}',
                     '{"snapshot": "' + snap + '", "steps": "aura_sync", "attempts": 0}',
                     '{"snapshot": "' + snap + '", "steps": ["aura_sync"]}'):
            with self.subTest(text=text):
                D.pending_path().write_text(text, encoding="utf-8")
                self.assertEqual(self.retry(), D.EXIT_OK)
                self.assertNotIn("tools/sync_graph_neo4j.py", self.calls)
                self.assertEqual(len(self.alerts), 1)
                self.assertEqual(self.pending()["steps"], [])
                self.assertIn("aura_sync", self.pending()["blocked"])  # 지표에 남아 사람이 본다
                self.assertEqual(self.retry(), D.EXIT_OK)
                self.assertNotIn("tools/sync_graph_neo4j.py", self.calls)
                self.assertEqual(self.alerts, [])

    def test_broken_last_inputs_does_not_stop_the_run(self):
        """2026-12-22 검토: 빈 last_inputs.json이면 수집 전에 죽고 알림·보고서도 없었다."""
        for text in ("", '{"finger', "[]", "null"):
            for args in (("--if-changed",), ()):
                with self.subTest(text=text, args=args):
                    D.last_inputs_path().parent.mkdir(parents=True, exist_ok=True)
                    D.last_inputs_path().write_text(text, encoding="utf-8")
                    self.calls.clear()
                    self.assertEqual(self.main(*args), D.EXIT_OK)
                    self.assertIn("tools/collect_bizinfo.py", self.calls)
                    self.assertIn("tools/preprocess_notices.py", self.calls)
                    self.assertIn("last_inputs", [s["step"] for s in self.report()["steps"] if s["status"] == "warn"])
                    self.assertTrue(json.loads(D.last_inputs_path().read_text(encoding="utf-8"))["fingerprint"])
        self.assertEqual(self.retry(), D.EXIT_OK)
        self.assertTrue(self.report()["no_change"])  # 다시 정상으로 돌아왔다

    def test_broken_failed_count_still_alerts(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        D.last_inputs_path().write_text('{"fingerprint": "old", "failed": "x"}', encoding="utf-8")
        self.rc["tools/graphrag/build.py"] = RuntimeError("boom")
        self.assertEqual(self.main(), D.EXIT_FAIL)
        self.assertEqual(len(self.alerts), 1)

    def test_repeated_30min_failure_mails_once_with_help(self):
        self.report_extra = {"notice_id_duplicates": 2}
        status = D.DATA / "pipeline" / "status"
        status.mkdir(parents=True, exist_ok=True)
        for before, mails in ((0, 0), (1, 1), (2, 1), (60, 1)):  # 앞 실행까지의 연속 실패 수(record_task가 남긴다)
            (status / "collect_30min.fails").write_text(f"{before}\n", encoding="utf-8")
            self.assertEqual(self.main("--if-changed"), D.EXIT_FAIL)
            self.assertEqual(len(self.alerts), mails, before)
        self.assertIn("할 일:", self.alerts[0][1])
        self.main()  # 매일 실행은 하루 한 번 다시 알린다
        self.assertEqual(len(self.alerts), 2)

    def test_review_queue_is_fully_rewritten_only_on_monday(self):
        for day, name, args, full in ((4, "월", (), True), (5, "화", (), False), (4, "월", ("--if-changed",), False)):
            with mock.patch.object(D, "datetime", wraps=D.datetime) as dt:
                dt.now.return_value = D.datetime(2027, 1, day, 5, 30, tzinfo=D.KST)
                self.assertEqual(D.full_sync_day(mock.Mock(if_changed=bool(args))), full, name)

    def test_failure_help(self):
        self.assertIn("디스크", D.failure_help("validate 실패(rc=1)", "OSError: [Errno 28] No space left on device"))
        self.assertIn("사이트", D.failure_help("collect_bizinfo 실패(rc=1)", ""))
        self.assertIn("KeyError: '1'", D.failure_help("validate 실패(rc=1)", "Traceback\nKeyError: '1'\n[00:00:00] 끝"))

    def test_state_files_are_replaced_atomically(self):
        with mock.patch.object(D.os, "replace", wraps=os.replace) as rep:
            self.rc["tools/sync_graph_neo4j.py"] = 1
            self.main()
        targets = [Path(c.args[1]) for c in rep.call_args_list]
        self.assertIn(D.last_inputs_path(), targets)
        self.assertIn(D.pending_path(), targets)

    def test_killed_during_load_leaves_every_step_pending(self):
        self.rc["tools/graphrag/build.py"] = SystemExit(137)  # except Exception을 지나쳐 곧바로 끝난다
        with self.assertRaises(SystemExit):
            self.main()
        self.assertEqual(self.latest(), NEW)
        self.assertEqual(self.pending()["steps"], list(D.LOAD_STEPS))
        self.rc.clear()
        self.retry()
        self.assertIn("tools/sync_graph_neo4j.py", self.calls)
        self.assertNotIn("tools/preprocess_notices.py", self.calls)
        self.assertIsNone(self.pending())

    def test_no_load_never_retries(self):
        self.rc["tools/sync_graph_neo4j.py"] = 1
        self.main()
        self.calls.clear()
        self.main("--if-changed", "--no-load")
        self.assertNotIn("tools/sync_graph_neo4j.py", self.calls)

    def test_failure_after_swap_restores_fingerprint_up_to_cap(self):
        self.assertEqual(self.main(), D.EXIT_OK)
        kfile = self.ks / "raw" / f"{NEW}_full" / "announcements_all.jsonl"
        kfile.write_text('{"pbanc_sn": 1}\n', encoding="utf-8")
        self.rc["tools/graphrag/build.py"] = RuntimeError("boom")
        tried = 0
        for _ in range(D.MAX_LOAD_RETRIES + 3):
            self.calls.clear()
            self.main("--if-changed")
            tried += "tools/preprocess_notices.py" in self.calls
        self.assertEqual(tried, D.MAX_LOAD_RETRIES + 1)
        self.assertEqual(self.latest(), NEW)
