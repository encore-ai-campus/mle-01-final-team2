"""마감 보관소 학습·평가 나누기(tools/build_archive_split.py) 시험. 파일 없이 돈다.

실행: python -m unittest tests.test_build_archive_split -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import build_archive_split as B  # noqa: E402


def row(nid, end, src="KSTARTUP", group=None):
    return {"notice_id": nid, "application_end": end, "source_system": src, "related_group_id": group}


ROWS = [row("KSTARTUP:1", "2025-01-10"), row("KSTARTUP:2", "2025-06-01"), row("KSTARTUP:3", "2025-09-01", group="G"),
        row("KSTARTUP:4", "2025-12-20", group="G"), row("BIZINFO:PBLN_5", "2025-11-01", src="BIZINFO"),
        row("KSTARTUP:6", None)]


class SplitTest(unittest.TestCase):
    def test_latest_groups_to_eval_and_group_kept_together(self):
        r = B.split(ROWS, set(), eval_ratio=0.25)  # 묶음 4개(1·2·G·5) 중 1개 → 가장 늦은 G
        self.assertEqual({x["notice_id"] for x in r["eval"]}, {"KSTARTUP:3", "KSTARTUP:4"})
        self.assertEqual(r["eval_cutoff"], "2025-12-20")
        self.assertEqual(r["undated"], 1)
        self.assertEqual(len(r["train"]), 3)

    def test_used_before_never_in_eval(self):
        r = B.split(ROWS, {"KSTARTUP:4"}, eval_ratio=0.25)
        self.assertEqual([x["notice_id"] for x in r["eval"]], ["KSTARTUP:3"])
        self.assertTrue(next(x for x in r["train"] if x["notice_id"] == "KSTARTUP:4")["used_before"])
        self.assertEqual(r["used_moved_to_train"], 1)

    def test_sources_filter_and_bad_ratio(self):
        r = B.split(ROWS, set(), eval_ratio=0.5, sources=("BIZINFO",))
        self.assertEqual([x["notice_id"] for x in r["train"] + r["eval"]], ["BIZINFO:PBLN_5"])
        with self.assertRaises(ValueError):
            B.split(ROWS, set(), eval_ratio=1)

    def test_used_ids_scans_text(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "goldsets").mkdir()
            (Path(d) / "goldsets" / "a.jsonl").write_text('{"notice_id": "KSTARTUP:175512"} BIZINFO:PBLN_000000000126464', encoding="utf-8")
            (Path(d) / "goldsets" / "b.bin").write_text("KSTARTUP:9", encoding="utf-8")
            self.assertEqual(B.used_ids(Path(d)), {"KSTARTUP:175512", "BIZINFO:PBLN_000000000126464"})


if __name__ == "__main__":
    unittest.main()
