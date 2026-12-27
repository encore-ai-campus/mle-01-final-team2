"""저장소(Supabase·Aura) 장애 때 API 응답 시험. 실제 SupabaseRest에 가짜 전송(httpx.MockTransport)을 끼운다. 네트워크 없이 돈다.

끊김·시간 초과·5xx·깨진 본문이 500이 아니라 공통 오류 형식의 503이 되는지, 결과를 모르는 쓰기를 성공으로 답하거나
다시 보내지 않는지 본다.

실행: python -m unittest tests.test_storage_failures -v
"""
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api import dependencies as deps  # noqa: E402
from api.core.config import Settings, get_settings  # noqa: E402
from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.dependencies.consent import agreed  # noqa: E402
from api.main import create_app  # noqa: E402
from api.repositories.review_queue_supabase import SupabaseReviewQueueStore, to_db  # noqa: E402
from api.repositories.supabase_rest import SupabaseError, SupabaseRest  # noqa: E402
from api.routers import account, alerts  # noqa: E402
from tests.test_requirement_review_queue import NID, row  # noqa: E402

A = "00000000-0000-0000-0000-00000000000a"
SECRET = "내부주소.example 비밀"  # 예외 문구에 섞인 값이 응답에 나오면 안 된다
REVIEW = f"/api/admin/reviews/{NID}"


def boom(exc):
    def handler(request):
        raise exc(SECRET, request=request)
    return handler


OUTAGES = {
    "connect": boom(httpx.ConnectError),
    "connect_timeout": boom(httpx.ConnectTimeout),
    "read_timeout": boom(httpx.ReadTimeout),
    "disconnected": boom(httpx.RemoteProtocolError),
    "http_503": lambda request: httpx.Response(503, text="<html>down</html>"),
    "error_body_not_object": lambda request: httpx.Response(502, json=["down"]),
    "ok_but_html": lambda request: httpx.Response(200, text="<html>점검 중</html>"),
}


class Server:
    """요청을 세고, handler를 바꿔 끼울 수 있는 가짜 Supabase."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def __call__(self, request):
        self.calls.append(request.method)
        return self.handler(request)

    def rest(self):
        return SupabaseRest("https://x.supabase.co", "k", client=httpx.Client(transport=httpx.MockTransport(self)))


def healthy(request):
    """검수 큐 한 행이 있는 정상 Supabase."""
    rec = to_db({**row(), "priority_rank": 1})
    if request.method == "PATCH":
        rec.update(json.loads(request.content))
    return httpx.Response(200, json=[rec])


def fail_on(method, handler):
    return lambda request: handler(request) if request.method == method else healthy(request)


class Base(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        agreed.clear()
        agreed.add(A)  # 필수 동의를 이미 확인한 사용자. 동의 확인 자체의 장애는 test_consents_api가 본다
        self.addCleanup(agreed.clear)
        self.server = Server(OUTAGES["connect"])
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(A, "admin")
        self.app.dependency_overrides[alerts.get_alert_db] = self.server.rest
        self.app.dependency_overrides[alerts.get_notice_meta] = lambda: (lambda _id: None)
        self.app.dependency_overrides[deps.get_eligibility_service] = lambda: SimpleNamespace(_engine=None)
        self.c = TestClient(self.app, raise_server_exceptions=False)

    def assertError(self, r, status, code):
        self.assertEqual(r.status_code, status, r.text)
        err = r.json()["detail"]["error"]
        self.assertEqual(err["code"], code)
        self.assertTrue(err["message"])
        self.assertNotIn(SECRET, r.text)
        return err


class MyDataOutageTest(Base):
    CALLS = [
        ("GET", "/api/me/saved-notices", None),
        ("PUT", "/api/me/saved-notices/BIZINFO:1", None),
        ("PATCH", "/api/me/saved-notices/BIZINFO:1", {"memo": "x"}),
        ("GET", "/api/me/condition", None),
        ("PUT", "/api/me/condition", {"form": {"region": "서울"}}),
        ("DELETE", "/api/me/condition", None),
        ("GET", "/api/me/alerts", None),
        ("PUT", "/api/me/alerts", {"email_enabled": False}),
        ("GET", "/api/me/chat-threads", None),
        ("PUT", "/api/me/chat-threads/t1", {"title": "t", "turns": [{"id": "1"}]}),
    ]
    DELETES = [("DELETE", "/api/me/saved-notices/BIZINFO:1", None), ("DELETE", "/api/me/chat-threads/t1", None),
               ("DELETE", "/api/me/chat-threads", None)]

    def test_every_route_returns_503_for_every_outage(self):
        for name, handler in OUTAGES.items():
            self.server.handler = handler
            # 지우기는 본문을 읽지 않는다. 2xx면 지운 것이 맞으므로 깨진 본문은 장애가 아니다
            for method, path, body in self.CALLS + ([] if name == "ok_but_html" else self.DELETES):
                with self.subTest(outage=name, call=f"{method} {path}"):
                    self.assertError(self.c.request(method, path, json=body), 503, "ALERTS_UNAVAILABLE")

    def test_unsubscribe(self):
        with mock.patch("api.routers.unsubscribe.read_token", return_value=A):
            self.assertError(self.c.post("/api/alerts/unsubscribe?t=x"), 503, "ALERTS_UNAVAILABLE")


class WriteOutcomeTest(unittest.TestCase):
    """쓰기 결과를 아는 실패와 모르는 실패를 가른다. 어느 쪽도 다시 보내지 않는다."""

    def write(self, handler, op="insert"):
        server = Server(handler)
        db = server.rest()
        with self.assertRaises(SupabaseError) as cm:
            {"insert": lambda: db.insert("t", [{"a": 1}]), "update": lambda: db.update("t", {"a": "eq.1"}, {"b": 1}),
             "upsert": lambda: db.upsert("t", [{"a": 1}], on_conflict="a"), "delete": lambda: db.delete("t", {"a": "eq.1"}),
             "select": lambda: db.select("t")}[op]()
        self.assertEqual(len(server.calls), 1)
        self.assertNotIn(SECRET, str(cm.exception))
        return cm.exception

    def test_unknown_outcome(self):
        for op in ("insert", "update", "upsert", "delete"):
            for name in ("read_timeout", "disconnected", "error_body_not_object"):
                with self.subTest(op=op, outage=name):
                    self.assertTrue(self.write(OUTAGES[name], op).uncertain)

    def test_known_not_written(self):
        for name in ("connect", "connect_timeout", "http_503"):
            with self.subTest(outage=name):
                self.assertFalse(self.write(OUTAGES[name]).uncertain)

    def test_read_is_never_uncertain(self):
        self.assertFalse(self.write(OUTAGES["read_timeout"], "select").uncertain)


class ReviewOutageTest(Base):
    def setUp(self):
        super().setUp()
        self.server.handler = healthy
        self.now = [0.0]
        self.store = SupabaseReviewQueueStore(self.server.rest(), Path("svc"), clock=lambda: self.now[0])
        self.store._spawn = lambda fn: None
        self.app.dependency_overrides[deps.get_review_store] = lambda: self.store

    def test_detail_after_list_is_cached(self):
        for name, handler in OUTAGES.items():
            with self.subTest(outage=name):
                self.server.handler = healthy
                self.assertEqual(self.c.get("/api/admin/reviews").status_code, 200)
                self.server.handler = handler
                self.assertError(self.c.get(REVIEW), 503, "STORAGE_UNAVAILABLE")

    def test_outage_before_first_list_is_not_reported_as_missing_queue(self):
        self.server.handler = OUTAGES["connect"]
        self.assertError(self.c.get("/api/admin/reviews"), 503, "STORAGE_UNAVAILABLE")

    def test_empty_queue_is_still_queue_not_built(self):
        self.server.handler = lambda request: httpx.Response(200, json=[])
        self.assertError(self.c.get("/api/admin/reviews"), 503, "QUEUE_NOT_BUILT")

    def test_cold_outage_does_not_hit_supabase_for_every_request(self):
        self.server.handler = OUTAGES["connect_timeout"]
        for _ in range(5):
            self.assertEqual(self.c.get("/api/admin/reviews").status_code, 503)
        self.assertEqual(len(self.server.calls), 1)  # 시간 초과를 요청마다 차례로 기다리지 않는다
        self.server.handler = healthy
        self.now[0] = 6
        self.assertEqual(self.c.get("/api/admin/reviews").status_code, 200)

    def test_save_with_unknown_outcome_is_not_success_and_not_retried(self):
        self.c.get("/api/admin/reviews")
        self.server.handler = fail_on("PATCH", OUTAGES["read_timeout"])
        err = self.assertError(self.c.put(REVIEW, json={"action": "save"}), 503, "STORAGE_UNAVAILABLE")
        self.assertTrue(err["write_uncertain"])
        self.assertEqual(self.server.calls.count("PATCH"), 1)

    def test_save_that_never_reached_storage(self):
        self.c.get("/api/admin/reviews")
        self.server.handler = fail_on("PATCH", OUTAGES["connect"])
        err = self.assertError(self.c.put(REVIEW, json={"action": "save"}), 503, "STORAGE_UNAVAILABLE")
        self.assertNotIn("write_uncertain", err)

    def test_list_is_reread_after_unknown_outcome(self):
        """저장됐을 수도 있으므로 캐시한 목록을 TTL까지 믿지 않는다."""
        spawned = []
        self.store._spawn = spawned.append
        self.store.rows()
        self.server.handler = fail_on("PATCH", OUTAGES["read_timeout"])
        with self.assertRaises(SupabaseError):
            self.store.update(NID, lambda r: r)
        self.store.rows()
        self.assertEqual(len(spawned), 1)

    def test_ingest(self):
        self.c.get("/api/admin/reviews")
        self.server.handler = OUTAGES["read_timeout"]
        with mock.patch("tools.requirement_review_queue.ingest") as ingest:
            self.assertError(self.c.post("/api/admin/reviews/ingest"), 503, "STORAGE_UNAVAILABLE")
        ingest.assert_not_called()

    def slow_patch(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def patch(request):
            entered.set()
            release.wait(5)
            return healthy(request)
        return entered, release, patch

    def test_list_does_not_wait_for_a_hanging_save(self):
        self.store.rows()
        entered, release, patch = self.slow_patch()
        self.server.handler = fail_on("PATCH", patch)
        saving = threading.Thread(target=self.store.update, args=(NID, lambda r: r), daemon=True)
        saving.start()
        self.assertTrue(entered.wait(5))
        done = threading.Event()
        threading.Thread(target=lambda: (self.store.rows(), done.set()), daemon=True).start()
        self.assertTrue(done.wait(2), "저장이 끝날 때까지 목록이 멈췄다")
        release.set()
        saving.join(5)

    def test_same_notice_saves_stay_serialized(self):
        """읽고 고쳐 쓰는 사이에 같은 공고의 다른 저장이 끼어들지 않는다."""
        entered, release, patch = self.slow_patch()
        self.server.handler = fail_on("PATCH", patch)
        seen = []
        ts = [threading.Thread(target=self.store.update, args=(NID, lambda r, i=i: seen.append(i) or r), daemon=True) for i in range(2)]
        ts[0].start()
        self.assertTrue(entered.wait(5))
        ts[1].start()
        ts[1].join(0.3)
        self.assertEqual(seen, [0])
        release.set()
        for t in ts:
            t.join(5)
        self.assertEqual(seen, [0, 1])


class ReviewStoreSettingTest(Base):
    def test_missing_setting_is_503(self):
        deps.get_review_store.cache_clear()
        self.addCleanup(deps.get_review_store.cache_clear)
        bad = Settings(_env_file=None, REVIEW_STORE="supabase", SUPABASE_URL=None, SUPABASE_SECRET_KEY=None)
        with mock.patch("api.core.config.get_settings", return_value=bad):
            self.assertError(self.c.get("/api/admin/reviews"), 503, "REVIEW_STORE_NOT_CONFIGURED")


class AccountOutageTest(Base):
    def test_delete_account_keeps_its_own_error(self):
        client = httpx.Client(transport=httpx.MockTransport(OUTAGES["read_timeout"]))
        self.app.dependency_overrides[account.get_account_admin] = lambda: account.AccountAdmin("https://x.supabase.co", "k", client=client)
        self.assertError(self.c.request("DELETE", "/api/me/account", json={"confirm": "탈퇴"}), 502, "ACCOUNT_DELETE_FAILED")


class LoginKeyOutageTest(Base):
    """로그인 확인 키(JWKS) 주소가 200으로 점검 화면·빈 키 목록을 줄 때."""

    def test_broken_jwks_is_503(self):
        del self.app.dependency_overrides[get_current_user]
        self.app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, SUPABASE_URL="https://x.supabase.co")
        for exc in (json.JSONDecodeError("bad", "<html>", 0), jwt.PyJWKSetError(SECRET)):
            with self.subTest(exc=type(exc).__name__), mock.patch("api.dependencies.auth.signing_key", side_effect=exc):
                r = self.c.get("/api/me/alerts", headers={"Authorization": "Bearer a.b.c"})
                self.assertError(r, 503, "AUTH_UNAVAILABLE")


class LoginMethodsOutageTest(unittest.TestCase):
    def test_cut_or_odd_answer_falls_back_to_email(self):
        import http.client

        from api.routers import me

        for body in (mock.Mock(side_effect=http.client.IncompleteRead(b"")), mock.Mock(return_value=b"[]")):
            answer = mock.MagicMock()
            answer.__enter__.return_value.read = body
            with mock.patch("urllib.request.urlopen", return_value=answer):
                self.assertEqual(me.providers("https://outage.example", "k"), ["email"])


class GraphOutageTest(unittest.TestCase):
    def test_pool_timeout_is_graph_unavailable(self):
        """Aura가 멈춰 연결이 모두 물리면 드라이버가 ServiceUnavailable이 아닌 풀 대기 시간 초과를 낸다."""
        from neo4j.exceptions import ConnectionAcquisitionTimeoutError

        from api.repositories.graph import GraphUnavailable, Neo4jGraphRepository

        repo = Neo4jGraphRepository.__new__(Neo4jGraphRepository)
        repo._db, repo._timeout = None, 1
        repo._driver = mock.Mock()
        repo._driver.session.side_effect = ConnectionAcquisitionTimeoutError(SECRET)
        for call in (lambda: repo._read("RETURN 1"), lambda: repo.read_cypher("RETURN 1")):
            with self.assertRaises(GraphUnavailable):
                call()


class UnexpectedErrorTest(Base):
    def setUp(self):
        super().setUp()

        @self.app.get("/_test/{item_id}/boom")
        def _boom(item_id: str):
            raise KeyError(SECRET)

    def test_common_shape_without_internals(self):
        with self.assertLogs("jiwongak.error", "ERROR") as logs:
            self.assertError(self.c.get("/_test/user-7/boom"), 500, "INTERNAL_ERROR")
        line = "\n".join(logs.output)
        self.assertIn("KeyError", line)
        self.assertIn("/_test/{item_id}/boom", line)
        self.assertNotIn(SECRET, line)
        self.assertNotIn("user-7", line)

    def test_exception_still_reaches_the_server_log(self):
        with self.assertRaises(KeyError):
            TestClient(self.app).get("/_test/1/boom")

    def test_existing_errors_are_unchanged(self):
        self.assertEqual(self.c.get("/api/none").json(), {"detail": "Not Found"})
        r = self.c.put("/api/me/alerts", json={"deadline_days": 99})
        self.assertEqual(r.status_code, 422)
        self.assertIsInstance(r.json()["detail"], list)

    def test_metrics_count_storage_outage_as_503(self):
        self.app.dependency_overrides[deps.get_review_store] = lambda: SupabaseReviewQueueStore(self.server.rest(), Path("svc"))
        self.c.get("/api/admin/reviews")
        self.assertIn(b'route="/api/admin/reviews",status="503"', self.app.state.metrics.render())


if __name__ == "__main__":
    unittest.main()
