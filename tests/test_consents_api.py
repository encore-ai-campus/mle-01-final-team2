"""필수 동의(WBS F1.3) 시험: 동의 전에는 /api/me 저장 기능이 막히고, 탈퇴·지우기·동의 화면은 열려 있는지. 네트워크 없이 돈다.

실행: python -m unittest tests.test_consents_api -v
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.dependencies.consent import CONSENT_VERSION, agreed  # noqa: E402
from api.main import create_app  # noqa: E402
from api.routers import alerts  # noqa: E402
from tests.test_alerts_api import A  # noqa: E402
from tests.test_chat_threads_api import TURN, FakeThreadsDb  # noqa: E402

OK = {"terms": True, "privacy": True, "version": CONSENT_VERSION}


def code(r) -> str:
    return r.json()["detail"]["error"]["code"]


class ConsentsApiTest(unittest.TestCase):
    def setUp(self):
        agreed.clear()
        self.addCleanup(agreed.clear)
        self.app = create_app()
        self.db = FakeThreadsDb()
        self.db.tables["consents"] = []  # 가입만 하고 아직 동의하지 않은 사용자
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(A, "user")
        self.app.dependency_overrides[alerts.get_alert_db] = lambda: self.db
        self.app.dependency_overrides[alerts.get_notice_meta] = lambda: (lambda nid: None)
        self.c = TestClient(self.app)

    def test_everything_that_reads_or_writes_is_blocked_before_consent(self):
        calls = [("GET", "/api/me/saved-notices", None), ("PUT", "/api/me/saved-notices/KSTARTUP:1", None),
                 ("PATCH", "/api/me/saved-notices/KSTARTUP:1", {"memo": "x"}), ("GET", "/api/me/alerts", None),
                 ("PUT", "/api/me/alerts", {"email_enabled": True}), ("GET", "/api/me/condition", None),
                 ("PUT", "/api/me/condition", {"form": {}}), ("GET", "/api/me/chat-threads", None),
                 ("PUT", "/api/me/chat-threads/t1", {"turns": [TURN]})]
        for method, path, body in calls:
            with self.subTest(path=path, method=method):
                r = self.c.request(method, path, json=body)
                self.assertEqual((r.status_code, code(r)), (403, "CONSENT_REQUIRED"))
        self.assertEqual({op for op, _, _ in self.db.calls}, {"select"})  # 아무것도 쓰지 않았다

    def test_deleting_my_data_and_me_stay_open(self):
        self.assertEqual(self.c.get("/api/me").status_code, 200)
        for path in ("/api/me/saved-notices/KSTARTUP:1", "/api/me/condition", "/api/me/chat-threads", "/api/me/chat-threads/t1"):
            self.assertEqual(self.c.delete(path).status_code, 200, path)

    def test_agree_then_use(self):
        self.assertTrue(self.c.get("/api/me/consents").json()["required"])
        d = self.c.put("/api/me/consents", json=OK).json()
        self.assertEqual((d["required"], d["agreed_version"], d["store_conversations"]), (False, CONSENT_VERSION, False))
        self.assertEqual(self.c.get("/api/me/saved-notices").status_code, 200)

    def test_refusing_a_required_item_saves_nothing(self):
        for part in ({"terms": False}, {"privacy": False}):
            r = self.c.put("/api/me/consents", json={**OK, **part})
            self.assertEqual((r.status_code, code(r)), (422, "CONSENT_REQUIRED"))
        self.assertEqual(self.db.tables["consents"], [])

    def test_existing_member_is_asked_once_and_optional_consents_stay(self):
        self.db.tables["consents"] = [{"user_id": A, "terms": False, "privacy": False, "store_documents": True, "store_conditions": True}]
        self.assertTrue(self.c.get("/api/me/consents").json()["required"])
        d = self.c.put("/api/me/consents", json=OK).json()
        self.assertEqual((d["store_documents"], d["store_conditions"]), (True, True))
        self.assertFalse(self.c.get("/api/me/consents").json()["required"])

    def test_old_text_version_asks_again(self):
        self.db.tables["consents"] = [{"user_id": A, "terms": True, "privacy": True, "terms_version": "2026-01-01"}]
        self.assertEqual(code(self.c.get("/api/me/alerts")), "CONSENT_REQUIRED")
        r = self.c.put("/api/me/consents", json={**OK, "version": "2026-01-01"})
        self.assertEqual((r.status_code, code(r)), (409, "CONSENT_VERSION_CHANGED"))

    def test_chat_history_is_optional(self):
        self.c.put("/api/me/consents", json={**OK, "store_conversations": False})
        r = self.c.put("/api/me/chat-threads/t1", json={"turns": [TURN]})
        self.assertEqual((r.status_code, code(r)), (403, "CHAT_STORE_OFF"))
        self.assertEqual(self.c.get("/api/me/chat-threads").status_code, 200)
        self.assertEqual(self.c.put("/api/me/saved-notices/KSTARTUP:1").status_code, 200)  # 거절해도 다른 기능은 쓴다
        self.c.put("/api/me/consents", json={**OK, "store_conversations": True})
        self.assertEqual(self.c.put("/api/me/chat-threads/t1", json={"turns": [TURN]}).status_code, 200)

    def test_storage_failure_is_not_read_as_refusal(self):
        self.db.fail = True
        r = self.c.get("/api/me/saved-notices")
        self.assertEqual((r.status_code, code(r)), (503, "ALERTS_UNAVAILABLE"))

    def test_web_shows_the_same_version(self):
        src = (ROOT / "web" / "lib" / "consent.ts").read_text(encoding="utf-8")
        self.assertEqual(re.search(r'CONSENT_VERSION = "([^"]+)"', src).group(1), CONSENT_VERSION)


if __name__ == "__main__":
    unittest.main()
