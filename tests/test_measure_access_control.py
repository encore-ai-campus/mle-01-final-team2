"""접근 권한 측정 도구가 구멍을 실제로 잡는지 본다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_measure_access_control -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from api.dependencies import auth
from tools import measure_access_control as m


class MeasureAccessControlTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(auth, "_jwks")
        p.start().return_value.get_signing_key_from_jwt.return_value.key = m.KEY.public_key()
        self.addCleanup(p.stop)
        self.app, self.db = m.build(Path(tmp.name))
        self.c = TestClient(self.app, raise_server_exceptions=False)

    def test_current_code_blocks_all(self):
        r = m.access(self.app, self.c)
        self.assertEqual(r["not_blocked"], [])
        self.assertGreaterEqual(r["routes"]["admin"], 6)
        self.assertGreaterEqual(r["routes"]["reviewer"], 5)  # 검수자에게 연 경로(2026-12-23, 전에는 관리자 11개)
        self.assertEqual(r["control"]["allowed"], r["control"]["n"])

    def test_no_cross_user_leak(self):
        r = m.cross_user(self.c, self.db)
        self.assertEqual((r["leaked"], r["changed"], r["control_owner_sees_own"]), (0, 0, "4/4"))

    def test_detects_missing_admin_check(self):
        self.app.dependency_overrides[auth.require_admin] = lambda: auth.CurrentUser(m.A, "admin")
        self.assertTrue(m.access(self.app, self.c)["not_blocked"])

    def test_detects_missing_user_filter(self):
        with mock.patch("tests.test_alerts_api._match", return_value=True), mock.patch("tests.test_chat_threads_api._match", return_value=True):
            r = m.cross_user(self.c, self.db)
        self.assertGreater(r["leaked"], 0)
        self.assertGreater(r["changed"], 0)


if __name__ == "__main__":
    unittest.main()
