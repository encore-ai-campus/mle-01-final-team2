"""요건 검수 큐 API(/api/admin/reviews) 시험. 임시 큐 파일과 합성 공고만 쓴다. 네트워크·엔진 없이 돈다.

실행: python -m unittest tests.test_review_api -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.dependencies import get_eligibility_service, get_review_store  # noqa: E402
from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.main import create_app  # noqa: E402
from api.repositories.review_queue import ReviewQueueStore  # noqa: E402
from tests.test_requirement_review_queue import CHUNKS, NID, NOTICE, fake_extract, row  # noqa: E402
from tools.auto_review import load_policy  # noqa: E402
from tools import requirement_review_queue as Q  # noqa: E402

URL = f"/api/admin/reviews/{NID}"


class ReviewApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.queue = Path(self.tmp.name) / "queue.jsonl"
        self.row = row()
        other = {**row(), "notice_id": "KSTARTUP:2", "title": "다른 공고", "source_system": "KSTARTUP", "is_open": False}
        Q.write_jsonl(self.queue, [{**self.row, "priority_rank": 1}, {**other, "priority_rank": 2}])
        self.app = create_app()
        self.store = ReviewQueueStore(self.queue)
        self.app.dependency_overrides[get_review_store] = lambda: self.store
        self.role = "admin"
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser("검수자A", self.role)
        self.engine = mock.Mock()
        self.engine.reload_reviews.return_value = {"before": 30, "after": 31, "reviewed": 1}
        self.app.dependency_overrides[get_eligibility_service] = lambda: SimpleNamespace(_engine=self.engine)
        self.c = TestClient(self.app)
        # 합성 공고 마감(2026-12-01)이 실제 날짜로 지나면 마감 공고가 되므로 '오늘'을 고정한다
        today = mock.patch("api.routers.reviews._today", return_value="2026-11-24")
        today.start()
        self.addCleanup(today.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def span(self, quote):
        s = self.row["source_text"].index(quote)
        return s, s + len(quote)

    def put(self, action, conds, **kw):
        body = {"action": action, "conditions": conds, "whole_notice_conditions_complete": True, **kw}
        return self.c.put(URL, json=body)

    def age_cond(self, value=3):
        s, e = self.span("창업 3년 이내")
        return {"condition_type": "ELIGIBILITY", "field": "BUSINESS_AGE", "operator": "LTE", "value": value, "start_char": s, "end_char": e}

    def test_list_filters_and_counts(self):
        d = self.c.get("/api/admin/reviews").json()
        self.assertEqual(d["total"], 2)
        self.assertEqual(d["counts"], {"UNREVIEWED": 2})
        self.assertEqual([x["notice_id"] for x in self.c.get("/api/admin/reviews?open_only=true").json()["items"]], [NID])
        self.assertEqual(self.c.get("/api/admin/reviews?source=KSTARTUP").json()["total"], 1)
        self.assertEqual(self.c.get("/api/admin/reviews?q=다른").json()["items"][0]["notice_id"], "KSTARTUP:2")

    def test_list_sorts_by_effort(self):
        rows = [{**self.row, "notice_id": f"BIZINFO:{n}", "auto_review": {"tier": "RED", "todo": {"total": n}} if n else {"tier": "RED"}}
                for n in (0, 9, 2)]
        Q.write_jsonl(self.queue, rows)
        items = self.c.get("/api/admin/reviews?sort=effort").json()["items"]
        self.assertEqual([(x["notice_id"], x["n_todo"]) for x in items], [("BIZINFO:2", 2), ("BIZINFO:9", 9), ("BIZINFO:0", None)])

    def test_list_filters_by_auto_tier(self):
        rows = [{**self.row, "notice_id": f"BIZINFO:{t}", "auto_review": {"tier": t}} for t in ("RED", "YELLOW", "GREEN")]
        Q.write_jsonl(self.queue, [*rows, {**self.row, "notice_id": "BIZINFO:NONE"}])
        self.app.dependency_overrides[get_review_store] = lambda: ReviewQueueStore(self.queue)

        def ids(tier):
            return {x["notice_id"].split(":")[1] for x in self.c.get(f"/api/admin/reviews?tier={tier}").json()["items"]}

        self.assertEqual(ids("YELLOW"), {"YELLOW"})
        self.assertEqual(ids("RED"), {"RED"})
        self.assertEqual(ids("GREEN"), {"GREEN"})
        self.assertEqual(ids("human"), {"RED", "YELLOW"})
        self.assertEqual(ids(""), {"RED", "YELLOW", "GREEN", "NONE"})

    def test_list_sort_priority_and_rank(self):
        self.engine.notices = [{"notice_id": NID, "is_open": True, "deadline": "2099-01-31", "fetched_at": "2026-11-30T10:00:00+09:00"},
                               {"notice_id": "KSTARTUP:2", "is_open": True, "deadline": "2099-01-02", "fetched_at": "2026-11-30T10:00:00+09:00"}]
        self.engine.is_open = lambda n: n["is_open"]
        d = self.c.get("/api/admin/reviews").json()
        self.assertEqual(d["sort"], "priority")
        self.assertEqual([x["notice_id"] for x in d["items"]], ["KSTARTUP:2", NID])  # 마감이 가까운 공고 먼저
        self.assertEqual([x["service_rank"] for x in d["items"]], [1, 2])
        self.assertIsInstance(d["items"][0]["d_day"], int)
        self.assertTrue(d["items"][0]["is_open"])  # 엔진의 최신 모집 여부를 쓴다(큐 행은 is_open=False)
        r = self.c.get("/api/admin/reviews?sort=rank").json()
        self.assertEqual([x["notice_id"] for x in r["items"]], [NID, "KSTARTUP:2"])
        self.assertEqual(self.c.get("/api/admin/reviews?sort=nope").status_code, 422)

    def test_detail_has_source_and_catalog(self):
        d = self.c.get(URL).json()
        self.assertEqual(d["review"]["source_text"], self.row["source_text"])
        self.assertNotIn("_sort", d["review"])
        self.assertIn("BUSINESS_AGE", {f["field"] for f in d["fields"]})
        self.assertEqual(self.c.get("/api/admin/reviews/NOPE:1").status_code, 404)

    def test_detail_candidates_carry_auto_review_for_quick_accept(self):
        """빠른 확인(web/lib/reviewCandidates.ts): 화면은 후보의 auto_review로 단계를 보이고, 후보를 조건 한 줄로 옮겨 기존 저장으로 보낸다."""
        prop = {"condition_id": "P1", "condition_type": "ELIGIBILITY", "field": "BUSINESS_AGE", "operator": "LTE", "value": 3,
                "unit": "YEAR", "raw_text": "창업 3년 이내"}
        r = Q.queue_row(NOTICE, CHUNKS, True, "2026-11-24", proposals=[prop], extract=fake_extract, policy=load_policy())
        Q.write_jsonl(self.queue, [{**r, "priority_rank": 1}])
        cands = self.c.get(URL).json()["review"]["prefill_candidates"]
        llm = next(c for c in cands if c["extraction_method"] == "llm")
        self.assertEqual(llm["auto_review"]["tier"], "GREEN")
        ref = llm["evidence_reference"]
        # 화면이 만드는 조건: 속성·연산자·값·근거 위치만 보내고 근거 문장·id는 서버가 만든다
        cond = {"condition_type": "ELIGIBILITY", "field": "BUSINESS_AGE", "operator": "LTE", "value": 3,
                "start_char": ref["start_char"], "end_char": ref["end_char"]}
        res = self.put("verify", [cond], logic="AND")
        self.assertEqual(res.status_code, 200, res.text)
        g = res.json()["review"]["gold_conditions"][0]
        self.assertEqual((g["raw_text"], g["value"], g["unit"]), ("창업 3년 이내", 3, "YEAR"))

    def test_non_admin_is_denied(self):
        self.role = "user"
        self.assertEqual(self.c.get("/api/admin/reviews").status_code, 403)
        self.assertEqual(self.put("save", []).status_code, 403)

    def test_explicit_reviewed_strength_survives_save_verify_and_ingest(self):
        atom = {**self.age_cond(), "strength": "soft", "strength_evidence": "창업 3년 이내"}
        for action in ("save", "verify"):
            response = self.put(action, [atom])
            self.assertEqual(response.status_code, 200, response.text)
            saved = self.store.get(NID)["gold_conditions"][0]
            self.assertEqual((saved["strength"], saved["strength_evidence"]), ("soft", "창업 3년 이내"))
        response = self.c.post("/api/admin/reviews/ingest")
        self.assertEqual(response.status_code, 200, response.text)
        exported = Q.read_jsonl(Path(self.tmp.name) / "service/reviewed_condition_gold.jsonl")[0]["gold_conditions"][0]
        self.assertEqual(exported["strength"], "soft")

    def test_ingest_unwritable_dir_is_clear_503(self):
        # 2026-12-09 운영: 반영 폴더 쓰기 권한이 없어 500이 났다. 원인을 알 수 있는 503으로 돌려준다
        with mock.patch("tools.requirement_review_queue.write_jsonl", side_effect=PermissionError(13, "denied")):
            r = self.c.post("/api/admin/reviews/ingest")
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["detail"]["error"]["code"], "REVIEW_DIR_NOT_WRITABLE")
        self.assertNotIn(self.tmp.name, r.text)
        self.engine.reload_reviews.assert_not_called()

    def test_unanchored_or_preference_hard_strength_is_not_saved(self):
        for change in ({"strength": "hard", "strength_evidence": "조건 밖의 문장"},
                       {"strength": "hard"},
                       {"strength": "hard", "strength_evidence": "창업 3년 이내", "condition_type": "PREFERENCE"}):
            with self.subTest(change=change):
                response = self.put("verify", [{**self.age_cond(), **change}])
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(self.store.get(NID)["review_status"], "UNREVIEWED")

    def test_save_draft_then_verify_then_ingest(self):
        r = self.put("save", [self.age_cond()])
        self.assertEqual(r.status_code, 200, r.text)
        saved = self.store.get(NID)
        self.assertEqual(saved["review_status"], "NEEDS_REVIEW")
        g = saved["gold_conditions"][0]
        self.assertEqual(g["raw_text"], "창업 3년 이내")  # 근거는 서버가 원문에서 자른다
        self.assertEqual(g["review_status"], "UNREVIEWED")
        r = self.put("verify", [self.age_cond()])
        self.assertEqual(r.status_code, 200, r.text)
        v = self.store.get(NID)
        self.assertEqual((v["review_status"], v["adjudication_status"], v["reviewer"]), ("VERIFIED", "REVIEWED_COMPLETE", "검수자A"))
        self.assertEqual(Q.check_row(v), [])
        rep = self.c.post("/api/admin/reviews/ingest").json()
        self.assertEqual((rep["verified"], rep["applied"]), (1, 1))
        self.assertEqual(rep["reloaded"]["after"], 31)  # 엔진이 바로 다시 읽는다
        self.engine.reload_reviews.assert_called_once()
        applied = Q.read_jsonl(Path(self.tmp.name) / "service" / "reviewed_condition_gold.jsonl")
        self.assertEqual(applied[0]["notice_id"], NID)
        # 다시 작업하면 반영 대상에서 빠진다
        self.assertEqual(self.put("reopen", []).json()["review"]["review_status"], "NEEDS_REVIEW")
        self.assertEqual(self.c.post("/api/admin/reviews/ingest").json()["applied"], 0)

    def test_or_logic_groups_eligibility(self):
        s, e = self.span("대구광역시 소재")
        region = {"condition_type": "ELIGIBILITY", "field": "BUSINESS_LOCATION", "operator": "IN", "value": "대구광역시", "start_char": s, "end_char": e}
        r = self.put("verify", [self.age_cond(), region], logic="OR")
        self.assertEqual(r.status_code, 200, r.text)
        root = self.store.get(NID)["gold_logic_roots"][0]
        self.assertEqual(root["operator"], "OR")
        self.assertEqual(len(root["children"]), 2)
        self.assertEqual(self.store.get(NID)["gold_conditions"][1]["value"], ["대구광역시"])

    def test_explicit_and_survives_storage_ingest_and_real_evaluation(self):
        from datetime import date
        from tools.graphrag import gold_bridge
        from tools.graphrag.evaluator import Profile, evaluate_notice
        from tools.graphrag.regions import RegionGraph

        start, end = self.span("대구광역시 소재")
        region = {"condition_type": "ELIGIBILITY", "field": "BUSINESS_LOCATION", "operator": "IN",
                  "value": ["대구광역시"], "start_char": start, "end_char": end}
        response = self.put("verify", [self.age_cond(), region], logic="AND")
        self.assertEqual(response.status_code, 200, response.text)
        roots = self.store.get(NID)['gold_logic_roots']
        self.assertEqual(len(roots), 1)
        self.assertEqual(roots[0]['operator'], 'AND')
        self.assertEqual(self.c.post('/api/admin/reviews/ingest').status_code, 200)
        gold = gold_bridge.load(Path(self.tmp.name), ('service',), strict=True)
        requirements = gold[NID]['requirements']
        self.assertEqual(requirements[0]['logic_basis'], 'explicit')
        location = next(c for c in requirements[0]['conditions'] if c['attribute'] == 'region')
        rid = location['value']['concept_ids'][0]
        notice = {'notice_id': NID, 'conditions': [], 'text_requirements': 'unparsed'}
        gold_bridge.attach([notice], gold)
        result = evaluate_notice(notice, Profile(business_age_years=1, region=rid), RegionGraph(), today=date(2026, 12, 7))
        self.assertEqual(result['verdict'], 'ELIGIBLE', result)
        failed = evaluate_notice(notice, Profile(business_age_years=5, region=rid), RegionGraph(), today=date(2026, 12, 7))
        self.assertEqual(failed['verdict'], 'NOT_ELIGIBLE')
        notice['text_requirements'] = 'partially_reviewed'
        incomplete = evaluate_notice(notice, Profile(business_age_years=1, region=rid), RegionGraph(), today=date(2026, 12, 7))
        self.assertEqual(incomplete['verdict'], 'NEEDS_CHECK')

    def test_omitted_logic_is_not_promoted_to_human_reviewed_and(self):
        start, end = self.span("대구광역시 소재")
        region = {"condition_type": "ELIGIBILITY", "field": "BUSINESS_LOCATION", "operator": "IN",
                  "value": ["대구광역시"], "start_char": start, "end_char": end}
        response = self.put("verify", [self.age_cond(), region])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.store.get(NID)['gold_logic_roots'], [])

    def test_boolean_numeric_value_is_rejected_without_writing(self):
        original = self.queue.read_bytes()
        for action in ("save", "verify"):
            with self.subTest(action=action):
                response = self.put(action, [self.age_cond(True)])
                self.assertEqual(response.status_code, 422)
                self.assertEqual(self.queue.read_bytes(), original)

    def test_nonfinite_numeric_value_is_rejected_without_writing(self):
        original = self.queue.read_bytes()
        for literal in ("1e309", "-1e309", "NaN"):
            with self.subTest(literal=literal):
                body = json.dumps({"action": "verify", "conditions": [self.age_cond(None)]}).replace('"value": null', '"value": ' + literal)
                response = self.c.put(URL, content=body, headers={"content-type": "application/json"})
                self.assertEqual(response.status_code, 422)
                self.assertEqual(self.queue.read_bytes(), original)

    def test_invalid_value_containers_return_422_instead_of_server_error(self):
        original = self.queue.read_bytes()
        client = TestClient(self.app, raise_server_exceptions=False)
        for literal in ('[1e309]', '{"bad": 1e309}', '[true]'):
            with self.subTest(literal=literal):
                body = json.dumps({"action": "verify", "conditions": [self.age_cond(None)]}).replace('"value": null', '"value": ' + literal)
                response = client.put(URL, content=body, headers={"content-type": "application/json"})
                self.assertEqual(response.status_code, 422)
                self.assertEqual(self.queue.read_bytes(), original)

    def test_label_equality_rejects_multiple_values_but_membership_retains_them(self):
        original = self.queue.read_bytes()
        atom = {**self.age_cond(), "field": "CERTIFICATION", "operator": "EQ", "value": ["메인비즈", "이노비즈"]}
        self.assertEqual(self.put("verify", [atom]).status_code, 422)
        self.assertEqual(self.queue.read_bytes(), original)
        response = self.put("verify", [{**atom, "operator": "IN"}])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.store.get(NID)["gold_conditions"][0]["value"], ["메인비즈", "이노비즈"])

    def test_invalid_values_are_rejected(self):
        bad = self.put("save", [self.age_cond("세 살")])
        self.assertEqual(bad.status_code, 422)
        self.assertIn("숫자", bad.json()["detail"]["error"]["errors"][0])
        out = self.put("save", [{**self.age_cond(), "end_char": 10_000}])
        self.assertEqual(out.status_code, 422)
        self.assertEqual(self.store.get(NID)["review_status"], "UNREVIEWED")  # 실패하면 저장하지 않는다
        dup = self.put("save", [self.age_cond(), self.age_cond()])
        self.assertEqual(dup.status_code, 422)

    def test_verify_needs_conditions_or_none_flag(self):
        self.assertEqual(self.put("verify", []).status_code, 422)
        r = self.put("verify", [], none_in_text=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.store.get(NID)["adjudication_status"], "CONFIRMED_NONE_IN_PROVIDED_TEXT")
        self.assertEqual(self.put("verify", [self.age_cond()], none_in_text=True).status_code, 422)

    def test_failed_check_keeps_draft(self):
        """원문이 바뀐(stale) 행은 검수 완료 검사에 걸리고, 작업 중으로만 저장된다."""
        self.store.update(NID, lambda r: {**r, "stale_source": True})
        r = self.put("verify", [self.age_cond()])
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["detail"]["error"]["code"], "REVIEW_CHECK_FAILED")
        kept = self.store.get(NID)
        self.assertEqual(kept["review_status"], "NEEDS_REVIEW")
        self.assertEqual(len(kept["gold_conditions"]), 1)

    def test_store_survives_external_rewrite(self):
        self.assertEqual(self.store.get(NID)["title"], "합성 공고")
        rows = Q.read_jsonl(self.queue)
        rows[0]["title"] = "바뀐 제목"
        import os
        import time

        Q.write_jsonl(self.queue, rows)
        st = self.queue.stat()
        os.utime(self.queue, (st.st_atime, st.st_mtime + 5))  # 파일 시각 해상도가 낮은 환경 대비
        time.sleep(0)
        self.assertEqual(self.store.get(NID)["title"], "바뀐 제목")
        self.assertEqual(json.loads(self.queue.read_text(encoding="utf-8").splitlines()[0])["title"], "바뀐 제목")

    def test_make_id_matches_goldset_rule(self):
        from tools.ingest_condition_gold_reviews import make_id as gold_make_id

        for args in ((NID, "ELIGIBILITY", 0, 5, "대구광역시"), ("KSTARTUP:1", "EXCLUSION", 10, 42, "체납 기업 제외 ✓")):
            self.assertEqual(Q.make_id(*args), gold_make_id(*args))


if __name__ == "__main__":
    unittest.main()
