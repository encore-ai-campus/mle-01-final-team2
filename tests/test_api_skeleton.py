"""기능 뼈대 시험: 아직 구현 전인 엔드포인트가 501과 명세 ID를 내는지, 인증 의존성이 막을 곳을 막는지 본다.
구현을 마친 엔드포인트는 STUBS에서 빼고 진짜 시험을 쓴다.
실행: python -m unittest tests.test_api_skeleton -v
"""
import importlib.util
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings"))

# (메서드, 경로, 명세 ID, 관리자 전용)
STUBS: list[tuple[str, str, str, bool]] = []  # 지금은 없다(M-03 EXTRACT 구현, FETCH·NORMALIZE는 tests/test_reprocess.py가 501을 본다)
# 구현을 마쳤지만 로그인은 필요한 판정 API(evaluation_id)
LOGIN_ONLY = [("GET", "/api/notices/N:1/spans?evaluation_id=ev_x"), ("GET", "/api/eligibility/N:1?evaluation_id=ev_x"),
              ("GET", "/api/eligibility/N:1/path?evaluation_id=ev_x"), ("POST", "/api/eligibility/clarify"),
              ("POST", "/api/admin/reprocess"), ("GET", "/api/admin/reprocess/rp_x")]


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(uv sync)")
class TestApiSkeleton(unittest.TestCase):
    def client(self, **env):
        from fastapi.testclient import TestClient

        from api.core.config import Settings, get_settings
        from api.main import create_app

        settings = Settings(_env_file=None, **env)
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: settings
        return TestClient(app)

    def test_stubs_return_501_with_spec_id(self):
        c = self.client(APP_ENV="local", APP_DEV_AUTH=True)
        for method, path, spec, admin in STUBS:
            with self.subTest(path=path):
                r = c.request(method, path, headers={"X-Dev-Role": "admin"} if admin else {})
                self.assertEqual(r.status_code, 501)
                err = r.json()["detail"]["error"]
                self.assertEqual((err["code"], err["spec"]), ("NOT_IMPLEMENTED", spec))

    def test_login_required_without_dev_auth(self):
        c = self.client(APP_ENV="local")
        for method, path, _, _ in STUBS:
            with self.subTest(path=path):
                self.assertEqual(c.request(method, path).status_code, 401)
        for method, path in LOGIN_ONLY:
            with self.subTest(path=path):
                self.assertEqual(c.request(method, path, json={} if method == "POST" else None).status_code, 401)
        for method, path in (("POST", "/api/chat"), ("POST", "/api/eligibility"), ("GET", "/api/graph/path?notice_id=N:1"),
                             ("GET", "/api/concepts"), ("GET", "/api/notices"), ("GET", "/api/me")):
            with self.subTest(path=path):  # 명세상 로그인이 필요한 사용자 API
                self.assertEqual(c.request(method, path, json={} if method == "POST" else None).status_code, 401)
        self.assertEqual(c.get("/api/auth/config").status_code, 200)  # 로그인 화면용 공개 설정
        c = self.client(APP_ENV="local", SUPABASE_URL="https://example.supabase.co")
        self.assertEqual(c.get("/api/me", headers={"Authorization": "Bearer x"}).status_code, 401)  # 서명 없는 토큰은 통과 못 한다

    def test_dev_auth_only_in_local(self):
        self.assertEqual(self.client(APP_ENV="prod", APP_DEV_AUTH=True).get("/api/me").status_code, 401)
        r = self.client(APP_ENV="local", APP_DEV_AUTH=True).get("/api/me")
        self.assertEqual((r.status_code, r.json()["role"], r.json()["dev"]), (200, "user", True))

    def test_admin_routes_need_admin_role(self):
        c = self.client(APP_ENV="local", APP_DEV_AUTH=True)
        r = c.get("/api/admin/status")
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (403, "ROLE_DENIED"))


if __name__ == "__main__":
    unittest.main()
