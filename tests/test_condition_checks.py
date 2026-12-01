"""E-02 `POST /api/eligibility/{notice_id}` 조건별 검증표 시험. 가짜 판정 서비스를 쓴다.

실행: python -m unittest tests.test_condition_checks -v
"""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings"))

RESULT = {"notice_id": "N:1", "verdict": "NEEDS_CHECK", "structured": "UNKNOWN", "reasons": ["UNKNOWN_CONDITION"], "conditions": [
    {"cond_id": "C1", "attribute": "region", "status": "SATISFIED", "strength": "hard", "reason": "서울 안", "evidence": "서울 소재", "path": ["a", "b"], "flags": []},
    {"cond_id": "C2", "attribute": "business_age", "status": "SATISFIED", "strength": "hard", "reason": "7년 이내", "evidence": "창업 7년 이내", "path": None, "flags": []},
    {"cond_id": "C3", "attribute": "founder_age", "status": "UNKNOWN", "strength": "hard", "reason": "나이 모름", "evidence": "만 39세 이하", "path": None, "flags": []},
    {"cond_id": "C4", "attribute": "certification", "status": "UNKNOWN", "strength": "soft", "reason": "규칙 없음", "evidence": "벤처기업", "path": None, "flags": ["gold"]},
]}


class ChecksTest(unittest.TestCase):
    def test_value_source(self):
        from api.services.condition_checks import checks

        out = checks(RESULT, {"region": "REGION:1100000000", "business_start_date": "2024-01-01"})
        src = {r["cond_id"]: r["my_value"]["source"] for r in out["checks"]}
        self.assertEqual(src, {"C1": "INPUT", "C2": "DERIVED", "C3": "MISSING", "C4": "MISSING"})
        self.assertEqual(out["by_result"], {"SATISFIED": 2, "UNKNOWN": 2})
        self.assertEqual(out["checks"][0]["evidence"]["text"], "서울 소재")
        self.assertEqual(out["checks"][0]["required"]["label"], "서울 소재")
        self.assertEqual(out["checks"][0]["reason"], "서울 안")

    def test_direct_input_wins_over_derived(self):
        from api.services.condition_checks import my_value

        self.assertEqual(my_value("business_age", {"business_age_years": 3, "business_start_date": "2020-01-01"})["source"], "INPUT")
        self.assertEqual(my_value("business_type", {"sme_status": "certified"}), {"value": "certified", "source": "DERIVED", "field": "sme_status"})

    def test_g2_empty_list_means_none_only_for_types(self):
        from api.services.condition_checks import my_value

        self.assertEqual(my_value("certification", {"certifications": []})["source"], "INPUT")  # '해당 없음'
        self.assertEqual(my_value("certification", {"certifications": None})["source"], "MISSING")
        self.assertEqual(my_value("business_type", {"business_types": ["협동조합"], "sme_status": "certified"})["source"], "INPUT")
        self.assertEqual(my_value("applicant_type", {"applicant_type": []})["source"], "MISSING")
        self.assertEqual(my_value("revenue", {"revenue_krw": 3e8})["source"], "INPUT")


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(uv sync)")
class ChecksApiTest(unittest.TestCase):
    def test_post_returns_checks_and_404(self):
        from fastapi.testclient import TestClient

        from api.core.config import Settings, get_settings
        from api.dependencies import get_eligibility_service
        from api.main import create_app
        from api.schemas.eligibility import EligibilityResponse
        from api.services.eligibility import NoticeNotFound

        def judge_notice(notice_id, profile):
            if notice_id != "N:1":
                raise NoticeNotFound(notice_id)
            return EligibilityResponse(evaluated=1, candidates=1, counts={"NEEDS_CHECK": 1}, results=[RESULT], input_layer="cleaned")

        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_DEV_AUTH=True)
        app.dependency_overrides[get_eligibility_service] = lambda: SimpleNamespace(_engine=SimpleNamespace(notices=[]), judge_notice=judge_notice)
        c = TestClient(app)
        r = c.post("/api/eligibility/N:1", json={"profile": {"region": "REGION:1100000000"}})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["result"]["verdict"], "NEEDS_CHECK")
        self.assertEqual(body["checks"][0]["my_value"]["source"], "INPUT")
        self.assertIn("disclaimer", body["meta"])
        self.assertEqual(c.post("/api/eligibility/N:2", json={"profile": {}}).status_code, 404)
        self.assertTrue(body["evaluation_id"].startswith("ev_"))


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(uv sync)")
class InputGuardTest(unittest.TestCase):
    """판정·목록 API 검색어도 챗봇과 같은 입력 가드(식별 정보·지시 주입)를 거친다"""

    def test_search_text_is_guarded(self):
        from fastapi.testclient import TestClient

        from api.core.config import Settings, get_settings
        from api.dependencies import get_eligibility_service, get_notice_service
        from api.main import create_app

        def boom(*_a, **_k):
            raise AssertionError("가드에 걸린 요청은 서비스까지 가면 안 된다")

        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_DEV_AUTH=True)
        app.dependency_overrides[get_eligibility_service] = lambda: SimpleNamespace(judge=boom)
        app.dependency_overrides[get_notice_service] = lambda: SimpleNamespace(list=boom)
        c = TestClient(app)
        r = c.post("/api/eligibility", json={"profile": {}, "question": "제 번호는 010-1234-5678"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (422, "PII_BLOCKED"))
        self.assertNotIn("5678", r.text)
        r = c.get("/api/notices", params={"q": "123-45-67890"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (422, "PII_BLOCKED"))


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(uv sync)")
class EvaluationIdTest(unittest.TestCase):
    """X-5: 저장 없는 결정적 evaluation_id + 메모리 캐시. E-02 GET·E-03·E-04·N-03이 같은 ID로 같은 판정을 본다"""

    def setUp(self):
        from fastapi.testclient import TestClient

        from api.core.config import Settings, get_settings
        from api.dependencies import get_eligibility_service, get_notice_service
        from api.main import create_app
        from api.schemas.eligibility import EligibilityResponse
        from api.services.eligibility import NoticeNotFound

        def verdict(profile):
            age = profile.founder_age
            c3 = {**RESULT["conditions"][2], "status": "UNKNOWN" if age is None else ("SATISFIED" if age <= 39 else "UNSATISFIED")}
            conds = [RESULT["conditions"][0], RESULT["conditions"][1], c3]
            v = "NOT_ELIGIBLE" if c3["status"] == "UNSATISFIED" else "NEEDS_CHECK"
            return {**RESULT, "verdict": v, "conditions": conds}

        def judge_notice(notice_id, profile):
            if notice_id != "N:1":
                raise NoticeNotFound(notice_id)
            return EligibilityResponse(evaluated=1, candidates=1, counts={}, results=[verdict(profile)], input_layer="cleaned")

        def judge(req):
            return EligibilityResponse(evaluated=1, candidates=1, counts={}, results=[verdict(req.profile)], input_layer="cleaned")

        section = SimpleNamespace(chunk_id="N:1#c0", section="eligibility_api", text="공고 대상: 서울 소재 기업, 창업 7년 이내")
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_DEV_AUTH=True)
        app.dependency_overrides[get_eligibility_service] = lambda: SimpleNamespace(
            _engine=SimpleNamespace(notices=[]), judge_notice=judge_notice, judge=judge)
        app.dependency_overrides[get_notice_service] = lambda: SimpleNamespace(
            get=lambda nid: SimpleNamespace(sections=[section]) if nid == "N:1" else None)
        self.c = TestClient(app)

    def test_same_profile_same_id_and_get_flow(self):
        p = {"region": "REGION:1100000000"}
        a = self.c.post("/api/eligibility", json={"profile": p}).json()["evaluation_id"]
        b = self.c.post("/api/eligibility/N:1", json={"profile": p}).json()["evaluation_id"]
        self.assertEqual(a, b)  # 결정적 ID: 목록과 상세가 같은 판정
        r = self.c.get("/api/eligibility/N:1", params={"evaluation_id": a})
        self.assertEqual((r.status_code, r.json()["checks"][0]["my_value"]["source"]), (200, "INPUT"))
        path = self.c.get("/api/eligibility/N:1/path", params={"evaluation_id": a}).json()
        self.assertEqual([s["step"] for s in path["steps"]], ["INPUT", "CONCEPT", "DEFINITION_LAW", "EVALUATE", "COMBINE"])
        spans = {s["cond_id"]: s for s in self.c.get("/api/notices/N:1/spans", params={"evaluation_id": a}).json()["spans"]}
        self.assertTrue(spans["C1"]["found"])
        self.assertEqual(spans["C1"]["start"], len("공고 대상: "))
        self.assertFalse(spans["C3"]["found"])  # 원문에 없는 근거는 위치 없음
        r = self.c.get("/api/eligibility/N:1", params={"evaluation_id": "ev_unknown"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (410, "EVALUATION_EXPIRED"))

    def test_clarify_twice_then_limit(self):
        a = self.c.post("/api/eligibility/N:1", json={"profile": {"region": "REGION:1100000000"}}).json()["evaluation_id"]
        r = self.c.post("/api/eligibility/clarify", json={"evaluation_id": a, "notice_id": "N:1", "answers": {}}).json()
        self.assertEqual(r["next_questions"][0]["field"], "birth_date")  # 모르는 필수 조건(대표자 나이)을 묻는다
        r2 = self.c.post("/api/eligibility/clarify", json={"evaluation_id": r["evaluation_id"], "notice_id": "N:1",
                                                          "answers": {"founder_age": 45}}).json()
        self.assertEqual((r2["ask_count"], r2["changed_fields"], r2["after"]["verdict"]), (2, ["founder_age"], "NOT_ELIGIBLE"))
        self.assertEqual(r2["parent_evaluation_id"], r["evaluation_id"])
        r3 = self.c.post("/api/eligibility/clarify", json={"evaluation_id": r2["evaluation_id"], "notice_id": "N:1", "answers": {}})
        self.assertEqual(r3.status_code, 409)
        bad = self.c.post("/api/eligibility/clarify", json={"evaluation_id": a, "notice_id": "N:1", "answers": {"phone": "x"}})
        self.assertEqual(bad.status_code, 422)


class LimiterTest(unittest.TestCase):
    def test_injection_limit(self):
        from api.core.ratelimit import InjectionLimiter

        t = [0.0]
        lim = InjectionLimiter(limit=3, window_min=10, now=lambda: t[0])
        for _ in range(3):
            self.assertFalse(lim.blocked("u"))
            lim.record("u")
        self.assertTrue(lim.blocked("u"))
        self.assertFalse(lim.blocked("v"))  # 다른 사용자는 영향 없음
        t[0] = 601
        self.assertFalse(lim.blocked("u"))  # 창이 지나면 풀린다


if __name__ == "__main__":
    unittest.main()
