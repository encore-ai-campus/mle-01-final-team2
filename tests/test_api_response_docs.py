"""API 명세에 적은 응답 형식이 실제 응답과 맞는지 본다. 네트워크·실제 데이터 없이 돈다.

- 모든 경로가 성공 응답의 형식(모델 또는 JSON이 아닌 내용 종류)을 적었는지. 형식 없이 경로를 더하면 실패한다
- 다른 API 시험(REPLAY)을 가짜 저장소 그대로 다시 돌리며 응답을 모으고, 모자란 경로는 more_calls()가 부른다.
  모은 성공 응답을 명세의 스키마로 검사한다. 명세에 없는 키도 오류로 본다(열린 객체로 적은 곳은 뺀다)
- 문서용 모델(responses=)은 서버가 검사하지 않으므로 응답 모양을 바꾸고 모델을 안 고치면 여기서만 걸린다
"""
import copy
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("fastapi", "httpx", "pydantic_settings", "jsonschema", "jwt", "langgraph", "openai", "yaml",
                                                       "prometheus_client"))

REPLAY = (
    "test_agent.TestChatApi.test_chat_streams_sse_events", "test_account_delete.AccountDeleteTest", "test_admin_monitoring.EndpointTest", "test_admin_status.AdminStatusApiTest",
    "test_alerts_api.AlertsApiTest", "test_audit_logs.AuditLogTest", "test_notice_changes.ApiTest", "test_application_draft.ApiTests", "test_application_draft.UploadTests",
    "test_application_draft.ExportApiTests", "test_auth.AuthTest", "test_auth.AuthConfigTest", "test_chat_threads_api.ChatThreadsApiTest",
    "test_company_api.CompanyApiTest", "test_consents_api.ConsentsApiTest", "test_condition_checks.ChecksApiTest", "test_condition_checks.EvaluationIdTest", "test_meta.MetaApiTest", "test_notices.TestNotices",
    "test_report_api.ReportApiTest", "test_reprocess.ReprocessApiTest", "test_review_api.ReviewApiTest",
    "test_security_hardening.ChatLimiterTest", "test_security_hardening.HealthLlmCacheTest", "test_unsubscribe.ApiTest",
)
SKIP = {"test_fill_preview"}  # 응답 일부만 흉내 낸 가짜를 쓴다. 대신 fill_preview_calls()가 부른다


def strict(spec: dict) -> dict:
    """모델에 없는 키를 막은 명세. extra="allow"로 연 모델은 그대로 둔다."""
    spec = copy.deepcopy(spec)
    for s in spec["components"]["schemas"].values():
        if "properties" in s:
            s.setdefault("additionalProperties", False)
    return spec


def problems(spec: dict, schema: dict, body) -> list[str]:
    from jsonschema import Draft202012Validator

    root = {**schema, "components": spec["components"]}
    return [f"{e.json_path}: {e.message[:300]}" for e in Draft202012Validator(root).iter_errors(body)]


class Recorder:
    """TestClient가 받은 응답을 (메서드, 경로, 응답)으로 모은다."""

    def __init__(self):
        self.calls = []

    def __enter__(self):
        from fastapi.testclient import TestClient

        real, calls = TestClient.request, self.calls

        def request(client, method, url, *a, **kw):
            r = real(client, method, url, *a, **kw)
            calls.append((method.upper(), r.request.url.path, r))
            return r

        self._patch = mock.patch.object(TestClient, "request", request)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()


def route_of(spec: dict, method: str, path: str) -> str | None:
    """실제 주소 → 명세의 경로. 고정 경로가 {변수} 경로보다 먼저다."""
    for p in sorted(spec["paths"], key=lambda p: p.count("{")):
        if method.lower() in spec["paths"][p] and re.fullmatch(re.sub(r"\\\{[^/]+?\\\}", "[^/]+", re.escape(p)), path):
            return p
    return None


# ---------- 다른 시험이 부르지 않는 경로·갈래 ----------
def client(user="user", **overrides):
    """overrides: 의존성 이름(api.dependencies) → 가짜 값."""
    from fastapi.testclient import TestClient

    from api import dependencies as deps
    from api.core.config import Settings, get_settings
    from api.dependencies.auth import CurrentUser, get_current_user
    from api.main import create_app

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, APP_ENV="local", APP_STALE_HOURS=48)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser("u", user)
    for name, value in overrides.items():
        app.dependency_overrides[getattr(deps, name)] = lambda value=value: value
    return TestClient(app)


def graph_repo():
    """실제 저장소에 DB 응답만 흉내 낸다. 행 모양은 api/repositories/graph.py 질의의 RETURN과 같다."""
    from api.repositories import graph as g

    class Fake(g.Neo4jGraphRepository):
        def __init__(self):
            pass

        def _read(self, query, **params):
            if query == g.Q_REGIONS:
                return [{"id": "R:1", "name": "서울", "full_name": "서울특별시", "level": "SIDO", "parent": None}]
            if query == g.Q_NOTICE:
                notice = {"notice_id": "N:1", "title": "공고", "detail_url": None, "fetched_at": "2026-12-01", "source_system": "BIZINFO"}
                req = {"req_id": "N:1#R1", "logic": "AND", "logic_basis": None, "kind": "ELIGIBILITY", "status": None}
                conds = [("region", "IN", '["R:1"]', "R:1", "region"), ("region", "IN", '["R:9"]', "R:9", "region"), ("founder_age", "LTE", 39, "AGE:1", "age")]
                return [{"notice": notice, "req": req,
                         "cond": {"cond_id": f"C{i}", "attribute": a, "operator": o, "value": v, "strength": "hard", "reviewed": True},
                         "concept": {"concept_id": k, "name": k, "scheme": s}} for i, (a, o, v, k, s) in enumerate(conds)]
            if query == g.Q_PATHS:
                return [{"target": "R:1", "nodes": [{"id": "R:2", "name": "강남구"}, {"id": "R:1", "name": "서울"}], "rels": ["WITHIN"],
                         "edge_evidence": [{"type": "WITHIN", "evidence": None, "source": "법정동 코드", "source_field": None, "basis": None,
                                            "article_ref": None}]}]
            if query == g.Q_DEFS:
                return [{"concept": "AGE:1", "defined_concept": "AGE:0", "defined_name": "청년", "def_id": "D:1", "term": "청년", "needs_review": False,
                         "article_id": "L:1#3", "article_no": "제3조", "article_title": "정의", "provision_kind": "LawArticle", "law_id": "L:1",
                         "law_name": "청년기본법", "law_url": None}]
            if query == "RETURN 1 AS ok":
                return [{"ok": 1}]
            raise AssertionError(f"흉내 내지 않은 질의: {query[:80]}")

    return Fake()


def health_calls():
    from api import dependencies as deps
    from tests.test_orchestration import retriever

    c = client(get_graph_repo=None)
    for path in ("/health", "/health/live", "/health/graph", "/api/concepts", "/api/me"):
        c.get(path)
    c = client(get_graph_repo=graph_repo())
    for path in ("/health/graph", "/api/concepts", "/api/graph/path?notice_id=N:1&region=R:2", "/api/graph/path?notice_id=N:1"):
        c.get(path)
    for problem in (None, "LOADING"):
        with mock.patch.object(deps.readiness, "check", return_value=problem):
            c.get("/health/ready")
    dense = retriever()
    boosted = retriever()
    boosted.graph_boost = SimpleNamespace(weight=4.0, index=SimpleNamespace(source="neo4j"))
    bm25 = retriever()
    bm25.dense = None
    for r in (None, dense, boosted, bm25):
        with mock.patch.object(deps, "get_retriever", return_value=r):
            c.get("/health/index")


def notice_calls():
    from api.services.notices import NoticeService
    from tests.test_notices import FakeEngine

    engine = FakeEngine()
    engine.notices = [{**n, "related_group_id": "G:1"} for n in FakeEngine.notices]
    engine.by_id = {n["notice_id"]: n for n in engine.notices}
    c = client(get_notice_service=NoticeService(engine, raw={}), get_eligibility_service=SimpleNamespace(_engine=None))
    c.get("/api/notices/BIZINFO:2/related")


def admin_calls():
    """운영 현황(수집 기록·정리층 원본이 있을 때와 엔진이 없을 때)과 모니터링(엔진·요청·대화 기록이 있을 때)."""
    from api.routers import admin, monitoring
    from tests.test_admin_status import NOTICES, QUEUE, RAW

    runs = {"BIZINFO": {"source": "BIZINFO", "status": "SUCCESS", "started_at": "2026-12-01", "finished_at": None, "run_id": "r1",
                        "counts": {"fetched": 3, "new": 1, "changed": 0, "failed": 0}}}
    failed = {"failed": 3, "by_status": {"FAILED": 3}, "reports": 1}
    full = client("admin", get_eligibility_service=SimpleNamespace(_engine=SimpleNamespace(notices=NOTICES)),
                  get_review_store=SimpleNamespace(available=lambda: True, rows=lambda: QUEUE))
    empty = client("admin", get_eligibility_service=SimpleNamespace(_engine=None), get_review_store=SimpleNamespace(available=lambda: False))
    for c, raw, run, ext in ((full, RAW, runs, failed), (empty, {}, None, None)):
        with mock.patch.object(admin, "cleaned_raw", return_value=raw), mock.patch.object(admin, "ingest_runs", return_value=run), \
                mock.patch("api.services.admin_status.extraction_failures", return_value=ext):
            c.get("/api/admin/status")

    from api.core.metrics import DataCollector, Metrics
    from tests.test_metrics import FakeEngine

    fake = FakeEngine()
    c = client("admin")
    c.app.state.metrics = m = Metrics(DataCollector(lambda: fake, lambda: "20261124", lambda n: {"BIZINFO": "2026-11-24T09:00:00+09:00"}))
    m.count_verdicts(["ELIGIBLE"])
    m.count_chat({"type": "done", "agent": "notice_qa", "outcome": "refused", "reason_codes": ["NO_EVIDENCE"]})
    broken = SimpleNamespace(status=lambda: 1 / 0)
    for llm in (None, broken):
        c.app.dependency_overrides[monitoring.llm_router_or_none] = lambda llm=llm: llm
        c.get("/api/admin/monitoring")


def next_question_calls():
    """공고 찾기의 '하나만 더 답하기': 물을 것이 있을 때, 소재지를 물을 때, 없을 때."""
    asked = [{"field": "stage", "notices": 83, "fewer": 8}, {"field": "region", "notices": 716, "fewer": None}, None]
    for q in asked:
        client(get_eligibility_service=SimpleNamespace(next_question=lambda req, q=q: q)).post("/api/eligibility/next-question", json={"profile": {}})


def reload_call():
    engine = SimpleNamespace(reload_reviews=lambda: {"before": 30, "after": 31, "reviewed": 1})  # agent의 엔진이 돌려주는 모양
    client("admin", get_eligibility_service=SimpleNamespace(_engine=engine)).post("/api/admin/reviews/reload")


def reprocess_calls():
    """작업기가 끝낸 작업(DONE·FAILED)의 상태 조회."""
    from api.routers import admin
    from api.services.reprocess import ReprocessJobs

    with tempfile.TemporaryDirectory() as d:
        jobs = ReprocessJobs(Path(d) / "jobs.jsonl")
        c = client("admin")
        c.app.dependency_overrides[admin.get_reprocess_jobs] = lambda: jobs
        for done in ({"status": "DONE", "result": {"FIXED": 1}}, {"status": "FAILED", "error": "ValueError: x"}):
            job = jobs.create("EXTRACT", [{"run": "r", "file": "a.pdf", "notice_id": "N:1", "status": "FAILED"}], run_id=None, notice_ids=None, requested_by="u")
            jobs.update(job["job_id"], **done)
            c.get(f"/api/admin/reprocess/{job['job_id']}")


def draft_calls():
    """초안·다듬기·예시의 갈래(고침 종류, 못 쓴 까닭)."""
    from api.routers import applications
    from api.services.application_draft import FormStore
    from tests.test_application_draft import FACTS, NID, PROFILE, ROWS, FakeLLM

    llm = FakeLLM()
    c = client(get_form_store=FormStore(ROWS), get_llm_router=llm)
    c.app.dependency_overrides[applications.get_notice_context] = lambda: (lambda nid: {"title": "공고", "text": ""})
    body = {"notice_id": NID, "form_id": "ATT:abc:p1", "profile": PROFILE, "company_facts": FACTS}
    llm.fixes = [{"field_id": "p1-f06", "action": "set_option", "value": "중견기업", "reason": "x"}, {"field_id": "p1-f03", "action": "clear"},
                 {"field_id": "p1-f07", "action": "mark_manual"}, {"field_id": "p1-f04", "action": "convert_unit", "value": "1250"},
                 {"field_id": "p1-f05", "action": "fill_from_input", "value": "지어낸 말"}, {"field_id": "zz", "action": "clear"}]
    llm.examples = {"p2-f01": "반드시 선정됩니다. 매출 777억원"}
    c.post("/api/applications/draft", json=body)
    c.post("/api/applications/draft", json={**body, "form_id": "ATT:abc:p2"})
    c.post("/api/applications/draft", json={**body, "review": False, "examples": False})
    two = {**body, "form_id": "ATT:abc:p2", "field_id": "p2-f01"}
    llm.polish = "매출 777억원을 반드시 달성"
    c.post("/api/applications/draft/polish", json=two)
    c.post("/api/applications/draft/polish", json={**body, "field_id": "p1-f01"})  # 직접 입력 칸
    c.post("/api/applications/draft/example", json=two)
    c.post("/api/applications/draft/example", json={**two, "field_id": "p2-f03"})  # 표 칸
    llm.fail = True
    for url in ("/api/applications/draft", "/api/applications/draft/polish", "/api/applications/draft/example"):
        c.post(url, json=two if url != "/api/applications/draft" else body)


def upload_failed_call():
    from api.services import form_upload

    c = client()
    for text in (None, "안내문입니다"):
        with mock.patch.object(form_upload, "read_markdown", return_value=text):
            c.post("/api/applications/forms/parse?notice_id=N:1", content=b"%PDF-1.7", headers={"x-file-name": "a.pdf"})


def fill_preview_calls():
    """preview_fill은 그대로 돌리고 kordoc을 부르는 함수만 흉내 낸다."""
    from api.services import form_export as fe
    from api.services.application_draft import FormStore
    from tests.test_application_draft import SEC, TickTests, _tbl

    case = TickTests()
    hwpx = TickTests._hwpx(case, SEC.format(_tbl([["연도", "국가", "금액"], ["", "", ""], ["", "", ""]]) + _tbl([["구분", "수량"], ["내수", ""], ["수출", ""]])))
    fields = [{"id": "p1-f01", "label": "업체명", "kind": "short"}, {"id": "p1-f02", "label": "소재지", "kind": "short"},
              {"id": "p1-f03", "label": "본사", "kind": "short"}, {"id": "p1-f04", "label": "공장", "kind": "short"},
              {"id": "p1-f05", "label": "수출 실적", "kind": "table", "columns": ["연도", "국가", "금액"]},
              {"id": "p1-f06", "label": "판매", "kind": "table", "columns": ["구분", "수량"], "rows": ["내수", "수출"]}]
    cells = [{"label": "업체명", "value": "", "row": 0, "col": 0}, {"label": "대표자", "value": "", "row": 0, "col": 2},
             {"label": "소재지", "value": "", "row": 1, "col": 0}, {"label": "본사", "value": "", "row": 1, "col": 1},
             {"label": "공장", "value": "", "row": 2, "col": 1}, {"label": "주력제품", "value": "", "row": 3, "col": 0}]
    where = {x["label"]: {"row": x["row"], "col": x["col"] + 1} for x in cells if x["label"] != "소재지"}

    def targets(src, labels, tmp):
        return [{"key": x, "index": 0, "label": x, "target": where[x]} for x in labels if x in where]

    with tempfile.TemporaryDirectory() as d:
        Path(d, "form.hwpx").write_bytes(Path(hwpx).read_bytes())
        rows = [{"notice_id": "N:1", "attachment_id": "A", "file_name": "신청서.hwpx", "saved_as": "form.hwpx",
                 "parts": [{"part": 1, "title": "신청서", "doc_type": "APPLICATION", "fields": fields}]}]
        c = client(get_form_store=FormStore(rows))
        with mock.patch.dict("os.environ", {"APP_FORM_FILES_DIR": d}), mock.patch.object(fe, "dry_targets", targets), \
                mock.patch.object(fe, "cell_list", lambda src: cells), mock.patch.object(fe, "fix_spaced_labels", lambda src, labels, tmp: src), \
                mock.patch.object(fe, "to_fillable", lambda data, ext, tmp: (Path(d, "form.hwpx"), False)), \
                mock.patch.object(fe, "_as_hwpx", lambda src, tmp: src):
            c.post("/api/applications/draft/fill-preview", content=json.dumps({"notice_id": "N:1", "form_id": "A:p1"}).encode())


MORE = (health_calls, notice_calls, next_question_calls, admin_calls, reload_call, reprocess_calls, draft_calls, upload_failed_call, fill_preview_calls)


@unittest.skipUnless(HAS_DEPS, "requirements-dev.txt를 설치해야 돈다")
class ResponseDocsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools.export_contracts import openapi

        cls.spec = openapi()

    def test_every_operation_documents_its_success_response(self):
        from tools.export_contracts import operations

        for m, path, op in operations(self.spec):
            with self.subTest(f"{m} {path}"):
                ok = {c: r for c, r in op["responses"].items() if c.startswith("2")}
                self.assertEqual(len(ok), 1, "성공 상태 코드가 하나여야 한다(status_code와 responses가 어긋남)")
                content = next(iter(ok.values())).get("content") or {}
                self.assertEqual(len(content), 1, "내용 종류를 하나만 적는다")
                kind, media = next(iter(content.items()))
                if kind == "application/json":
                    self.assertIn("$ref", media.get("schema", {}), 'responses={200: {"model": ...}}로 응답 모델을 적는다(api/schemas)')

    def test_checker_reports_extra_missing_and_wrong_type(self):
        spec, ref = strict(self.spec), {"$ref": "#/components/schemas/SavedToggleResponse"}
        self.assertEqual(problems(spec, ref, {"notice_id": "N:1", "saved": True}), [])
        for bad in ({"notice_id": "N:1", "saved": True, "x": 1}, {"notice_id": "N:1"}, {"notice_id": "N:1", "saved": 1}):
            self.assertEqual(len(problems(spec, ref, bad)), 1, bad)

    def test_real_responses_match_the_docs(self):
        spec = strict(self.spec)
        from api.core import ratelimit
        from api.services import evaluations

        # 같은 사용자로 한꺼번에 부르므로 요청 수 제한을 끈다. 판정 기록도 따로 써서 원래 시험에 남기지 않는다
        with mock.patch.object(ratelimit, "_chat_limiter", ratelimit.RequestLimiter(0, 0)), \
                mock.patch.object(evaluations, "_cache", evaluations.EvaluationCache()), Recorder() as rec:
            suite = unittest.TestSuite()
            for name in REPLAY:
                for case in unittest.defaultTestLoader.loadTestsFromName(f"tests.{name}"):
                    if case._testMethodName not in SKIP:
                        suite.addTest(case)
            result = unittest.TestResult()
            suite.run(result)
            self.assertEqual([str(t) for t, _ in result.failures + result.errors], [], "다시 돌린 시험이 실패했다")
            replayed = len(rec.calls)
            for call in MORE:
                call()
        self.assertEqual([(m, p, r.status_code, r.text[:200]) for m, p, r in rec.calls[replayed:]
                          if r.status_code >= 400 and p != "/health/ready"], [], "MORE의 요청은 모두 성공해야 한다")
        seen, bad = set(), {}
        for method, path, r in rec.calls:
            route = route_of(spec, method, path)
            if route is None:
                continue
            docs = spec["paths"][route][method.lower()]["responses"].get(str(r.status_code))
            if r.status_code >= 400 and not (docs and "$ref" in str(docs) and route == "/health/ready"):
                continue
            key = f"{method} {route}"
            seen.add(key)
            if docs is None:
                bad.setdefault(key, set()).add(f"명세에 없는 상태 코드 {r.status_code}")
                continue
            kind, media = next(iter(docs["content"].items()))
            got = r.headers.get("content-type", "").split(";")[0]
            if got != kind:
                bad.setdefault(key, set()).add(f"내용 종류가 다르다: {got}")
            elif kind == "application/json":
                bad.setdefault(key, set()).update(problems(spec, media["schema"], r.json()))
        for key, errs in sorted(bad.items()):
            with self.subTest(key):
                self.assertEqual(sorted(errs), [])
        every = {f"{m.upper()} {p}" for p, ops in spec["paths"].items() for m in ops}
        self.assertEqual(every - seen, set(), "실제 응답으로 확인하지 못한 경로. REPLAY나 MORE에 부르는 코드를 더한다")


if __name__ == "__main__":
    unittest.main()
