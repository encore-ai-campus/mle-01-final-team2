"""회원 탈퇴(DELETE /api/me/account) 시험. 네트워크 없이 Supabase 관리 호출을 가짜 HTTP 클라이언트로 받는다.

실행: python -m unittest tests.test_account_delete -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.main import create_app  # noqa: E402
from api.routers import account  # noqa: E402

A = "00000000-0000-0000-0000-00000000000a"


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._b = status, body

    def json(self):
        return self._b


class FakeHttp:
    """Storage 파일 목록을 들고 있다가 지우기 요청에 맞춰 줄인다. 부른 순서를 남긴다."""

    def __init__(self, files=(), fail=None):
        self.files, self.calls, self.fail = list(files), [], fail

    def _r(self, kind):
        self.calls.append(kind)
        return Resp(500) if kind == self.fail else None

    def post(self, url, headers=None, json=None):
        if "/audit_logs" in url:
            self.audit = json
            return self._r("audit") or Resp(201)
        return self._r("list") or Resp(200, [{"name": n} for n in self.files[:json["limit"]]])

    def request(self, method, url, headers=None, json=None):
        gone = {p.split("/", 1)[1] for p in json["prefixes"]}
        self.files = [f for f in self.files if f not in gone]
        self.deleted_paths = json["prefixes"]
        return self._r("remove") or Resp(200, [])

    def delete(self, url, headers=None):
        self.user_url = url
        return self._r("auth") or Resp(200, {})


class AccountDeleteTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.http = FakeHttp(files=["1-a.pdf", "2-b.png"])
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(A, "user")
        self.app.dependency_overrides[account.get_account_admin] = lambda: account.AccountAdmin(
            "https://x.supabase.co", "k", client=self.http)
        self.c = TestClient(self.app)

    def test_needs_confirm_word(self):
        for body in ({}, {"confirm": "네"}):
            r = self.c.request("DELETE", "/api/me/account", json=body)
            self.assertEqual(r.status_code, 400)
            self.assertEqual(r.json()["detail"]["error"]["code"], "CONFIRM_REQUIRED")
        self.assertEqual(self.http.calls, [])  # 아무것도 지우지 않았다

    def test_deletes_audit_files_then_user(self):
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"deleted": True, "documents_deleted": 2})
        self.assertEqual(self.http.calls, ["audit", "list", "remove", "list", "auth"])
        self.assertEqual(self.http.deleted_paths, [f"{A}/1-a.pdf", f"{A}/2-b.png"])  # 자기 폴더만
        self.assertTrue(self.http.user_url.endswith(f"/auth/v1/admin/users/{A}"))
        self.assertEqual(self.http.audit[0]["action"], "account.delete")
        self.assertNotIn("email", self.http.audit[0])

    def test_failure_returns_502_and_keeps_user(self):
        self.http.fail = "remove"
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 502)
        self.assertNotIn("auth", self.http.calls)  # 파일을 못 지우면 계정도 지우지 않는다

    def test_dev_user_cannot_delete(self):
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser("dev", "user", dev=True)
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(self.http.calls, [])

    def test_requires_login(self):
        del self.app.dependency_overrides[get_current_user]
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertIn(r.status_code, (401, 403, 503))


if __name__ == "__main__":
    unittest.main()
