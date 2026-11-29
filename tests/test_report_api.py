"""오류 제보 API(/api/notices/{id}/reports, /api/admin/reports) 시험. 임시 파일만 쓴다. 네트워크·엔진 없이 돈다.

실행: python -m unittest tests.test_report_api -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.dependencies import get_notice_service, get_report_store  # noqa: E402
from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.main import create_app  # noqa: E402
from api.repositories.error_reports import ErrorReportStore  # noqa: E402
from api.routers import reports  # noqa: E402

URL = "/api/notices/BIZINFO:1/reports"


class ReportApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sub" / "error_reports.jsonl"
        self.app = create_app()
        self.store = ErrorReportStore(self.path)
        self.app.dependency_overrides[get_report_store] = lambda: self.store
        titles = {"BIZINFO:1": "시험 공고"}
        self.app.dependency_overrides[get_notice_service] = lambda: SimpleNamespace(
            get=lambda nid: SimpleNamespace(title=titles[nid]) if nid in titles else None)
        self.user = CurrentUser("사용자A", "user")
        self.app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(self.app)
        reports._hits.clear()

    def tearDown(self):
        self.tmp.cleanup()
        reports._hits.clear()

    def test_create_appends_line(self):
        r = self.client.post(URL, json={"kind": "REQ_PARSE", "message": " 업력 조건이 빠졌어요 ", "reason_codes": ["REQ_UNPARSED"]})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertTrue(r.json()["report_id"].startswith("r_"))
        row = json.loads(self.path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((row["notice_id"], row["user_id"], row["kind"], row["message"], row["status"]),
                         ("BIZINFO:1", "사용자A", "REQ_PARSE", "업력 조건이 빠졌어요", "NEW"))
        self.assertNotIn("email", row)

    def test_bad_kind_and_long_message(self):
        self.assertEqual(self.client.post(URL, json={"kind": "NOPE"}).status_code, 422)
        self.assertEqual(self.client.post(URL, json={"kind": "OTHER", "message": "가" * 501}).status_code, 422)

    def test_pii_blocked_not_saved(self):
        r = self.client.post(URL, json={"kind": "OTHER", "message": "연락 주세요 010-1234-5678"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["detail"]["error"]["code"], "PII_BLOCKED")
        self.assertFalse(self.path.exists())

    def test_rate_limit(self):
        for _ in range(reports.LIMIT):
            self.assertEqual(self.client.post(URL, json={"kind": "OTHER"}).status_code, 201)
        r = self.client.post(URL, json={"kind": "OTHER"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(len(self.store.rows()), reports.LIMIT)

    def test_admin_list(self):
        self.client.post(URL, json={"kind": "OTHER", "message": "하나"})
        self.client.post("/api/notices/KSTARTUP:2/reports", json={"kind": "VERDICT_WRONG"})
        self.assertEqual(self.client.get("/api/admin/reports").status_code, 403)
        self.user = CurrentUser("관리자", "admin")
        d = self.client.get("/api/admin/reports").json()
        self.assertEqual(d["total"], 2)
        self.assertEqual((d["counts"]["OTHER"], d["counts"]["VERDICT_WRONG"], d["counts"]["REQ_PARSE"]), (1, 1, 0))
        self.assertEqual({i["notice_id"]: i["notice_title"] for i in d["items"]}, {"BIZINFO:1": "시험 공고", "KSTARTUP:2": None})
        self.assertEqual(self.client.get("/api/admin/reports", params={"notice_id": "KSTARTUP"}).json()["total"], 1)
        k = self.client.get("/api/admin/reports", params={"kind": "VERDICT_WRONG"}).json()
        self.assertEqual((k["total"], k["counts"]["OTHER"]), (1, 1))  # 건수는 종류 필터 전

    def test_admin_status_update(self):
        rid = self.client.post(URL, json={"kind": "OTHER", "message": "하나"}).json()["report_id"]
        self.client.post(URL, json={"kind": "OTHER", "message": "둘"})
        body = {"status": "RESOLVED", "note": "검수 큐에 반영"}
        self.assertEqual(self.client.patch(f"/api/admin/reports/{rid}", json=body).status_code, 403)
        self.user = CurrentUser("관리자", "admin")
        r = self.client.patch(f"/api/admin/reports/{rid}", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()["report"]
        self.assertEqual((row["status"], row["admin_note"], row["handled_by"]), ("RESOLVED", "검수 큐에 반영", "관리자"))
        self.assertEqual(row["history"][0]["from"], "NEW")
        self.assertEqual(len(self.store.rows()), 2)  # 다른 제보는 그대로
        d = self.client.get("/api/admin/reports", params={"status": "RESOLVED"}).json()
        self.assertEqual((d["total"], d["status_counts"]["RESOLVED"], d["status_counts"]["NEW"]), (1, 1, 1))
        self.assertEqual(self.client.patch(f"/api/admin/reports/{rid}", json={"status": "NEW"}).json()["report"]["status"], "NEW")
        self.assertEqual(self.client.patch("/api/admin/reports/r_none", json=body).status_code, 404)
        self.assertEqual(self.client.patch(f"/api/admin/reports/{rid}", json={"status": "DONE"}).status_code, 422)
        self.assertEqual(self.client.patch(f"/api/admin/reports/{rid}", json={"status": "RESOLVED", "note": "010-1234-5678"}).status_code, 422)

    def test_store_skips_broken_line(self):
        self.store.add(notice_id="X", user_id="u", kind="OTHER", message="")
        with self.path.open("a", encoding="utf-8") as f:
            f.write("{끊긴 줄\n")
        self.assertEqual(len(self.store.rows()), 1)


if __name__ == "__main__":
    unittest.main()
