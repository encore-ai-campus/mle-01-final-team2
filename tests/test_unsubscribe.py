"""메일 수신 거부(토큰·API·메일 헤더) 시험. 네트워크 없이 돈다.

실행: python -m unittest tests.test_unsubscribe -v
"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from pydantic import SecretStr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.core.config import get_settings  # noqa: E402
from api.core.unsubscribe import make_token, read_token, secret_from  # noqa: E402
from api.main import create_app  # noqa: E402
from api.routers import alerts  # noqa: E402
from tests.test_alerts_api import A, B, FakeDb  # noqa: E402
from tools import send_alerts  # noqa: E402

KEY = "test-secret"


class TokenTest(unittest.TestCase):
    def test_roundtrip_and_tamper(self):
        t = make_token(A, KEY)
        self.assertEqual(read_token(t, KEY), A)
        self.assertIsNone(read_token(t, "other"))                       # 다른 키
        self.assertIsNone(read_token(t.replace(A, B), KEY))             # 남의 ID로 바꿔치기
        self.assertIsNone(read_token(t[:-2] + "AA", KEY))               # 서명 바꿈
        for bad in (None, "", "preview", "x.y", A, "a" * 200):
            self.assertIsNone(read_token(bad, KEY))
        self.assertIsNone(read_token(t, None))

    def test_secret_prefers_dedicated_key(self):
        self.assertEqual(secret_from({"ALERT_UNSUBSCRIBE_SECRET": " a ", "SUPABASE_SECRET_KEY": "b"}), "a")
        self.assertEqual(secret_from({"ALERT_UNSUBSCRIBE_SECRET": "", "SUPABASE_SECRET_KEY": "b"}), "b")
        self.assertIsNone(secret_from({}))


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.db = FakeDb()
        self.db.tables["alert_settings"] = [
            {"user_id": A, "email_enabled": True, "deadline_days": 3, "new_notices": True, "consent_at": "2026-12-01T00:00:00+00:00"},
            {"user_id": B, "email_enabled": True, "deadline_days": 3, "new_notices": False, "consent_at": "2026-12-01T00:00:00+00:00"}]
        self.app.dependency_overrides[alerts.get_alert_db] = lambda: self.db
        self.app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
            alert_unsubscribe_secret=None, supabase_secret_key=SecretStr(KEY))
        self.c = TestClient(self.app)

    def row(self, uid):
        return next(r for r in self.db.tables["alert_settings"] if r["user_id"] == uid)

    def test_valid_link_turns_off_only_that_user(self):
        r = self.c.post(f"/api/alerts/unsubscribe?t={make_token(A, KEY)}", data={"List-Unsubscribe": "One-Click"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"unsubscribed": True})
        self.assertFalse(self.row(A)["email_enabled"])
        self.assertIsNone(self.row(A)["consent_at"])
        self.assertTrue(self.row(B)["email_enabled"])
        self.assertEqual(self.c.post(f"/api/alerts/unsubscribe?t={make_token(A, KEY)}").status_code, 200)  # 두 번 눌러도 같다

    def test_bad_link_changes_nothing(self):
        for t in ("preview", make_token(A, "other"), make_token(A, KEY).replace(A, B)):
            r = self.c.post(f"/api/alerts/unsubscribe?t={t}")
            self.assertEqual(r.status_code, 400)
            self.assertEqual(r.json()["detail"]["error"]["code"], "INVALID_UNSUBSCRIBE_LINK")
        self.assertTrue(self.row(A)["email_enabled"] and self.row(B)["email_enabled"])

    def test_get_does_not_unsubscribe(self):
        self.assertIn(self.c.get(f"/api/alerts/unsubscribe?t={make_token(A, KEY)}").status_code, (404, 405))
        self.assertTrue(self.row(A)["email_enabled"])


class MailTest(unittest.TestCase):
    def test_deliver_adds_link_and_headers(self):
        sent = []
        db = FakeDb()
        db.tables["alert_deliveries"] = []
        item = {"user_id": A, "DEADLINE": [], "NEW_NOTICE": [{"notice_id": "BIZINFO:PBLN_1", "title": "청년 창업",
                                                              "application_end": "2026-12-10"}]}
        send_alerts.deliver([item], db, lambda uid: "a@example.com",
                            lambda to, subj, text, html=None, headers=None: sent.append((text, html, headers)),
                            datetime(2026, 12, 3, tzinfo=timezone.utc), "https://jiwongak.site",
                            send_alerts.unsub_links("https://jiwongak.site", KEY))
        text, html, headers = sent[0]
        t = make_token(A, KEY)
        self.assertIn(f"메일 알림 끄기: https://jiwongak.site/unsubscribe?t={t}", text)
        self.assertIn(f'href="https://jiwongak.site/unsubscribe?t={t}"', html)
        self.assertEqual(headers, [{"Name": "List-Unsubscribe", "Value": f"<https://jiwongak.site/api/alerts/unsubscribe?t={t}>"},
                                   {"Name": "List-Unsubscribe-Post", "Value": "List-Unsubscribe=One-Click"}])

    def test_no_site_or_key_means_no_link(self):
        self.assertIsNone(send_alerts.unsub_links(None, KEY)(A))
        self.assertIsNone(send_alerts.unsub_links("https://x", None)(A))
        self.assertIsNone(send_alerts.unsub_links("https://x", KEY)("preview"))


if __name__ == "__main__":
    unittest.main()
