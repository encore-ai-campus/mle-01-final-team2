"""정정 공고 비교(FR-N11) 시험: 예전 판 남기기(도구), 조건·원문·판정 비교(서비스), 권한과 상태(API). 지어낸 공고만 쓰고 네트워크를 쓰지 않는다.

실행: python -m unittest tests.test_notice_changes -v
"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api import dependencies as deps  # noqa: E402
from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.main import create_app  # noqa: E402
from api.routers import changes  # noqa: E402
from api.services import auto_table_verdict  # noqa: E402
from api.services import notice_changes as svc  # noqa: E402
from tools.graphrag import cleaned  # noqa: E402
from tools.graphrag.label_eval import resolve_region, rg  # noqa: E402
from tools.pipeline import notice_changes as N  # noqa: E402
from tools.requirement_review_queue import source_hash  # noqa: E402

NID = "KSTARTUP:1"
OLD_TEXT = "부산광역시에 사업장이 있는 창업기업이면 신청할 수 있습니다\n업력 3년 이내 기업만 신청할 수 있습니다\n접수는 누리집에서 합니다 기한을 지켜 주세요"
NEW_TEXT = "전국의 창업기업이면 누구나 신청할 수 있습니다\n업력 7년 이내 기업만 신청할 수 있습니다\n접수는 누리집에서 합니다 기한을 지켜 주세요"
BUSAN = resolve_region("부산광역시")[0]


def notice(nid=NID, **over):
    """정리층 공고 한 행(엔진이 읽는 칸만)."""
    return {"notice_id": nid, "source_system": nid.split(":")[0], "title": "창업기업 지원사업", "org_names": ["시험 기관"], "org_raw": "시험 기관",
            "executor_org_name": None, "category_major": "사업화", "category_medium": None, "application_start": "2026-12-01", "application_end": "2026-12-31",
            "apply_status_kind": "DATE_RANGE", "is_open": True, "detail_url": "https://example.org/1", "fetched_at": "2026-12-20",
            "region_concept_ids": [BUSAN], "region_source": "supt_regin", "region_raw": "부산", "eligibility_text": OLD_TEXT, "body_text": "공고 내용",
            "structured": {"business_age_raw": "1년미만,2년미만,3년미만", "founder_age_raw": None, "applicant_target_raw": "일반기업"},
            "contact_text": None, "contact_phone_raw": "051-000-0000", "version": 1, **over}


def chunk(nid, text):
    return {"notice_id": nid, "chunk_id": f"{nid}#1", "source_system": nid.split(":")[0], "section": "eligibility_api", "origin": "API", "text": text}


NEW = {"region_concept_ids": ["REGION:NATIONWIDE"], "region_raw": "전국", "eligibility_text": NEW_TEXT, "application_end": "2027-01-15",
       "structured": {"business_age_raw": "1년미만,2년미만,3년미만,5년미만,7년미만", "founder_age_raw": None, "applicant_target_raw": "일반기업"}}


def cond(kind, quote, **kw):
    return {"quote": quote, "when": "now", "kind": kind, "values": [], "min": None, "min_include": False, "max": None, "max_include": False, **kw}


def table(text, conds):
    t = {"common": conds, "tracks": [], "exclusions": [], "complete": True}
    return {"notice_id": NID, "source_hash": source_hash(text), "source_text": text, "source_field": "x", "notice_meta": {"title": "창업기업 지원사업"}, "tables": [t, t, t]}


OLD_TABLE = table(OLD_TEXT, [cond("region", "부산광역시에 사업장이 있는", values=["부산광역시"]),
                             cond("business_age_years", "업력 3년 이내", max=3, max_include=True)])
NEW_TABLE = table(NEW_TEXT, [cond("business_age_years", "업력 7년 이내", max=7, max_include=True)])


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.store = self.d / "changes" / "versions.jsonl.gz"
        self.tables = self.d / "auto_tables.jsonl"

    def snap(self, name, rows, texts):
        p = self.d / name
        p.mkdir(exist_ok=True)
        for f, items in (("notices.jsonl", rows), ("chunks.jsonl", [chunk(n, t) for n, t in texts.items()])):
            (p / f).write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")
        return p

    def record(self, old, new, **kw):
        return N.run(old, new, kw.pop("today", "2026-12-20"), store=self.store, archive=kw.pop("archive", self.d / "none"), gold=kw.pop("gold", {}),
                     tables=self.tables, **kw)

    def change(self, tables=(OLD_TABLE,)):
        self.tables.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tables), encoding="utf-8")
        return self.record(self.snap("a", [notice()], {NID: OLD_TEXT}), self.snap("b", [notice(**NEW)], {NID: NEW_TEXT}))

    def engine(self, row=None, text=NEW_TEXT, tables=(NEW_TABLE,)):
        (n,) = N.engine_notices([row or notice(**NEW)], [chunk(NID, text)]).values()
        e = SimpleNamespace(notices=[n], by_id={NID: n}, rg=rg(), reference_date=date(2026, 12, 27), chunks=[chunk(NID, text)], is_open=lambda n: n["is_open"],
                            evaluate_all=lambda *a, **k: [], input_layer="cleaned")
        self.live = self.d / "live.jsonl"
        self.live.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tables), encoding="utf-8")
        from tools.auto_table import judges

        e.auto_table = auto_table_verdict.Overlay(e, judges(list(tables), e.reference_date)[0])
        p = mock.patch.object(auto_table_verdict, "DEFAULT", self.live)
        p.start()
        self.addCleanup(p.stop)
        return e

    def compare(self, engine, queue_row=None, raw=None, version=None):
        return svc.compare(engine, svc.ChangeStore(self.store), NID, queue_row, raw, version)


class RecordTest(Base):
    def test_keeps_only_the_old_version_of_changed_notices(self):
        same, closed = notice("KSTARTUP:2"), notice("KSTARTUP:3")
        old = self.snap("a", [notice(), same, closed], {NID: OLD_TEXT, "KSTARTUP:2": OLD_TEXT, "KSTARTUP:3": OLD_TEXT})
        new = self.snap("b", [notice(**NEW), {**same, "fetched_at": "2026-12-21"}, {**closed, **NEW, "application_end": "2026-12-19"}, notice("KSTARTUP:4")],
                        {NID: NEW_TEXT, "KSTARTUP:2": OLD_TEXT, "KSTARTUP:3": NEW_TEXT, "KSTARTUP:4": NEW_TEXT})
        self.assertEqual(self.record(old, new)["recorded"], 1)
        (r,) = N.read_store(self.store)
        self.assertEqual((r["notice_id"], r["source_text"]), (NID, OLD_TEXT))
        self.assertEqual(r["changed"], ["application_end", "eligibility_text", "region_concept_ids", "structured", "source_text"])
        self.assertEqual(r["fields"][0], {"field": "application_end", "old": "2026-12-31", "new": "2027-01-15"})
        self.assertEqual({c["attribute"] for c in r["notice"]["conditions"]}, {"region", "business_age", "applicant_type"})
        self.assertNotIn("051-000-0000", json.dumps(r))
        self.assertEqual(cleaned.CLEANED, ROOT / "data" / "cleaned")  # 임시로 바꾼 경로를 되돌린다

    def test_rerun_adds_nothing(self):
        self.change()
        self.assertEqual(self.change()["recorded"], 0)
        self.assertEqual(len(list(N.read_store(self.store))), 1)

    def test_keeps_last_versions_only(self):
        rows = [{"notice_id": "N", "hash": str(i)} for i in range(5)]
        kept, added = N.merge(rows[:1], rows[1:])
        self.assertEqual(([r["hash"] for r in kept], added), (["2", "3", "4"], 4))
        with mock.patch.object(N, "MAX_RECORDS", 2):
            kept, _ = N.merge([], [{"notice_id": f"N{i}", "hash": "x"} for i in range(4)])
        self.assertEqual([r["notice_id"] for r in kept], ["N2", "N3"])
        back, added = N.merge([{"notice_id": "N", "hash": "a"}, {"notice_id": "N", "hash": "b"}], [{"notice_id": "N", "hash": "a"}])
        self.assertEqual((len(back), added), (3, 1))  # 되돌렸다가 다시 바꾼 것은 새 변경이다

    def test_backfill_from_older_snapshots_keeps_order_and_is_idempotent(self):
        a, b = self.snap("a", [notice()], {NID: OLD_TEXT}), self.snap("b", [notice(**NEW)], {NID: NEW_TEXT})
        c = self.snap("c", [notice(**{**NEW, "title": "세 번째 이름"})], {NID: NEW_TEXT})
        self.record(b, c)
        for _ in range(2):
            self.record(a, b, detected_at="2026-12-10T00:00:00+09:00")
        self.assertEqual([(r["old_snapshot"], r["source_text"]) for r in N.read_store(self.store)], [("a", OLD_TEXT), ("b", NEW_TEXT)])

    def test_mass_text_change_is_our_processing_not_a_correction(self):
        ids = [f"BIZINFO:{i}" for i in range(4)]
        old = self.snap("a", [notice(i) for i in ids] + [notice()], {**{i: OLD_TEXT for i in ids}, NID: OLD_TEXT})
        new = self.snap("b", [notice(i) for i in ids] + [notice(**NEW)], {**{i: NEW_TEXT for i in ids}, NID: NEW_TEXT})
        with mock.patch.object(N, "TEXT_LIMIT", 3):
            r = self.record(old, new)
        self.assertEqual((r["skipped_as_processing_change"], r["recorded"]), ({"text": 4}, 1))

    def test_reopened_notice_is_compared_with_the_archive(self):
        archive = self.snap("closed", [{**notice(), "is_open": False}], {NID: OLD_TEXT})
        self.assertEqual(self.record(self.snap("a", [], {}), self.snap("b", [notice(**NEW)], {NID: NEW_TEXT}), archive=archive)["recorded"], 1)

    def test_long_field_keeps_the_part_that_changed(self):
        (f,) = N.field_diffs({"body_text": "가" * 5000 + "옛 내용"}, {"body_text": "가" * 5000 + "새 내용"}, ["body_text"])
        self.assertTrue(f["old"].endswith("옛 내용") and f["new"].endswith("새 내용") and len(f["old"]) < N.CLIP)

    def test_dry_run_writes_nothing(self):
        old, new = self.snap("a", [notice()], {NID: OLD_TEXT}), self.snap("b", [notice(**NEW)], {NID: NEW_TEXT})
        self.assertEqual(self.record(old, new, dry_run=True)["source_changed"], 1)
        self.assertFalse(self.store.exists())


class CompareTest(Base):
    def test_conditions_text_and_verdicts_side_by_side(self):
        self.change()
        d = self.compare(self.engine())
        self.assertEqual((d["state"], d["newer"], d["notes"], d["as_of"]), ("STORED", "지금 공고", [], "2026-12-27"))
        rows = {(c["layer"], c["label"], c["change"]): (c["old"] and c["old"]["text"], c["new"] and c["new"]["text"]) for c in d["conditions"]}
        self.assertEqual(rows[("body", "업력", "CHANGED")], ("3년 이하", "7년 이하"))
        self.assertEqual(rows[("body", "사업장 소재지", "REMOVED")], ("부산광역시", None))
        self.assertEqual(rows[("form", "사업장 소재지", "CHANGED")], ("부산", "전국"))
        self.assertEqual(rows[("form", "신청 대상", "SAME")], ("일반기업", "일반기업"))
        self.assertEqual([x["op"] for x in d["text"]], ["removed", "removed", "added", "added", "same"])
        self.assertEqual([f["label"] for f in d["fields"]], ["접수 마감"])  # 자격 글은 원문 비교에서 보인다
        got = {p["name"]: (p["old"]["verdict"], p["new"]["verdict"], p["changed"]) for p in d["impact"]}
        self.assertEqual(got["경기 6년 차 벤처기업"], ("NOT_ELIGIBLE", "ELIGIBLE", True))
        self.assertEqual(got["부산 2년 차 소상공인"], ("ELIGIBLE", "ELIGIBLE", False))
        self.assertEqual(got["전남 12년 차 사회적기업"][:2], ("NOT_ELIGIBLE", "NOT_ELIGIBLE"))

    def test_new_side_equals_the_service_verdict(self):
        """지금 판의 판정은 서비스가 내는 판정과 같아야 한다."""
        from api.schemas.eligibility import ApplicantProfile
        from api.services.eligibility import EngineEligibilityService

        self.change()
        e = self.engine()
        service = EngineEligibilityService.__new__(EngineEligibilityService)
        service._engine, service._chunks_by = e, {}
        d = self.compare(e)
        for (name, _, region, facts), shown in zip(svc.PROFILES, d["impact"]):
            with mock.patch.object(service, "_row", lambda r, *a: {"basic_met": False, "verdict": r["verdict"]}), \
                    mock.patch("api.services.eligibility.EligibilityResponse", lambda **k: k):
                r = service.judge_notice(NID, ApplicantProfile(region=resolve_region(region)[0], **facts))
            self.assertEqual(shown["new"]["verdict"], r["results"][0]["verdict"], name)

    def test_unread_new_text_is_not_called_deleted(self):
        self.change()
        d = self.compare(self.engine(tables=()))
        self.assertEqual({c["change"] for c in d["conditions"] if c["layer"] == "body"}, {"NOT_COMPARED"})
        self.assertIn("아직 읽지 않아", d["notes"][0])

    def test_older_version_is_compared_with_the_next_one(self):
        self.change()
        self.record(self.snap("b", [notice(**NEW)], {NID: NEW_TEXT}), self.snap("c", [notice(**{**NEW, "title": "세 번째 이름"})], {NID: NEW_TEXT}))
        d = self.compare(self.engine())
        self.assertEqual((len(d["versions"]), d["text"], d["text_compared"], [f["new"] for f in d["fields"]]), (2, [], True, ["세 번째 이름"]))
        older = self.compare(self.engine(), version=d["versions"][1]["version_id"])
        self.assertEqual((older["newer"], older["fields"][0]["new"]), ("그다음 판", "2027-01-15"))
        self.assertIsNone(self.compare(self.engine(), version="none"))

    def test_review_queue_text_when_no_version_is_stored(self):
        row = {"notice_id": NID, "title": "창업기업 지원사업", "stale_source": True, "source_text": OLD_TEXT, "gold_conditions": [
            {"condition_type": "ELIGIBILITY", "field": "BUSINESS_AGE", "operator": "LTE", "value": 3, "unit": "YEAR", "raw_text": "업력 3년 이내"},
            {"condition_type": "EXCLUSION", "field": "OTHER", "operator": "EXISTS", "value": None, "raw_text": "휴업 중인 기업"}]}
        d = self.compare(self.engine(), row)
        self.assertEqual((d["state"], d["impact"], d["fields"]), ("REVIEW_ONLY", [], []))
        self.assertEqual([(c["change"], c["label"]) for c in d["conditions"]], [("CHANGED", "업력"), ("REMOVED", "제외: 그 밖의 조건")])
        self.assertTrue(d["text"])
        gone = svc.compare(None, svc.ChangeStore(self.store), NID, row, None)  # 지금 데이터에 없는 공고
        self.assertEqual((gone["text_compared"], {c["change"] for c in gone["conditions"]}), (False, {"NOT_COMPARED"}))
        self.assertIn("지금 공고 데이터에 없어", " ".join(gone["notes"]))

    def test_missing_old_text_is_said_plainly(self):
        d = self.compare(self.engine(), None, {"title": "x", "version": 2})
        self.assertEqual((d["state"], d["conditions"], d["text"], d["text_compared"], d["impact"]), ("NONE", [], [], False, []))
        self.assertIn("남아 있지 않습니다", d["notes"][0])
        self.assertIn("바뀐 기록이 없는", self.compare(self.engine(), None, {"version": 1})["notes"][0])

    def test_condition_read_once_of_three_is_left_out(self):
        t = json.loads(json.dumps(OLD_TABLE))
        t["tables"][0]["common"].append(cond("other", "한 번만 읽힌 조건"))
        self.assertNotIn("한 번만 읽힌 조건", [c["text"] for c in svc._from_table(t)])

    def test_region_with_and_without_province_is_the_same(self):
        def change(a, b):
            return svc.diff_conditions([svc._condition("body", "region", a)], [svc._condition("body", "region", b)])[0]["change"]
        self.assertEqual(change("당진시", "충청남도 당진시"), "SAME")
        self.assertEqual(change("충청남도", "충청남도 당진시"), "CHANGED")
        self.assertEqual(change("중구", "부산광역시 중구"), "CHANGED")

    def test_human_reviewed_condition_text(self):
        for c, text in (({"attribute": "founder_age", "operator": "LTE", "raw_value": 39, "unit": "YEAR"}, "39세 이하"),
                        ({"attribute": "employee_count", "operator": "BETWEEN", "raw_value": [5, 50], "unit": "PERSON"}, "5~50명"),
                        ({"attribute": "region", "operator": "NOT_IN", "raw_value": ["서울특별시"]}, "서울특별시 제외"),
                        ({"attribute": "quality", "operator": "EXISTS", "raw_value": True, "evidence": "수출 실적 보유"}, "수출 실적 보유")):
            self.assertEqual(svc._from_gold(c)["text"], text)


class ApiTest(Base):
    def setUp(self):
        super().setUp()
        self.app, self.user = create_app(), CurrentUser("u", "reviewer")
        self.queue = mock.Mock()
        self.queue.available.return_value = True
        self.queue.rows.return_value = [{"notice_id": "BIZINFO:9", "title": "검수한 공고", "source_system": "BIZINFO", "stale_source": True},
                                        {"notice_id": "BIZINFO:8", "stale_source": False}]
        self.queue.get.return_value = None
        raw = {NID: {"title": "창업기업 지원사업", "source_system": "KSTARTUP", "version": 1}, "BIZINFO:7": {"title": "글이 없는 공고", "source_system": "BIZINFO", "version": 2}}
        o = self.app.dependency_overrides
        o[get_current_user] = lambda: self.user
        o[changes.get_change_store] = lambda: svc.ChangeStore(self.store)
        o[deps.get_review_store] = lambda: self.queue
        o[deps.cleaned_raw] = lambda: raw
        o[deps.get_eligibility_service] = lambda: SimpleNamespace(_engine=self.live_engine)
        self.live_engine = self.engine()
        self.change()
        self.c = TestClient(self.app)

    def test_list_and_filters(self):
        d = self.c.get("/api/admin/changes").json()
        self.assertEqual([(x["notice_id"], x["state"]) for x in d["items"]], [(NID, "STORED"), ("BIZINFO:9", "REVIEW_ONLY"), ("BIZINFO:7", "NONE")])
        self.assertEqual((d["counts"], d["partial"]), ({"STORED": 1, "REVIEW_ONLY": 1, "NONE": 1}, False))
        self.assertIn("접수 마감", d["items"][0]["changed"])
        for q, ids in (("state=NONE", ["BIZINFO:7"]), ("open_only=true", [NID]), ("source=BIZINFO&limit=1", ["BIZINFO:9"]), ("q=검수한", ["BIZINFO:9"]),
                       ("offset=2", ["BIZINFO:7"])):
            self.assertEqual([x["notice_id"] for x in self.c.get(f"/api/admin/changes?{q}").json()["items"]], ids, q)

    def test_detail(self):
        r = self.c.get(f"/api/admin/changes/{NID}")
        self.assertEqual((r.status_code, r.json()["state"], len(r.json()["impact"])), (200, "STORED", 5))
        self.assertEqual(self.c.get("/api/admin/changes/none").status_code, 404)
        r = self.c.get("/api/admin/changes/BIZINFO:7").json()  # 목록에 있으면 엔진에 없어도 열린다
        self.assertEqual((r["state"], r["title"], r["source_system"]), ("NONE", "글이 없는 공고", "BIZINFO"))

    def test_queue_failure_still_shows_stored_versions(self):
        self.queue.rows.side_effect = self.queue.get.side_effect = RuntimeError("x")
        d = self.c.get("/api/admin/changes").json()
        self.assertEqual((d["partial"], d["counts"]["STORED"]), (True, 1))
        self.assertEqual(self.c.get(f"/api/admin/changes/{NID}").json()["state"], "STORED")

    def test_ordinary_user_is_refused(self):
        self.user = CurrentUser("u", "user")
        for path in ("", f"/{NID}"):
            self.assertEqual(self.c.get(f"/api/admin/changes{path}").status_code, 403)


if __name__ == "__main__":
    unittest.main()
