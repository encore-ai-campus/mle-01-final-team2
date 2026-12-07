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

    def test_invalid_clarify_answers_return_422_without_consuming_attempt(self):
        from unittest import mock
        from fastapi.testclient import TestClient
        from api.services.evaluations import EvaluationCache
        from api.routers import eligibility as router

        cache = EvaluationCache()
        client = TestClient(self.c.app, raise_server_exceptions=False)
        with mock.patch.object(router, 'get_cache', return_value=cache):
            eid = client.post('/api/eligibility/N:1', json={'profile': {}}).json()['evaluation_id']
            cases = [{'founder_age': -1}, {'founder_age': 121}, {'founder_age': 3.5},
                     {'business_age_years': 'bad-age'}, {'birth_date': 'bad-date'},
                     {'business_start_date': 'bad-date'}, {'sme_status': 'bad-status'}, {'region': []},
                     {'founder_age': True}, {'business_age_years': False},
                     {'employees': True}, {'revenue_krw': False},
                     {'business_age_years': 'Infinity'}, {'revenue_krw': 'NaN'}]
            for answers in cases:
                with self.subTest(field=next(iter(answers))):
                    with mock.patch.object(cache, 'put', wraps=cache.put) as put, mock.patch.object(router, '_judge', wraps=router._judge) as judge:
                        response = client.post('/api/eligibility/clarify', json={'evaluation_id': eid, 'notice_id': 'N:1', 'answers': answers})
                        self.assertEqual(response.status_code, 422, response.text)
                        error = response.json()['detail']['error']
                        self.assertEqual(error['code'], 'INVALID_PROFILE')
                        self.assertEqual(error['fields'], list(answers))
                        self.assertNotIn('bad-', response.text)
                        put.assert_not_called()
                        judge.assert_not_called()
            response = client.post('/api/eligibility/clarify', json={'evaluation_id': eid, 'notice_id': 'N:1', 'answers': {'founder_age': 45}})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['ask_count'], 1)
            self.assertEqual(response.json()['after']['verdict'], 'NOT_ELIGIBLE')

    def test_failed_clarify_judgment_does_not_publish_child_record(self):
        from unittest import mock
        from fastapi import HTTPException
        from api.services.evaluations import EvaluationCache
        from api.routers import eligibility as router

        cache = EvaluationCache()
        with mock.patch.object(router, 'get_cache', return_value=cache):
            eid = self.c.post('/api/eligibility/N:1', json={'profile': {}}).json()['evaluation_id']
            with mock.patch.object(cache, 'put', wraps=cache.put) as put, mock.patch.object(router, '_judge', side_effect=[RESULT, HTTPException(404, 'test missing notice')]):
                response = self.c.post('/api/eligibility/clarify', json={'evaluation_id': eid, 'notice_id': 'N:1', 'answers': {'founder_age': 45}})
                self.assertEqual(response.status_code, 404)
                put.assert_not_called()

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



class ReasoningCompositionTest(unittest.TestCase):
    """Real evaluator results must survive explanation formatting unchanged."""

    def evaluate(self, *, options=None, reviewed=True, strength="hard", **profile):
        from dataclasses import asdict
        from datetime import date
        from tools.graphrag.evaluator import Profile, evaluate_notice, parse_business_age_options

        notice = {"notice_id": "N", "text_requirements": "reviewed" if reviewed else "unreviewed",
                  "conditions": [{"cond_id": "age", "attribute": "business_age", "strength": strength,
                                  "value": parse_business_age_options(options or "3년미만")}]}
        result = evaluate_notice(notice, Profile(**profile), None, today=date(2026, 12, 7))
        return {**result, "conditions": [asdict(c) for c in result["conditions"]]}

    def test_or_satisfied_despite_one_failed_hard_leaf(self):
        from api.services.condition_checks import reasoning_path

        result = self.evaluate(options="예비창업자,3년미만", pre_founder=True)
        self.assertEqual(result["verdict"], "ELIGIBLE")
        self.assertIn("UNSATISFIED", [c["status"] for c in result["conditions"]])
        from api.schemas.eligibility import EligibilityResponse

        response = EligibilityResponse(evaluated=1, candidates=1, counts={}, results=[result], input_layer="cleaned")
        serialized = response.results[0].model_dump()
        self.assertEqual(serialized["requirements"], result["requirements"])
        combine = reasoning_path(serialized, {})["steps"][-1]
        self.assertEqual(combine["requirements"], result["requirements"])
        self.assertEqual(combine["requirements"][0]["logic"], "OR")
        self.assertEqual(combine["requirements"][0]["status"], "SATISFIED")
        self.assertNotIn("조건 하나라도 미충족", combine["rule"])

    def test_other_outcomes_are_preserved(self):
        from api.services.condition_checks import reasoning_path

        for kwargs, expected in [({"business_age_years": 9}, "NOT_ELIGIBLE"),
                                 ({}, "NEEDS_CHECK"),
                                 ({"business_age_years": 9, "strength": "soft"}, "NEEDS_CHECK"),
                                 ({"business_age_years": 1, "reviewed": False}, "NEEDS_CHECK"),
                                 ({"business_age_years": 1}, "ELIGIBLE")]:
            with self.subTest(kwargs=kwargs):
                result = self.evaluate(**kwargs)
                self.assertEqual(result["verdict"], expected)
                path = reasoning_path(result, {})
                combine = path["steps"][-1]
                self.assertEqual(path["verdict"], expected)
                self.assertEqual(combine["verdict"], expected)
                self.assertEqual(combine["reason_codes"], result["reasons"])
                self.assertEqual(combine["requirements"], result["requirements"])
                self.assertEqual([c["result"] for c in path["steps"][-2]["conditions"]],
                                 [c["status"] for c in result["conditions"]])

    @unittest.skipUnless(HAS_DEPS, "API dependencies unavailable")
    def test_or_requirement_survives_post_and_path_endpoints(self):
        from fastapi.testclient import TestClient
        from api.core.config import Settings, get_settings
        from api.dependencies import get_eligibility_service
        from api.main import create_app
        from api.schemas.eligibility import EligibilityResponse

        result = self.evaluate(options="예비창업자,3년미만", pre_founder=True)
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_DEV_AUTH=True)
        app.dependency_overrides[get_eligibility_service] = lambda: SimpleNamespace(
            judge_notice=lambda *_args: EligibilityResponse(
                evaluated=1, candidates=1, counts={}, results=[result], input_layer="cleaned"))
        client = TestClient(app)
        response = client.post("/api/eligibility/N", json={"profile": {"pre_founder": True}})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["result"]["requirements"], result["requirements"])
        path = client.get("/api/eligibility/N/path", params={"evaluation_id": body["evaluation_id"]})
        self.assertEqual(path.status_code, 200)
        combine = path.json()["steps"][-1]
        self.assertEqual(combine["verdict"], "ELIGIBLE")
        self.assertEqual(combine["requirements"], result["requirements"])

    def test_legacy_result_without_requirements(self):
        from api.services.condition_checks import reasoning_path

        self.assertEqual(reasoning_path(RESULT, {})["steps"][-1]["requirements"], [])


class GraphPathSnapshotTest(unittest.TestCase):
    """Highlight and broken flags must use the same single region lookup."""

    def repo(self, targets, paths):
        from api.repositories.graph import Neo4jGraphRepository

        class Fake(Neo4jGraphRepository):
            def __init__(self):
                self.calls = []

            def _read(self, *_args, **_kwargs):
                return [{"notice": {"notice_id": "N"}, "req": {"req_id": "R", "logic": "OR"},
                         "cond": {"cond_id": f"C{i}", "attribute": "region"},
                         "concept": {"concept_id": target}} for i, target in enumerate(targets)]

            def region_paths(self, user, requested):
                self.calls.append((user, list(requested)))
                return {k: v for k, v in paths.items() if k in requested}

            def definitions(self, _ids):
                return []

        return Fake()

    def test_single_lookup_for_repeated_reachable_and_broken_targets(self):
        repo = self.repo(["A", "B", "A"], {"A": {"nodes": [{"id": "U", "name": "user"},
                                                                      {"id": "A", "name": "target"}],
                                                   "rels": ["WITHIN"]}})
        graph = repo.notice_subgraph("N", "U")
        self.assertEqual(repo.calls, [("U", ["A", "B", "A"])])
        nodes = {n["id"]: n for n in graph["nodes"]}
        self.assertTrue(nodes["U"]["user"])
        self.assertNotIn("broken", nodes["A"])
        self.assertTrue(nodes["B"]["broken"])
        self.assertIn({"from": "U", "to": "A", "type": "WITHIN", "highlight": True}, graph["edges"])

    def test_zero_hop_user_target(self):
        repo = self.repo(["U"], {"U": {"nodes": [{"id": "U", "name": "user"}], "rels": []}})
        graph = repo.notice_subgraph("N", "U")
        self.assertEqual(len(repo.calls), 1)
        user = next(n for n in graph["nodes"] if n["id"] == "U")
        self.assertTrue(user["user"])
        self.assertNotIn("broken", user)
        self.assertFalse(any(e.get("highlight") for e in graph["edges"]))

    def test_no_user_or_missing_notice_needs_no_path_lookup(self):
        for targets, user in [(["A"], None), ([], "U")]:
            with self.subTest(targets=targets, user=user):
                repo = self.repo(targets, {})
                repo.notice_subgraph("N", user)
                self.assertEqual(repo.calls, [])


if __name__ == "__main__":
    unittest.main()
