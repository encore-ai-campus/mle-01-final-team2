"""마감 공고 양식 원본 지우기(tools/prune_form_files.py). 임시 폴더로만 돈다.

실행: python -m unittest tools.test_prune_form_files -v
"""
import json
import tempfile
import unittest
from pathlib import Path

from tools.prune_form_files import closed_notices, prune


class PruneTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.files, self.md = self.d / "files", self.d / "md"
        (self.files).mkdir()
        (self.md / "run").mkdir(parents=True)
        for n in ("1_0_a.hwp", "2_0_b.hwp", "3_0_c.pdf"):
            (self.files / n).write_bytes(b"x" * 10)
        (self.md / "run" / "1_0_a.hwp.md").write_text("md", encoding="utf-8")
        (self.d / "outside.hwp").write_bytes(b"x")
        self.rows = [{"notice_id": "B:1", "saved_as": "1_0_a.hwp"}, {"notice_id": "B:2", "saved_as": "2_0_b.hwp"},
                     {"notice_id": "B:3", "saved_as": "3_0_c.pdf"}, {"notice_id": "B:1", "saved_as": "../outside.hwp"}]

    def test_preview_then_apply(self):
        kw = dict(today="2026-12-08", rows=self.rows, closed={"B:1", "B:3"}, fdir=self.files, md_root=self.md)
        r = prune(**kw)
        self.assertEqual((r["files"], r["removed"], r["closed_notices_with_forms"]), (3, 0, 2))
        self.assertTrue((self.files / "1_0_a.hwp").exists())  # 미리보기는 지우지 않는다
        r = prune(apply=True, **kw)
        self.assertEqual(r["removed"], 3)
        self.assertEqual(sorted(p.name for p in self.files.iterdir()), ["2_0_b.hwp"])  # 모집 중 공고는 남긴다
        self.assertFalse((self.md / "run" / "1_0_a.hwp.md").exists())
        self.assertTrue((self.d / "outside.hwp").exists())  # 양식 폴더 밖은 건드리지 않는다

    def test_closed_notices(self):
        arch, snap = self.d / "arch", self.d / "snap"
        arch.mkdir()
        snap.mkdir()
        (arch / "notices.jsonl").write_text(json.dumps({"notice_id": "B:9"}) + "\n" + json.dumps({"notice_id": "B:5"}) + "\n", encoding="utf-8")
        rows = [{"notice_id": "B:4", "is_open": True, "apply_status_kind": "DATE_RANGE", "application_end": "2026-12-01"},
                {"notice_id": "B:5", "is_open": True, "apply_status_kind": "DATE_RANGE", "application_end": "2026-12-31"},
                {"notice_id": "B:6", "is_open": True, "apply_status_kind": "UNTIL_BUDGET_EXHAUSTED", "application_end": None}]
        (snap / "notices.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        # 마감일 지남(B:4)·보관소(B:9)는 마감, 보관소에 있어도 오늘 모집 중(B:5, 다시 열림)이면 지우지 않는다
        self.assertEqual(closed_notices("2026-12-08", archive=arch, snapshot=snap), {"B:4", "B:9"})


class DailyFormsTests(unittest.TestCase):
    """매일 파이프라인의 양식 단계: 분류 → 새 양식만 받기(처음엔 새 폴더, 다음부터 이어받기) → 항목 뽑기."""

    class FakeRun:
        def __init__(self, fail=()):
            self.calls, self.fail = [], set(fail)

        def sh(self, name, args, timeout=0, fatal=True, transient=False):
            self.calls.append((name, args))
            return None if name in self.fail else object()

    def setUp(self):
        from unittest import mock

        from tools.pipeline import daily
        self.daily, self.d = daily, Path(tempfile.mkdtemp())
        self.files = self.d / "files" / "forms"
        (self.d / "forms" / "20261208").mkdir(parents=True)
        (self.d / "forms" / "20261208" / "form_candidates.jsonl").write_text("{}\n", encoding="utf-8")
        self.p = [mock.patch.object(daily, "BIZ", self.d), mock.patch.object(daily, "FORM_FILES", self.files)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_first_then_resume(self):
        r = self.FakeRun()
        self.daily.update_forms(r, "20261208")
        self.assertEqual([c[0] for c in r.calls], ["forms_classify", "forms_download", "forms_extract"])
        self.assertIn("--out-dir", r.calls[1][1])
        self.files.mkdir(parents=True)
        (self.files / "manifest.json").write_text("{}", encoding="utf-8")
        r = self.FakeRun()
        self.daily.update_forms(r, "20261208")
        self.assertIn("--resume", r.calls[1][1])
        self.assertEqual(r.calls[2][1][-2:], ["--run", "20261208"])

    def test_stops_on_failure(self):
        r = self.FakeRun(fail={"forms_download"})
        self.daily.update_forms(r, "20261208")
        self.assertEqual([c[0] for c in r.calls], ["forms_classify", "forms_download"])  # 받기 실패면 어제 항목 목록을 그대로 둔다


class FormsPathTests(unittest.TestCase):
    def test_falls_back_to_latest_done(self):
        from unittest import mock

        from api.services import application_draft as ad
        d = Path(tempfile.mkdtemp())
        (d / "data" / "bizinfo" / "raw").mkdir(parents=True)
        (d / "data" / "bizinfo" / "raw" / "LATEST").write_text("20261208", encoding="utf-8")
        for run in ("20261201", "20261207"):
            (d / "data" / "bizinfo" / "forms" / run).mkdir(parents=True)
            (d / "data" / "bizinfo" / "forms" / run / "form_fields.jsonl").write_text("", encoding="utf-8")
        with mock.patch.object(ad, "REPO", d), mock.patch.dict("os.environ", {"APP_FORMS_PATH": ""}):
            self.assertEqual(ad.default_forms_path().parent.name, "20261207")  # 오늘(1208) 양식 단계가 실패한 날
            (d / "data" / "bizinfo" / "forms" / "20261208").mkdir()
            (d / "data" / "bizinfo" / "forms" / "20261208" / "form_fields.jsonl").write_text("", encoding="utf-8")
            self.assertEqual(ad.default_forms_path().parent.name, "20261208")


if __name__ == "__main__":
    unittest.main()
