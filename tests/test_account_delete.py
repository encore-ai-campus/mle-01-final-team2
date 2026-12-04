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
    """Storage 버킷 전체(여러 사용자 폴더)를 경로 목록으로 들고 Supabase 목록·지우기를 흉내 낸다. 부른 순서를 남긴다.

    목록은 prefix 폴더 바로 아래 항목만 이름순으로 offset·limit만큼 준다. 하위 폴더는 id가 null인 항목이다(Supabase와 같다)."""

    def __init__(self, files=(), fail=None, others=()):
        self.paths = [f"{A}/{f}" for f in files] + list(others)
        self.calls, self.fail, self.deleted_paths, self.delete_batches = [], fail, [], []

    @property
    def files(self):
        return [p.split("/", 1)[1] for p in self.paths if p.startswith(f"{A}/")]

    def _r(self, kind):
        self.calls.append(kind)
        return Resp(500) if kind == self.fail else None

    def _children(self, folder):
        files, dirs = set(), set()
        for p in self.paths:
            if p.startswith(folder + "/"):
                head, _, rest = p[len(folder) + 1:].partition("/")
                (dirs if rest else files).add(head)
        items = [{"name": d, "id": None} for d in dirs] + [{"name": f, "id": f"id-{folder}/{f}", "metadata": {}} for f in files]
        return sorted(items, key=lambda o: o["name"])

    def post(self, url, headers=None, json=None):
        if "/audit_logs" in url:
            self.audit = json
            return self._r("audit") or Resp(201)
        self.list_bodies = getattr(self, "list_bodies", []) + [json]
        off, lim = json.get("offset", 0), json["limit"]
        return self._r("list") or Resp(200, self._children(json["prefix"])[off:off + lim])

    def request(self, method, url, headers=None, json=None):
        gone = set(json["prefixes"])
        self.delete_batches.append(list(json["prefixes"]))
        self.paths = [p for p in self.paths if p not in gone]
        self.deleted_paths = self.deleted_paths + list(json["prefixes"])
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

    def test_paginates_over_100_files(self):
        """100개를 넘어도(250개) 끝까지 목록을 넘겨 모두 지운다. 지우기도 한 번에 100개 이하."""
        self.http.paths = [f"{A}/{i:04d}-f.pdf" for i in range(250)]
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["documents_deleted"], 250)
        self.assertEqual(self.http.files, [])
        self.assertTrue(all(len(b) <= account.PAGE for b in self.http.delete_batches))
        self.assertEqual(sorted({b["offset"] for b in self.http.list_bodies}), [0, 100, 200])

    def test_nested_folders_are_emptied(self):
        self.http.paths = [f"{A}/top.pdf", f"{A}/sub/a.pdf", f"{A}/sub/deeper/b.pdf"] + [f"{A}/sub/{i:03d}.png" for i in range(120)]
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["documents_deleted"], 123)
        self.assertEqual(self.http.files, [])
        self.assertNotIn(f"{A}/sub", self.http.deleted_paths)  # 폴더 이름이 아니라 파일 경로로 지운다

    def test_only_own_prefix_is_touched(self):
        """남의 폴더(이름이 비슷한 것 포함)는 목록에도 지우기에도 들어가지 않는다."""
        other = "00000000-0000-0000-0000-00000000000b"
        others = [f"{other}/x.pdf", f"{other}/sub/y.pdf", f"{A}x/z.pdf"]  # 마지막은 내 ID로 시작하지만 다른 폴더
        self.http.paths += others
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["documents_deleted"], 2)
        self.assertTrue(all(p.startswith(f"{A}/") for p in self.http.deleted_paths))
        self.assertEqual(sorted(self.http.paths), sorted(others))
        self.assertTrue(all(b["prefix"] == A or b["prefix"].startswith(f"{A}/") for b in self.http.list_bodies))

    def test_files_that_never_go_away_fail_before_user_delete(self):
        """지워도 계속 남으면(끝없이 돌지 않고) 502, 계정은 지우지 않는다."""
        self.http.request = lambda method, url, headers=None, json=None: (self.http.calls.append("remove"), Resp(200, []))[1]
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 502)
        self.assertNotIn("auth", self.http.calls)
        self.assertEqual(self.http.calls.count("remove"), account.MAX_ROUNDS)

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
