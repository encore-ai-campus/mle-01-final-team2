"""30분 수집 보조 함수와 배포 스크립트(2026-12-16)."""
import re
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from tools.pipeline.daily import input_fingerprint, snapshot_name

ROOT = Path(__file__).resolve().parents[1]


class FingerprintTests(unittest.TestCase):
    def write(self, d: Path, biz, ks):
        (d / "p").mkdir(parents=True, exist_ok=True)
        (d / "k").mkdir(parents=True, exist_ok=True)
        (d / "p" / "notices.jsonl").write_text("".join(json.dumps(r) + "\n" for r in biz), encoding="utf-8")
        (d / "k" / "announcements_all.jsonl").write_text("".join(json.dumps(r) + "\n" for r in ks), encoding="utf-8")
        return input_fingerprint(d / "p" / "notices.jsonl", d / "k")

    def test_ignores_order_and_fetch_time_but_sees_content(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            a = self.write(t / "a", [{"notice_id": "B1", "content_hash": "x", "fetched_at": "1"}, {"notice_id": "B2", "content_hash": "y"}],
                           [{"pbanc_sn": 1}, {"pbanc_sn": 2}])
            b = self.write(t / "b", [{"notice_id": "B2", "content_hash": "y"}, {"notice_id": "B1", "content_hash": "x", "fetched_at": "2"}],
                           [{"pbanc_sn": 2}, {"pbanc_sn": 1}])
            c = self.write(t / "c", [{"notice_id": "B1", "content_hash": "z"}, {"notice_id": "B2", "content_hash": "y"}],
                           [{"pbanc_sn": 1}, {"pbanc_sn": 2}])
            self.assertEqual(a, b)
            self.assertNotEqual(a, c)


class SnapshotNameTests(unittest.TestCase):
    def test_first_of_day_then_time_suffix(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            now = datetime(2026, 12, 16, 10, 45)
            self.assertEqual(snapshot_name("2026-12-16", t, now), "20261216")
            (t / "20261216").mkdir()
            self.assertEqual(snapshot_name("2026-12-16", t, now), "20261216_1045")


class EngineDateTests(unittest.TestCase):
    def test_snapshot_today_accepts_time_suffix(self):
        from tools.graphrag import cleaned, engine

        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            with mock.patch.object(cleaned, "CLEANED", t):
                for name, want in (("20261216", "2026-12-16"), ("20261216_1045", "2026-12-16"), ("bad", "2026-11-24")):
                    (t / "LATEST").write_text(name, encoding="utf-8")
                    self.assertEqual(engine._snapshot_today(), want)


class ScriptTests(unittest.TestCase):
    def test_pipeline_sh_alerts_on_index_lag(self):
        """2026-12-16: 색인 단계만 실패하면 서비스는 계속 돈다. API를 새 데이터로 띄운 뒤 /health/index로 밀림을 알린다."""
        sh = (ROOT / "deploy/aws/pipeline.sh").read_text(encoding="utf-8")
        self.assertIn("/health/index", sh)
        ok = sh.index("새 데이터 ${NOW}로 서비스 중")
        self.assertLess(ok, sh.index('IDX="$(index_check)"'))
        self.assertIn("벡터 색인 밀림", sh)

    def test_pipeline_sh_installs_30min_and_skips_restart(self):
        sh = (ROOT / "deploy/aws/pipeline.sh").read_text(encoding="utf-8")
        self.assertIn("jiwongak-30min", sh)
        self.assertIn("-- --if-changed", sh)
        self.assertIn("jiwongak-daily", sh)
        self.assertIn('[ "$NOW" = "$PREV" ]', sh)

    def test_collects_every_six_hours_and_alert_waits_longer(self):
        """23:30 다음 수집은 11:30이다(05:30은 매일 실행으로 따로 센다). 알림 한도가 그보다 길어야 거짓 알림이 없다."""
        sh = (ROOT / "deploy/aws/pipeline.sh").read_text(encoding="utf-8")
        self.assertIn('LINE30="30 2,8,14 * * * ', sh)
        rules = (ROOT / "deploy/aws/grafana/alert-rules.json").read_text(encoding="utf-8")
        limit = int(re.search(r'collect_30min[^/]*/ (\d+)\)', rules)[1])
        self.assertGreater(limit, 12 * 3600 + 3600)

    def test_send_alerts_compares_date_prefix(self):
        sh = (ROOT / "deploy/aws/send_alerts.sh").read_text(encoding="utf-8")
        self.assertIn('"${latest:0:8}" != "$today"', sh)


if __name__ == "__main__":
    unittest.main()
