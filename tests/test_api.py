"""API 뼈대 시험. 실제 데이터 없이 가짜 판정 서비스를 넣어 돌린다.
실행: python -m unittest tests.test_api -v   (fastapi·httpx가 없으면 건너뛴다)
"""
import importlib.util
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings"))


class FakeService:
    def __init__(self):
        self.last = None

    def judge(self, req):
        from api.schemas.eligibility import EligibilityResponse

        self.last = req
        return EligibilityResponse(evaluated=2, candidates=1, counts={"NEEDS_CHECK": 1, "NOT_ELIGIBLE": 1}, input_layer="fake", results=[{
            "notice_id": "N:1", "verdict": "NEEDS_CHECK", "structured": "UNKNOWN", "reasons": ["MISSING_INPUT"], "score": None,
            "conditions": [{"cond_id": "N:1#C1", "attribute": "region", "status": "UNKNOWN", "strength": "hard", "reason": "지역 미입력"}]}])


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(pip install -r requirements-dev.txt)")
class TestApi(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        from api.dependencies import get_eligibility_service
        from api.dependencies.auth import CurrentUser, get_current_user
        from api.main import create_app

        self.fake = FakeService()
        app = create_app()
        app.dependency_overrides[get_eligibility_service] = lambda: self.fake
        app.dependency_overrides[get_current_user] = lambda: CurrentUser("test-user", "user")  # 로그인한 사용자로 부른다
        self.client = TestClient(app)

    def test_health(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "ok")

    def test_eligibility_keeps_missing_values_as_unknown(self):
        r = self.client.post("/api/eligibility", json={"profile": {"business_age_years": 3}})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self.fake.last.profile.region)  # 비운 값은 None(모름)으로 전달되고 기본값을 채우지 않는다
        body = r.json()
        self.assertEqual(body["results"][0]["verdict"], "NEEDS_CHECK")
        self.assertEqual(body["results"][0]["conditions"][0]["status"], "UNKNOWN")

    def test_unknown_profile_fields_are_rejected_before_judging(self):
        from unittest import mock
        from fastapi.testclient import TestClient

        fixture_response = self.fake.judge(None)
        client = TestClient(self.client.app, raise_server_exceptions=False)
        for url in ('/api/eligibility', '/api/eligibility/N:1'):
            for bad_key in ('business_age', 'residence', 'employee_count'):
                with self.subTest(url=url, key=bad_key):
                    with mock.patch.object(self.fake, 'judge', wraps=self.fake.judge) as judge, mock.patch.object(self.fake, 'judge_notice', create=True, return_value=fixture_response) as notice:
                        response = client.post(url, json={'profile': {'business_age_years': 2, bad_key: 9}})
                        self.assertEqual(response.status_code, 422, response.text)
                        errors = response.json()['detail']
                        self.assertTrue(any(e['loc'] == ['body', 'profile', bad_key] and e['type'] == 'extra_forbidden' for e in errors))
                        judge.assert_not_called()
                        notice.assert_not_called()

    def test_supported_profile_fields_and_explicit_empty_values_survive(self):
        profile = {'region': 'REGION:1100000000', 'business_age_years': 0, 'pre_founder': False,
                   'founder_age': 51, 'business_start_date': '2026-01-02', 'birth_date': '1975-01-01',
                   'sme_status': 'certified', 'sme_cert_valid_until': '2027-03-31',
                   'sme_facts': {'ksic': 'C', 'independence_ok': True},
                   'applicant_type': ['일반기업'], 'business_types': [], 'certifications': [],
                   'employees': 0, 'revenue_krw': 0}
        response = self.client.post('/api/eligibility', json={'profile': profile})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.fake.last.profile.model_dump(mode='json'), {**profile, 'fact_contract': None})
        for missing in ({}, {'business_age_years': None, 'founder_age': None}):
            with self.subTest(profile=missing):
                response = self.client.post('/api/eligibility', json={'profile': missing})
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(self.fake.last.profile.business_age_years)
                self.assertIsNone(self.fake.last.profile.founder_age)

    def test_chat_profile_rejects_unknown_fields_and_keeps_supported_inputs(self):
        from pydantic import ValidationError
        from api.schemas.chat import ChatRequest

        for bad_key in ('business_age', 'residence', 'employee_count'):
            with self.subTest(key=bad_key):
                with self.assertRaises(ValidationError) as caught:
                    ChatRequest(question='지원 자격 확인', profile={bad_key: 2})
                self.assertEqual(caught.exception.errors()[0]['loc'], ('profile', bad_key))
                self.assertEqual(caught.exception.errors()[0]['type'], 'extra_forbidden')
        for profile in ({}, {'business_age_years': 0, 'pre_founder': False}):
            with self.subTest(profile=profile):
                parsed = ChatRequest(question='지원 자격 확인', profile=profile)
                for key, value in profile.items():
                    self.assertEqual(getattr(parsed.profile, key), value)

    def test_boolean_and_nonfinite_numeric_profiles_are_rejected(self):
        import json
        from unittest import mock
        from fastapi.testclient import TestClient

        fixture_response = self.fake.judge(None)
        client = TestClient(self.client.app, raise_server_exceptions=False)
        for url in ('/api/eligibility', '/api/eligibility/N:1'):
            for field in ('business_age_years', 'founder_age', 'employees', 'revenue_krw'):
                for value in ('true', 'false', '1e309', '-1e309', '"Infinity"', '"NaN"'):
                    with self.subTest(url=url, field=field, value=value):
                        with mock.patch.object(self.fake, 'judge', wraps=self.fake.judge) as judge, mock.patch.object(self.fake, 'judge_notice', create=True, return_value=fixture_response) as notice:
                            body = '{"profile":{' + json.dumps(field) + ':' + value + '}}'
                            response = client.post(url, content=body, headers={'Content-Type': 'application/json'})
                            self.assertEqual(response.status_code, 422, response.text)
                            error = response.json()['detail']['error']
                            self.assertEqual(error['code'], 'INVALID_PROFILE')
                            self.assertEqual(error['fields'], [field])
                            judge.assert_not_called()
                            notice.assert_not_called()

    def test_settings_read_existing_env_names(self):
        import os
        from unittest import mock

        from api.core.config import Settings

        env = {"NEO4J_URI": "neo4j+s://example.databases.neo4j.io", "NEO4J_USERNAME": "u", "SUPABASE_URL": "https://x.supabase.co",
               "VLLM_BASE_URL": "https://pod-8000.proxy.runpod.net/v1", "VLLM_MODEL": "m"}
        with mock.patch.dict(os.environ, env, clear=True):
            s = Settings(_env_file=None)
        self.assertEqual((s.neo4j_uri, s.neo4j_user, s.supabase_url), (env["NEO4J_URI"], "u", env["SUPABASE_URL"]))
        self.assertTrue(s.llm_configured)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(Settings(_env_file=None).llm_configured)

    def test_health_reports_configuration_without_values(self):
        body = self.client.get("/health").json()
        self.assertEqual(set(body["configured"]), {"neo4j", "supabase", "llm"})
        self.assertTrue(all(isinstance(v, bool) for v in body["configured"].values()))

    def test_invalid_input_is_rejected(self):
        self.assertEqual(self.client.post("/api/eligibility", json={"profile": {"founder_age": -1}}).status_code, 422)
        self.assertEqual(self.client.post("/api/eligibility", json={"profile": {}, "source": "NARA"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
