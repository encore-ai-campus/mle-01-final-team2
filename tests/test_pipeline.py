"""일일 데이터 파이프라인 시험: 마감 공고 분리·보관소 읽기·검증 규칙. 네트워크·실데이터 없이 임시 폴더만 쓴다.

실행: python -m unittest tests.test_pipeline -v
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import collect_kstartup_full as K
from tools.graphrag import cleaned
from tools.pipeline import archive as A
from tools.pipeline import daily as D


def notice(nid, is_open=True, end=None, kind="DATE_RANGE", source="KSTARTUP", **kw):
    return {"notice_id": nid, "source_system": source, "is_open": is_open, "application_end": end, "apply_status_kind": kind,
            "title": nid, **kw}


def chunk(nid, i=0):
    return {"chunk_id": f"{nid}#{i}", "notice_id": nid, "source_system": "KSTARTUP", "text": "본문 " * 10, "is_open": True}


def write(d: Path, notices, chunks):
    d.mkdir(parents=True, exist_ok=True)
    (d / "notices.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in notices), encoding="utf-8")
    (d / "chunks.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in chunks), encoding="utf-8")


def read(p: Path):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.snap, self.arch = self.tmp / "cleaned" / "20261201", self.tmp / "archive"

    def test_moves_closed_and_deadline_passed_keeps_open(self):
        write(self.snap, [notice("K:1"), notice("K:2", is_open=False), notice("K:3", end="2026-11-30"),
                          notice("B:4", is_open=False, source="BIZINFO", end=None, kind="UNPARSED"), notice("K:5", end=None, kind="UNPARSED")],
              [chunk("K:1"), chunk("K:2"), chunk("K:3"), chunk("B:4"), chunk("K:5")])
        s = A.split(self.snap, "2026-12-01", self.arch)
        self.assertEqual({r["notice_id"] for r in read(self.snap / "notices.jsonl")}, {"K:1", "K:5"})
        self.assertEqual({c["notice_id"] for c in read(self.snap / "chunks.jsonl")}, {"K:1", "K:5"})
        arch = {r["notice_id"]: r for r in read(self.arch / "notices.jsonl")}
        self.assertEqual(set(arch), {"K:2", "K:3", "B:4"})
        self.assertEqual(arch["K:3"]["closed_reason"], "DEADLINE_PASSED")
        self.assertEqual(arch["B:4"]["closed_reason"], "NOT_IN_CURRENT_API")
        self.assertTrue(all(r["is_open"] is False and r["period_status"] == "CLOSED" and r["archived_at"] == "2026-12-01" for r in arch.values()))
        self.assertEqual((s["open"], s["newly_archived"], s["archive_total"]), (2, 3, 3))
        self.assertTrue(all(c["is_open"] is False for c in read(self.arch / "chunks.jsonl")))

    def test_idempotent_keeps_first_archived_at_and_reopens(self):
        write(self.snap, [notice("K:1"), notice("K:2", is_open=False)], [chunk("K:1"), chunk("K:2")])
        A.split(self.snap, "2026-12-01", self.arch)
        s2 = A.split(self.snap, "2026-12-01", self.arch)  # 같은 입력을 다시: 결과가 같다
        self.assertEqual((s2["newly_archived"], s2["archive_total"]), (0, 1))
        nxt = self.tmp / "cleaned" / "20261205"
        write(nxt, [notice("K:2"), notice("K:6", is_open=False)], [chunk("K:2"), chunk("K:6")])  # K:2가 다시 열림
        s3 = A.split(nxt, "2026-12-05", self.arch)
        arch = {r["notice_id"]: r for r in read(self.arch / "notices.jsonl")}
        self.assertEqual(set(arch), {"K:6"})
        self.assertEqual(s3["reopened"], 1)
        self.assertEqual({c["notice_id"] for c in read(self.arch / "chunks.jsonl")}, {"K:6"})

    def test_update_keeps_first_archived_date(self):
        write(self.snap, [notice("K:2", is_open=False, title="옛 제목")], [chunk("K:2")])
        A.split(self.snap, "2026-12-01", self.arch)
        nxt = self.tmp / "cleaned" / "20261203"
        write(nxt, [notice("K:2", is_open=False, title="새 제목")], [chunk("K:2", 1)])
        A.split(nxt, "2026-12-03", self.arch)
        r = read(self.arch / "notices.jsonl")[0]
        self.assertEqual((r["title"], r["archived_at"]), ("새 제목", "2026-12-01"))
        self.assertEqual([c["chunk_id"] for c in read(self.arch / "chunks.jsonl")], ["K:2#1"])


class ArchiveReadTests(unittest.TestCase):
    def test_raw_rows_adds_archived_not_in_snapshot(self):
        tmp = Path(tempfile.mkdtemp())
        snap, arch = tmp / "20261201", tmp / "arch"
        write(snap, [notice("K:1")], [chunk("K:1")])
        write(arch, [notice("K:1", is_open=False), notice("K:9", is_open=True)], [])
        rows = {r["notice_id"]: r for r in cleaned.raw_rows(snap, arch)}
        self.assertTrue(rows["K:1"]["is_open"])  # 스냅숏이 이긴다
        self.assertFalse(rows["K:9"]["is_open"])  # 보관 공고는 언제나 마감

    def test_archived_chunk_window(self):
        rows = [{"notice_id": "a", "archived_at": "2026-11-01"}, {"notice_id": "b", "archived_at": "2026-06-01"}, {"notice_id": "c"}]
        self.assertEqual(cleaned._archived_chunk_ids(rows, "20261201", 90), {"a", "c"})


class ValidateTests(unittest.TestCase):
    def rep(self, **v):
        return {"validation": {"notice_count": 10, "open_by_source": {"BIZINFO": 100, "KSTARTUP": 50}, **v}}

    def test_passes_normal(self):
        self.assertEqual(D.check_cleaned(self.rep(), self.rep()), [])

    def test_blocks_duplicates_orphans_and_big_drop(self):
        bad = D.check_cleaned(self.rep(notice_id_duplicates=2, chunks_without_notice=1, open_by_source={"BIZINFO": 30, "KSTARTUP": 50}), self.rep())
        self.assertEqual(len(bad), 3)
        self.assertIn("BIZINFO", bad[-1])

    def test_small_sources_and_first_run_are_not_blocked(self):
        prev = self.rep(open_by_source={"BIZINFO": 100, "KSTARTUP": 10})
        self.assertEqual(D.check_cleaned(self.rep(open_by_source={"BIZINFO": 90, "KSTARTUP": 1}), prev), [])
        self.assertEqual(D.check_cleaned(self.rep(), None), [])


class HousekeepingTests(unittest.TestCase):
    def test_cleanup_keeps_recent_pinned_and_latest(self):
        root = Path(tempfile.mkdtemp())
        k = root / "kstartup/raw"
        for n in ("20261120_full", "20261121_full", "20261122_full", "20261123_full", "20261124", "00_manual_x"):
            (k / n).mkdir(parents=True)
        c = root / "cleaned"
        for n in ("20261120", "20261121", "20261122"):
            (c / n).mkdir(parents=True)
        (c / "LATEST").write_text("20261120", encoding="utf-8")
        out = D.cleanup(keep={"20261121"}, retain={"kstartup/raw": 2, "cleaned": 1}, root=root)
        self.assertEqual(sorted(p.name for p in k.iterdir()), ["00_manual_x", "20261123_full", "20261124"])
        self.assertEqual(sorted(p.name for p in c.iterdir() if p.is_dir()), ["20261120", "20261121", "20261122"])  # LATEST·keep 보호
        self.assertEqual(out, {"kstartup/raw": 3, "cleaned": 0})

    def test_attachment_dir_picks_most_print_body(self):
        root = Path(tempfile.mkdtemp())
        def mk(name, role, ok):
            (root / name).mkdir()
            (root / name / "manifest.json").write_text(json.dumps({"role": role, "all": False, "results": [{"status": "OK"}] * ok}), encoding="utf-8")
        mk("20261124_094715", "PRINT_BODY", 30)
        mk("20261124_101546", "PRINT_BODY", 1381)
        mk("20261124_110333", "ATTACHMENT", 3000)
        mk("manual_20261125", "PRINT_BODY", 5000)
        self.assertEqual(D.attachment_dir(root).name, "20261124_101546")


class CollectorTests(unittest.TestCase):
    def test_kstartup_since_rolls_365_days(self):
        self.assertEqual(K.default_since(datetime(2026, 12, 1, tzinfo=K.KST)), "2025-12-01")

    def test_kstartup_key_from_env(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"KSTARTUP_API_KEY": "abc"}):
            self.assertEqual(K.load_key(), "abc")


if __name__ == "__main__":
    unittest.main()
