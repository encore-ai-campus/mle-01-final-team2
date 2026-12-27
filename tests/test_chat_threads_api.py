"""상담 이력 API(/api/me/chat-threads) 시험. Supabase REST는 메모리 가짜로 바꾼다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_chat_threads_api -v
"""
import itertools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.main import create_app  # noqa: E402
from api.routers import alerts, chat_threads  # noqa: E402
from tests.test_alerts_api import A, B, FakeDb, _match  # noqa: E402

TURN = {"id": "t1", "question": "청년 창업 지원 자격은?", "events": [{"type": "done"}], "error": ""}


class FakeThreadsDb(FakeDb):
    """updated_at 순서를 흉내 낸다(저장할 때마다 시각이 늘어난다)."""

    def __init__(self):
        super().__init__()
        self.tables["chat_threads"] = []
        for c in self.tables["consents"]:  # 상담 이력 저장(선택 동의)을 켠 사용자
            c["store_conversations"] = True
        self.clock = itertools.count(1)

    def upsert(self, table, rows, on_conflict, ignore_duplicates=False, returning=False):
        if table != "chat_threads":
            return super().upsert(table, rows, on_conflict, ignore_duplicates, returning)
        self._guard("upsert", table)
        out = []
        for row in rows:
            row = {**row, "updated_at": f"2026-12-03T00:00:{next(self.clock):02d}"}
            cur = next((r for r in self.tables[table] if r["user_id"] == row["user_id"] and r["id"] == row["id"]), None)
            if cur is None:
                self.tables[table].append(row)
                cur = row
            else:
                cur.update(row)
            out.append(dict(cur))
        return out if returning else []

    def select(self, table, columns="*", filters=None, order=None, limit=None):
        self._guard("select", table, filters)
        rows = [dict(r) for r in self.tables[table] if _match(r, filters)]
        if order:
            col, _, way = order.partition(".")
            rows.sort(key=lambda r: r.get(col) or "", reverse=way == "desc")
        return rows[:limit] if limit else rows


class ChatThreadsApiTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.db = FakeThreadsDb()
        self.user = CurrentUser(A, "user")
        self.app.dependency_overrides[get_current_user] = lambda: self.user
        self.app.dependency_overrides[alerts.get_alert_db] = lambda: self.db
        self.c = TestClient(self.app)

    def put(self, tid, **kw):
        return self.c.put(f"/api/me/chat-threads/{tid}", json={"title": "질문", "turns": [TURN], **kw})

    def test_roundtrip_and_overwrite(self):
        r = self.put("t1", notice_title="청년 창업 지원")
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["id"], r.json()["notice_title"]), ("t1", "청년 창업 지원"))
        self.put("t2")
        self.put("t1", title="고친 질문")  # 같은 ID는 덮어쓰고 맨 앞으로
        self.db.tables["chat_threads"].append({"user_id": B, "id": "t9", "title": "남의 것", "turns": [], "updated_at": "9"})
        d = self.c.get("/api/me/chat-threads").json()
        self.assertEqual([t["id"] for t in d["items"]], ["t1", "t2"])
        self.assertEqual(d["items"][0]["title"], "고친 질문")
        self.assertEqual(d["items"][0]["turns"], [TURN])

    def test_limit_drops_oldest(self):
        for i in range(chat_threads.THREAD_LIMIT + 2):
            self.put(f"t{i}")
        mine = [r["id"] for r in self.db.tables["chat_threads"] if r["user_id"] == A]
        self.assertEqual(len(mine), chat_threads.THREAD_LIMIT)
        self.assertNotIn("t0", mine)
        self.assertNotIn("t1", mine)
        self.assertIn(f"t{chat_threads.THREAD_LIMIT + 1}", mine)

    def test_delete_one_and_all_only_mine(self):
        self.put("t1")
        self.put("t2")
        self.db.tables["chat_threads"].append({"user_id": B, "id": "t1", "title": "", "turns": [], "updated_at": "0"})
        self.assertEqual(self.c.delete("/api/me/chat-threads/t1").status_code, 200)
        self.assertEqual(sorted((r["user_id"], r["id"]) for r in self.db.tables["chat_threads"]), sorted([(A, "t2"), (B, "t1")]))
        self.assertEqual(self.c.delete("/api/me/chat-threads").status_code, 200)
        self.assertEqual([r["user_id"] for r in self.db.tables["chat_threads"]], [B])
        for op, table, f in self.db.calls:
            if op in ("select", "delete") and table == "chat_threads":
                self.assertEqual(f.get("user_id"), f"eq.{A}")

    def test_validation(self):
        self.assertEqual(self.put("bad%20id").status_code, 422)
        self.assertEqual(self.c.put("/api/me/chat-threads/t1", json={"title": "x", "turns": []}).status_code, 422)
        self.assertEqual(self.c.put("/api/me/chat-threads/t1", json={"turns": [TURN] * 9}).status_code, 422)
        big = {**TURN, "events": [{"type": "text", "text": "a" * (chat_threads.MAX_BYTES + 10)}]}
        r = self.c.put("/api/me/chat-threads/t1", json={"turns": [big]})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (413, "THREAD_TOO_LARGE"))
        self.assertEqual(self.db.tables["chat_threads"], [])

    def test_unavailable(self):
        self.user = CurrentUser(A, "user", dev=True)
        self.assertEqual(self.c.get("/api/me/chat-threads").status_code, 503)
        self.user = CurrentUser(A, "user")
        self.db.fail = True
        r = self.c.put("/api/me/chat-threads/t1", json={"turns": [TURN]})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (503, "ALERTS_UNAVAILABLE"))


if __name__ == "__main__":
    unittest.main()
