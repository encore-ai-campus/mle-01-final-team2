"""판정 ID(evaluation_id) 소유자 묶기 시험. 사용자 B는 사용자 A의 evaluation_id를 다시 쓸 수 없다(모르는 ID와 같이 410).

캐시는 (owner, evaluation_id)로 들고 있다(api/services/evaluations.py). 가짜 판정 서비스를 쓰고 네트워크 없이 돈다.
실행: python -m unittest tests.test_evaluation_ownership -v
"""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings"))

A = "00000000-0000-0000-0000-00000000000a"
B = "00000000-0000-0000-0000-00000000000b"
PROFILE = {"region": "REGION:1100000000"}


class CacheOwnerTest(unittest.TestCase):
    def setUp(self):
        from api.services.evaluations import EvaluationCache

        self.cache = EvaluationCache()

    def test_only_owner_can_get(self):
        ev = self.cache.put(PROFILE, "v1", owner=A)
        self.assertIs(self.cache.get(ev.evaluation_id, owner=A), ev)
        self.assertEqual(ev.owner, A)
        self.assertIsNone(self.cache.get(ev.evaluation_id, owner=B))
        self.assertIsNone(self.cache.get(ev.evaluation_id, owner=None))  # 익명도 남의 판정은 못 본다

    def test_anonymous_owner_is_its_own_bucket(self):
        ev = self.cache.put(PROFILE, "v1", owner=None)
        self.assertIs(self.cache.get(ev.evaluation_id, owner=None), ev)
        self.assertIsNone(self.cache.get(ev.evaluation_id, owner=A))

    def test_same_profile_same_id_but_separate_entries(self):
        a = self.cache.put(PROFILE, "v1", owner=A)
        a_child = self.cache.put({**PROFILE, "founder_age": 30}, "v1", owner=A, parent=a)
        b = self.cache.put(PROFILE, "v1", owner=B)
        self.assertEqual(a.evaluation_id, b.evaluation_id)  # ID는 결정적(같은 조건·같은 데이터 → 같은 ID)
        self.assertIsNot(a, b)
        self.assertEqual(self.cache.get(a_child.evaluation_id, owner=A).ask_count, 1)
        self.assertIsNone(self.cache.get(a_child.evaluation_id, owner=B))  # A의 되묻기 기록은 B에게 없다

    def test_parent_from_other_owner_is_refused(self):
        a = self.cache.put(PROFILE, "v1", owner=A)
        with self.assertRaises(ValueError):
            self.cache.put({**PROFILE, "founder_age": 30}, "v1", owner=B, parent=a)

    def test_owner_is_required(self):
        with self.assertRaises(TypeError):
            self.cache.put(PROFILE, "v1")  # owner를 빠뜨린 새 호출자가 생기면 바로 드러나게
        with self.assertRaises(TypeError):
            self.cache.get("ev_x")


@unittest.skipUnless(HAS_DEPS, "fastapi·httpx·pydantic-settings가 설치되지 않았다(uv sync)")
class EvaluationOwnerApiTest(unittest.TestCase):
    """E-02 GET·E-03·E-04·N-03 모두 내 판정만 꺼낸다. 남의 ID는 모르는 ID와 같은 410 EVALUATION_EXPIRED."""

    def setUp(self):
        from fastapi.testclient import TestClient

        from api.dependencies import get_eligibility_service, get_notice_service
        from api.dependencies.auth import CurrentUser, get_current_user
        from api.main import create_app
        from api.schemas.eligibility import EligibilityResponse
        from api.services import evaluations
        from api.services.eligibility import NoticeNotFound
        from tests.test_condition_checks import RESULT

        def verdict(profile):
            age = profile.founder_age
            c3 = {**RESULT["conditions"][2], "status": "UNKNOWN" if age is None else ("SATISFIED" if age <= 39 else "UNSATISFIED")}
            return {**RESULT, "conditions": [RESULT["conditions"][0], RESULT["conditions"][1], c3]}

        def judge_notice(notice_id, profile):
            if notice_id != "N:1":
                raise NoticeNotFound(notice_id)
            return EligibilityResponse(evaluated=1, candidates=1, counts={}, results=[verdict(profile)], input_layer="cleaned")

        def judge(req):
            return EligibilityResponse(evaluated=1, candidates=1, counts={}, results=[verdict(req.profile)], input_layer="cleaned")

        patcher = mock.patch.object(evaluations, "_cache", evaluations.EvaluationCache())  # 시험마다 빈 캐시
        patcher.start()
        self.addCleanup(patcher.stop)

        section = SimpleNamespace(chunk_id="N:1#c0", section="eligibility_api", text="공고 대상: 서울 소재 기업, 창업 7년 이내")
        self.users = {"A": CurrentUser(A, "user"), "B": CurrentUser(B, "user")}
        self.who = "A"
        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: self.users[self.who]
        app.dependency_overrides[get_eligibility_service] = lambda: SimpleNamespace(
            _engine=SimpleNamespace(notices=[]), judge_notice=judge_notice, judge=judge)
        app.dependency_overrides[get_notice_service] = lambda: SimpleNamespace(
            get=lambda nid: SimpleNamespace(sections=[section]) if nid == "N:1" else None)
        self.c = TestClient(app)

    def _reads(self, eid):
        """evaluation_id로 꺼내는 모든 경로(E-02 GET, E-03, N-03, E-04)."""
        return {
            "detail": self.c.get("/api/eligibility/N:1", params={"evaluation_id": eid}),
            "path": self.c.get("/api/eligibility/N:1/path", params={"evaluation_id": eid}),
            "spans": self.c.get("/api/notices/N:1/spans", params={"evaluation_id": eid}),
            "clarify": self.c.post("/api/eligibility/clarify", json={"evaluation_id": eid, "notice_id": "N:1", "answers": {}}),
        }

    def _error(self, r):
        return r.status_code, r.json()["detail"]["error"]["code"]

    def test_user_b_cannot_reuse_user_a_evaluation_id(self):
        eid = self.c.post("/api/eligibility", json={"profile": PROFILE}).json()["evaluation_id"]
        self.who = "B"
        unknown = {k: self._error(r) for k, r in self._reads("ev_000000000000000000000000").items()}
        stolen = {k: self._error(r) for k, r in self._reads(eid).items()}
        self.assertEqual(stolen, unknown)  # 남의 ID와 모르는 ID가 구분되지 않는다
        self.assertEqual(set(stolen.values()), {(410, "EVALUATION_EXPIRED")})
        self.who = "A"
        for name, r in self._reads(eid).items():
            self.assertEqual(r.status_code, 200, (name, r.text))  # A는 그대로 쓴다

    def test_b_reading_a_id_does_not_leak_a_profile(self):
        eid = self.c.post("/api/eligibility/N:1", json={"profile": {**PROFILE, "founder_age": 45}}).json()["evaluation_id"]
        self.who = "B"
        r = self.c.get("/api/eligibility/N:1", params={"evaluation_id": eid})
        self.assertEqual(r.status_code, 410)
        self.assertNotIn("45", r.text)

    def test_same_profile_gives_b_its_own_clarify_chain(self):
        a = self.c.post("/api/eligibility/N:1", json={"profile": PROFILE}).json()["evaluation_id"]
        a1 = self.c.post("/api/eligibility/clarify", json={"evaluation_id": a, "notice_id": "N:1", "answers": {}}).json()
        a2 = self.c.post("/api/eligibility/clarify", json={"evaluation_id": a1["evaluation_id"], "notice_id": "N:1",
                                                           "answers": {"founder_age": 45}}).json()
        self.assertEqual(a2["ask_count"], 2)
        self.who = "B"
        self.assertEqual(self._error(self.c.post("/api/eligibility/clarify", json={
            "evaluation_id": a2["evaluation_id"], "notice_id": "N:1", "answers": {}})), (410, "EVALUATION_EXPIRED"))
        b = self.c.post("/api/eligibility/N:1", json={"profile": PROFILE}).json()["evaluation_id"]
        self.assertEqual(a, b)  # 결정적 ID는 같지만
        b1 = self.c.post("/api/eligibility/clarify", json={"evaluation_id": b, "notice_id": "N:1", "answers": {}}).json()
        self.assertEqual(b1["ask_count"], 1)  # B의 되묻기 횟수는 A와 따로 센다


if __name__ == "__main__":
    unittest.main()
