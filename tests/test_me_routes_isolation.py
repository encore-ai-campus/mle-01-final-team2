"""/api/me 아래 모든 경로의 사용자 간 격리(IDOR) 점검. 사용자 B가 사용자 A의 자료를 읽거나 바꾸거나 지울 수 없는지 본다.

- 앱에 등록된 경로를 직접 훑는다(app.routes). /api/me 아래에 새 경로가 생겼는데 COVERED에 점검이 없으면 실패한다.
  새 경로를 만들면 여기에 'B가 A의 자료로 그 경로를 부르는' 점검을 함께 넣는다.
- 서비스 키는 RLS를 건너뛰므로 서버가 늘 로그인 사용자 ID로 걸러야 한다. 그래서 점검마다
  (1) A의 행이 그대로인지 (2) B 응답에 A의 값이 없는지 (3) 저장소 호출이 모두 B의 ID로 걸렀는지(쓰는 행도 B의 것인지)를 본다.
- Supabase REST·Storage는 메모리 가짜(tests/test_alerts_api.py·test_chat_threads_api.py·test_account_delete.py)로 바꾼다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_me_routes_isolation -v
"""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.dependencies.consent import CONSENT_VERSION  # noqa: E402
from api.main import create_app  # noqa: E402
from api.routers import account, alerts  # noqa: E402
from tests.test_account_delete import FakeHttp  # noqa: E402
from tests.test_alerts_api import A, B, COND_A, COND_B, FakeDb  # noqa: E402
from tests.test_chat_threads_api import TURN, FakeThreadsDb  # noqa: E402

SECRET = "A_SECRET_MARK"  # A의 자료에만 들어 있는 글자. B 응답에 나오면 샌 것이다
NOTICE_A = "BIZINFO:PBLN_A1"
THREAD_A = "thread-a1"
USER_TABLES = ("saved_notices", "alert_settings", "user_conditions", "consents", "chat_threads")


def _me_routes(app) -> set[tuple[str, str]]:
    """앱에 등록된 (메서드, 경로) 중 /api/me 아래 것. FastAPI가 포함 라우터를 펼쳐 두든(예전) 감싸 두든(0.16x) 모두 훑는다."""
    found: set[tuple[str, str]] = set()

    def walk(routes, prefix=""):
        for r in routes:
            inner = getattr(r, "original_router", None)
            if inner is not None:
                ctx = getattr(r, "include_context", None)
                walk(inner.routes, prefix + (getattr(ctx, "prefix", "") or ""))
                continue
            path, methods = getattr(r, "path", None), getattr(r, "methods", None)
            if path is None or not methods:
                continue
            full = prefix + path
            if full == "/api/me" or full.startswith("/api/me/"):
                found.update((m, full) for m in methods if m != "HEAD")

    walk(app.routes)
    for path, ops in app.openapi().get("paths", {}).items():  # 문서 쪽에서도 한 번 더(빠뜨림 방지)
        if path == "/api/me" or path.startswith("/api/me/"):
            found |= {(m.upper(), path) for m in ops}
    return found


class IsoDb(FakeThreadsDb):
    """관심 공고·알림·조건·동의·상담 이력 표를 모두 가진 가짜. 쓰는 행을 남긴다."""

    def __init__(self):
        super().__init__()
        self.writes: list[tuple[str, str, list[dict]]] = []

    def upsert(self, table, rows, on_conflict, ignore_duplicates=False, returning=False):
        self.writes.append(("upsert", table, copy.deepcopy(rows)))
        if table == "chat_threads":
            return FakeThreadsDb.upsert(self, table, rows, on_conflict, ignore_duplicates, returning)
        return FakeDb.upsert(self, table, rows, on_conflict, ignore_duplicates, returning)

    def insert(self, table, rows, returning=False):
        self.writes.append(("insert", table, copy.deepcopy(rows)))
        return super().insert(table, rows, returning)

    def select(self, table, columns="*", filters=None, order=None, limit=None):
        return FakeThreadsDb.select(self, table, columns, filters, order, limit)


class MeRoutesIsolationTest(unittest.TestCase):
    # (메서드, 경로) → B가 A의 자료로 부르는 점검(이 클래스의 메서드 이름). 새 /api/me 경로는 여기에 넣어야 시험이 통과한다
    COVERED = {
        ("GET", "/api/me"): "case_get_me",
        ("DELETE", "/api/me/account"): "case_delete_account",
        ("GET", "/api/me/consents"): "case_get_consents",
        ("PUT", "/api/me/consents"): "case_put_consents",
        ("GET", "/api/me/saved-notices"): "case_list_saved",
        ("PUT", "/api/me/saved-notices/{notice_id}"): "case_save_a_notice",
        ("PATCH", "/api/me/saved-notices/{notice_id}"): "case_patch_a_saved_notice",
        ("DELETE", "/api/me/saved-notices/{notice_id}"): "case_unsave_a_notice",
        ("GET", "/api/me/alerts"): "case_get_alerts",
        ("PUT", "/api/me/alerts"): "case_put_alerts_with_a_condition",
        ("GET", "/api/me/alert-deliveries"): "case_list_alert_deliveries",
        ("GET", "/api/me/condition"): "case_get_condition",
        ("PUT", "/api/me/condition"): "case_put_condition",
        ("DELETE", "/api/me/condition"): "case_delete_condition",
        ("GET", "/api/me/chat-threads"): "case_list_threads",
        ("PUT", "/api/me/chat-threads/{thread_id}"): "case_put_a_thread_id",
        ("DELETE", "/api/me/chat-threads/{thread_id}"): "case_delete_a_thread",
        ("DELETE", "/api/me/chat-threads"): "case_delete_all_threads",
    }

    def _fresh(self):
        self.app = create_app()
        self.db = IsoDb()
        t = self.db.tables
        cond_a = next(r for r in t["user_conditions"] if r["id"] == COND_A)
        cond_a.update(is_default=True, conditions={"region": SECRET}, name=f"{SECRET} 조건")
        t["saved_notices"].append({"user_id": A, "notice_id": NOTICE_A, "created_at": "2026-12-01T00:00:00+00:00"})
        t["alert_settings"].append({"user_id": A, "email_enabled": True, "deadline_days": 9, "new_notices": True,
                                    "condition_id": COND_A, "consent_at": "2026-12-01T00:00:00+00:00"})
        next(c for c in t["consents"] if c["user_id"] == A).update(store_conditions=True, store_documents=True)
        t["chat_threads"].append({"user_id": A, "id": THREAD_A, "title": SECRET, "notice_title": SECRET,
                                  "turns": [{**TURN, "question": SECRET}], "updated_at": "2026-12-01T00:00:00"})
        self.http = FakeHttp()
        self.http.paths = [f"{A}/1-{SECRET}.pdf", f"{A}/sub/2.pdf", f"{B}/1-b.pdf"]
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(B, "user")  # 모든 요청을 B로 보낸다
        self.app.dependency_overrides[alerts.get_alert_db] = lambda: self.db
        self.app.dependency_overrides[alerts.get_notice_meta] = lambda: (lambda nid: None)
        self.app.dependency_overrides[account.get_account_admin] = lambda: account.AccountAdmin(
            "https://x.supabase.co", "k", client=self.http)
        self.c = TestClient(self.app)
        self.a_before = self._a_rows()

    def _a_rows(self) -> dict:
        return {t: sorted((copy.deepcopy(r) for r in self.db.tables[t] if r.get("user_id") == A), key=repr) for t in USER_TABLES}

    # ---------- 공통 확인 ----------
    def _check(self, method: str, responses):
        self.assertEqual(self._a_rows(), self.a_before, "A의 행이 바뀌었다")
        forbidden = [A, SECRET] + ([NOTICE_A, COND_A, THREAD_A] if method == "GET" else [])  # 쓰기는 B가 보낸 ID를 되돌려 줄 수 있다
        for r in responses:
            self.assertLess(r.status_code, 500, r.text)
            for mark in forbidden:
                self.assertNotIn(mark, r.text, f"B 응답에 A의 값({mark})이 있다")
        for op, table, f in self.db.calls:
            if table in USER_TABLES and op in ("select", "update", "delete"):
                self.assertEqual(f.get("user_id"), f"eq.{B}", (op, table, f))
        for op, table, rows in self.db.writes:
            for row in rows:
                self.assertEqual(row.get("user_id"), B, (op, table, row))

    # ---------- 경로별 점검(B가 A의 자료를 겨눈다) ----------
    def case_get_me(self):
        r = self.c.get("/api/me")
        self.assertEqual(r.json()["user_id"], B)
        return [r]

    def case_delete_account(self):
        r = self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.http.user_url.endswith(f"/auth/v1/admin/users/{B}"))
        self.assertTrue(self.http.deleted_paths and all(p.startswith(f"{B}/") for p in self.http.deleted_paths))
        self.assertEqual(sorted(p for p in self.http.paths if p.startswith(f"{A}/")), sorted([f"{A}/1-{SECRET}.pdf", f"{A}/sub/2.pdf"]))
        self.assertEqual(self.http.audit[0]["target_id"], B)
        return [r]

    def case_get_consents(self):
        r = self.c.get("/api/me/consents")
        self.assertEqual((r.status_code, r.json()["store_documents"]), (200, False))  # A의 선택 동의가 아니라 B의 것
        return [r]

    def case_put_consents(self):
        r = self.c.put("/api/me/consents", json={"terms": True, "privacy": True, "version": CONSENT_VERSION, "store_conversations": False})
        self.assertEqual((r.status_code, r.json()["store_conversations"]), (200, False), r.text)
        return [r]

    def case_list_saved(self):
        r = self.c.get("/api/me/saved-notices")
        self.assertEqual(r.json()["total"], 0)
        return [r]

    def case_save_a_notice(self):
        r = self.c.put(f"/api/me/saved-notices/{NOTICE_A}")
        self.assertEqual(r.status_code, 200)
        self.assertIn({"user_id": B, "notice_id": NOTICE_A}, [{k: x[k] for k in ("user_id", "notice_id")} for x in self.db.tables["saved_notices"]])
        return [r]

    def case_patch_a_saved_notice(self):
        # B는 A가 저장한 공고의 단계·메모를 못 바꾼다(B의 관심 공고에 없으니 404). B가 저장한 뒤에는 B의 행만 바뀐다
        miss = self.c.patch(f"/api/me/saved-notices/{NOTICE_A}", json={"stage": "submitted", "memo": "B 메모"})
        self.assertEqual(miss.status_code, 404, miss.text)
        self.c.put(f"/api/me/saved-notices/{NOTICE_A}")
        ok = self.c.patch(f"/api/me/saved-notices/{NOTICE_A}", json={"stage": "preparing"})
        self.assertEqual((ok.status_code, ok.json()["stage"]), (200, "preparing"))
        return [miss, ok]

    def case_unsave_a_notice(self):
        return [self.c.delete(f"/api/me/saved-notices/{NOTICE_A}")]

    def case_get_alerts(self):
        r = self.c.get("/api/me/alerts")
        d = r.json()
        self.assertEqual((d["email_enabled"], d["deadline_days"], d["condition_id"]), (False, 3, None))  # A의 설정이 아니라 기본값
        self.assertEqual([c["id"] for c in d["conditions"]], [COND_B])
        return [r]

    def case_put_alerts_with_a_condition(self):
        bad = self.c.put("/api/me/alerts", json={"email_enabled": True, "condition_id": COND_A})
        self.assertEqual((bad.status_code, bad.json()["detail"]["error"]["code"]), (422, "INVALID_CONDITION"))
        ok = self.c.put("/api/me/alerts", json={"email_enabled": True, "deadline_days": 5})
        self.assertEqual(ok.status_code, 200)
        return [bad, ok]

    def case_list_alert_deliveries(self):
        row = {"kind": "DEADLINE", "status": "SENT", "sent_at": "2026-12-28T00:00:00+00:00"}
        self.db.tables["alert_deliveries"] = [{**row, "user_id": A, "notice_id": NOTICE_A}, {**row, "user_id": B, "notice_id": "BIZINFO:B"}]
        r = self.c.get("/api/me/alert-deliveries")
        self.assertEqual([x["notice_id"] for x in r.json()["items"]], ["BIZINFO:B"])
        return [r]

    def case_get_condition(self):
        r = self.c.get("/api/me/condition")
        self.assertEqual(r.json()["form"], None)
        return [r]

    def case_put_condition(self):
        r = self.c.put("/api/me/condition", json={"form": {"region": "REGION:1100000000"}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(r.json()["id"], COND_A)
        return [r]

    def case_delete_condition(self):
        return [self.c.delete("/api/me/condition")]

    def case_list_threads(self):
        r = self.c.get("/api/me/chat-threads")
        self.assertEqual(r.json()["total"], 0)
        return [r]

    def case_put_a_thread_id(self):
        r = self.c.put(f"/api/me/chat-threads/{THREAD_A}", json={"title": "B의 질문", "turns": [TURN]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["title"], "B의 질문")  # 같은 ID라도 B의 새 행. A의 대화를 덮어쓰지 않는다
        return [r]

    def case_delete_a_thread(self):
        return [self.c.delete(f"/api/me/chat-threads/{THREAD_A}")]

    def case_delete_all_threads(self):
        return [self.c.delete("/api/me/chat-threads")]

    # ---------- 시험 ----------
    def test_every_me_route_has_an_isolation_case(self):
        routes = _me_routes(create_app())
        self.assertTrue(routes, "/api/me 경로를 하나도 찾지 못했다(경로 훑기 방법을 고쳐야 한다)")
        missing = sorted(routes - set(self.COVERED))
        self.assertEqual(missing, [], "새 /api/me 경로에 사용자 간 격리 점검이 없다. COVERED와 case_ 메서드를 더한다")
        stale = sorted(set(self.COVERED) - routes)
        self.assertEqual(stale, [], "없어진 경로가 COVERED에 남아 있다")

    def test_user_b_cannot_touch_user_a_data(self):
        for (method, path), case in sorted(self.COVERED.items()):
            with self.subTest(method=method, path=path):
                self._fresh()
                self._check(method, getattr(self, case)())

    def test_check_catches_a_leaky_route(self):
        """점검 자체가 동작하는지: A의 행을 지우면 공통 확인이 실패해야 한다."""
        self._fresh()
        self.db.tables["chat_threads"] = [r for r in self.db.tables["chat_threads"] if r["user_id"] != A]
        with self.assertRaises(AssertionError):
            self._check("DELETE", [])


if __name__ == "__main__":
    unittest.main()
