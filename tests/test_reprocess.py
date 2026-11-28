"""M-03 재처리(API `POST /api/admin/reprocess` + 작업기 `tools/run_reprocess_jobs.py`) 시험. 가짜 보고서·가짜 추출기만 쓴다.

실행: python -m unittest tests.test_reprocess -v
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings"))
REPORT = {"status": {"OK": 1, "DISTRIBUTION_DOC_UNSUPPORTED": 1, "NEEDS_OCR": 1},
          "items": [{"file": "a.pdf", "status": "OK", "notice_id": "B:1"},
                    {"file": "b.hwp", "status": "DISTRIBUTION_DOC_UNSUPPORTED", "notice_id": "B:2"},
                    {"file": "c.pdf", "status": "NEEDS_OCR", "notice_id": "B:3"}]}


def make_tree(tmp: Path) -> tuple[Path, Path]:
    extracted, files = tmp / "extracted", tmp / "files"
    (extracted / "R1").mkdir(parents=True)
    (extracted / "R1" / "extraction_report.json").write_text(json.dumps(REPORT), encoding="utf-8")
    (files / "R1").mkdir(parents=True)
    (files / "R1" / "c.pdf").write_bytes(b"%PDF")  # b.hwp 원본은 없다
    return extracted, files


def fake_extract(path, ocr=False, tess=None):
    return {"file": path.name, "format": "pdf", "status": "OK_OCR", "chars": 4, "warnings": [], "sections": []}, "본문", "본문"


class JobsAndWorkerTest(unittest.TestCase):
    def test_failed_targets_conflict_and_worker_updates_report(self):
        from api.services.reprocess import ReprocessJobs, failed_extractions
        from run_reprocess_jobs import run_pending

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            extracted, files = make_tree(tmp)
            targets = failed_extractions(extracted)
            self.assertEqual([t["file"] for t in targets], ["b.hwp", "c.pdf"])
            self.assertEqual([t["file"] for t in failed_extractions(extracted, notice_ids=["B:3"])], ["c.pdf"])
            self.assertEqual(failed_extractions(extracted, run_id="R9"), [])
            jobs = ReprocessJobs(tmp / "jobs" / "reprocess.jsonl")
            job = jobs.create("EXTRACT", targets, run_id=None, notice_ids=None, requested_by="u1")
            self.assertEqual((job["status"], job["target_count"]), ("QUEUED", 2))
            self.assertIsNone(jobs.create("EXTRACT", targets, run_id=None, notice_ids=None, requested_by="u1"))  # 진행 중이면 막힘
            [done] = run_pending(jobs, files=files, extracted=extracted, extract=fake_extract)
            self.assertEqual((done["status"], done["result"]), ("DONE", {"SOURCE_MISSING": 1, "FIXED": 1}))
            report = json.loads((extracted / "R1" / "extraction_report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], {"OK": 1, "DISTRIBUTION_DOC_UNSUPPORTED": 1, "OK_OCR": 1})
            self.assertEqual(report["items"][2]["notice_id"], "B:3")
            self.assertTrue((extracted / "R1" / "c.pdf.txt").exists())
            self.assertIsNotNone(jobs.create("EXTRACT", targets, run_id=None, notice_ids=None, requested_by="u1"))  # 끝나면 다시 가능

    def test_worker_marks_failed_job_without_stopping(self):
        from api.services.reprocess import ReprocessJobs
        from run_reprocess_jobs import run_pending

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            jobs = ReprocessJobs(tmp / "jobs.jsonl")
            jobs.create("EXTRACT", [{"run": "NOPE", "file": "x"}], run_id=None, notice_ids=None, requested_by="u")
            [done] = run_pending(jobs, files=tmp, extracted=tmp, extract=fake_extract)
            self.assertEqual(done["status"], "FAILED")


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(uv sync)")
class ReprocessApiTest(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from api.core.config import Settings, get_settings
        from api.main import create_app
        from api.routers import admin
        from api.services.reprocess import ReprocessJobs

        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        extracted, _ = make_tree(tmp)
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_DEV_AUTH=True)
        self.jobs = ReprocessJobs(tmp / "jobs.jsonl")
        app.dependency_overrides[admin.get_reprocess_jobs] = lambda: self.jobs
        self._root = admin._extracted_root
        admin._extracted_root = lambda: extracted
        self.c = TestClient(app)
        self.admin = {"X-Dev-Role": "admin"}

    def tearDown(self):
        from api.routers import admin

        admin._extracted_root = self._root
        self.tmp.cleanup()

    def test_extract_job_flow(self):
        r = self.c.post("/api/admin/reprocess", json={"stage": "EXTRACT"}, headers=self.admin)
        self.assertEqual(r.status_code, 202)
        job = r.json()
        self.assertTrue(job["job_id"].startswith("rp_"))
        self.assertEqual(job["target_count"], 2)
        self.assertNotIn("requested_by", job)
        r = self.c.post("/api/admin/reprocess", json={"stage": "EXTRACT"}, headers=self.admin)
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (409, "CONFLICT"))
        r = self.c.get(f"/api/admin/reprocess/{job['job_id']}", headers=self.admin)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "QUEUED"))
        self.assertEqual(self.c.get("/api/admin/reprocess/rp_none", headers=self.admin).status_code, 404)

    def test_validation_and_unsupported_stage(self):
        post = lambda body: self.c.post("/api/admin/reprocess", json=body, headers=self.admin)  # noqa: E731
        self.assertEqual(post({"stage": "FETCH"}).status_code, 501)
        self.assertEqual(post({"stage": "EXTRACT", "run_id": "R1", "notice_ids": ["B:2"]}).status_code, 422)
        self.assertEqual(post({"stage": "EXTRACT", "run_id": "../x"}).status_code, 422)
        r = post({"stage": "EXTRACT", "notice_ids": ["B:1"]})  # OK인 공고만 → 실패 건 없음
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (422, "NOTHING_TO_REPROCESS"))
        self.assertEqual(post({"stage": "BOGUS"}).status_code, 422)

    def test_user_is_denied(self):
        self.assertEqual(self.c.post("/api/admin/reprocess", json={"stage": "EXTRACT"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
