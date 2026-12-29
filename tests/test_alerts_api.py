"""관심 공고·알림 설정 API(/api/me/saved-notices, /api/me/alerts) 시험. Supabase REST는 메모리 가짜로 바꾼다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_alerts_api -v
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api.core.config import get_settings  # noqa: E402
from api.dependencies.auth import CurrentUser, get_current_user  # noqa: E402
from api.dependencies.consent import CONSENT_VERSION  # noqa: E402
from api.main import create_app  # noqa: E402
from api.repositories.supabase_rest import SupabaseError  # noqa: E402
from api.routers import alerts  # noqa: E402

A = "00000000-0000-0000-0000-00000000000a"
B = "00000000-0000-0000-0000-00000000000b"
COND_A = "00000000-0000-0000-0000-0000000000d1"
COND_B = "00000000-0000-0000-0000-0000000000d2"


def _agreed(uid: str) -> dict:
    """필수 동의를 마친 사용자의 consents 행."""
    return {"user_id": uid, "terms": True, "privacy": True, "terms_version": CONSENT_VERSION}


def _match(row: dict, filters: dict) -> bool:
    for k, v in (filters or {}).items():
        op, _, val = v.partition(".")
        got = row.get(k)
        if op == "in":
            if got not in val.strip("()").split(","):
                return False
            continue
        assert op == "eq", v
        if (str(got).lower() if isinstance(got, bool) else str(got)) != val:  # PostgREST는 불리언을 true/false로 쓴다
            return False
    return True


class FakeDb:
    """SupabaseRest와 같은 메서드만 흉내 낸다. 호출한 필터를 남겨 사용자 ID로 걸렀는지 본다."""

    def __init__(self):
        self.tables = {"saved_notices": [], "alert_settings": [], "consents": [_agreed(A), _agreed(B)],
                       "user_conditions": [{"id": COND_A, "user_id": A, "name": "내 조건", "kind": "SUPPORT"},
                                           {"id": COND_B, "user_id": B, "name": "남의 조건", "kind": "SUPPORT"}]}
        self.calls: list[tuple] = []
        self.fail = False

    def _guard(self, op, table, filters=None):
        self.calls.append((op, table, dict(filters or {})))
        if self.fail:
            raise SupabaseError(500, "XX000", table)

    def select(self, table, columns="*", filters=None, order=None, limit=None):
        self._guard("select", table, filters)
        rows = [dict(r) for r in self.tables[table] if _match(r, filters)]
        return rows[:limit] if limit else rows

    def upsert(self, table, rows, on_conflict, ignore_duplicates=False, returning=False):
        self._guard("upsert", table)
        keys = on_conflict.split(",")
        out = []
        for row in rows:
            cur = next((r for r in self.tables[table] if all(r.get(k) == row[k] for k in keys)), None)
            if cur is None:
                cur = {"created_at": "2026-12-02T00:00:00+00:00", **row}
                self.tables[table].append(cur)
            elif not ignore_duplicates:
                cur.update(row, updated_at="2026-12-02T01:00:00+00:00")
            out.append(dict(cur))
        return out if returning else []

    def insert(self, table, rows, returning=False):
        self._guard("insert", table)
        out = []
        for i, row in enumerate(rows):
            cur = {"id": f"00000000-0000-0000-0000-0000000000e{i}", "updated_at": "2026-12-03T00:00:00+00:00", **row}
            self.tables[table].append(cur)
            out.append(dict(cur))
        return out if returning else []

    def update(self, table, filters, values, returning=True):
        self._guard("update", table, filters)
        out = []
        for r in self.tables[table]:
            if _match(r, filters):
                r.update(values, updated_at="2026-12-03T01:00:00+00:00")
                out.append(dict(r))
        return out if returning else []

    def delete(self, table, filters):
        self._guard("delete", table, filters)
        self.tables[table] = [r for r in self.tables[table] if not _match(r, filters)]


class AlertsApiTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.db = FakeDb()
        self.user = CurrentUser(A, "user")
        self.app.dependency_overrides[get_current_user] = lambda: self.user
        self.app.dependency_overrides[alerts.get_alert_db] = lambda: self.db
        meta = {"BIZINFO:PBLN_1": {"title": "청년 창업 지원", "deadline": "2026-12-10", "source": "BIZINFO", "organization": "중기부",
                                   "apply_url": "https://apply.example.test/form", "detail_url": "https://notice.example.test/1"}}
        self.app.dependency_overrides[alerts.get_notice_meta] = lambda: meta.get
        self.c = TestClient(self.app)

    def test_saved_roundtrip_filters_by_user(self):
        self.assertEqual(self.c.put("/api/me/saved-notices/BIZINFO:PBLN_1").json(), {"notice_id": "BIZINFO:PBLN_1", "saved": True})
        self.assertEqual(self.c.put("/api/me/saved-notices/BIZINFO:PBLN_1").status_code, 200)  # 두 번 넣어도 한 행
        self.c.put("/api/me/saved-notices/KSTARTUP:9")
        self.db.tables["saved_notices"].append({"user_id": B, "notice_id": "BIZINFO:PBLN_2", "created_at": "x"})
        d = self.c.get("/api/me/saved-notices").json()
        self.assertEqual(d["total"], 2)
        first = d["items"][0]
        self.assertEqual((first["notice_id"], first["title"], first["deadline"], first["known"]), ("BIZINFO:PBLN_1", "청년 창업 지원", "2026-12-10", True))
        self.assertEqual((first["apply_url"], first["detail_url"]), ("https://apply.example.test/form", "https://notice.example.test/1"))
        self.assertEqual((d["items"][1]["title"], d["items"][1]["known"]), (None, False))  # 공고 데이터에 없는 ID
        self.assertIsNone(d["items"][1]["apply_url"])
        self.assertIsNone(d["items"][1]["detail_url"])
        self.assertEqual(self.c.delete("/api/me/saved-notices/BIZINFO:PBLN_1").json()["saved"], False)
        self.assertEqual([r["notice_id"] for r in self.db.tables["saved_notices"] if r["user_id"] == A], ["KSTARTUP:9"])
        self.assertEqual(len([r for r in self.db.tables["saved_notices"] if r["user_id"] == B]), 1)  # 남의 행은 그대로
        for op, table, f in self.db.calls:  # 서비스 키라 RLS가 없다: 읽기·지우기는 늘 내 ID로 거른다
            if op in ("select", "delete") and table == "saved_notices":
                self.assertEqual(f.get("user_id"), f"eq.{A}")

    def test_new_notice_frequency(self):
        self.assertEqual(self.c.get("/api/me/alerts").json()["new_notice_frequency"], "daily")
        self.assertEqual(self.c.put("/api/me/alerts", json={"new_notice_frequency": "weekly"}).json()["new_notice_frequency"], "weekly")
        self.assertEqual(self.c.put("/api/me/alerts", json={"deadline_days": 5}).json()["new_notice_frequency"], "weekly")  # 안 보내면 그대로
        self.assertEqual(self.c.put("/api/me/alerts", json={"new_notice_frequency": "hourly"}).status_code, 422)

    def test_frequency_before_migration(self):
        """칸을 만들기 전 DB: 설정은 전처럼 저장되고, 주 1회만 분명히 거절한다."""
        real, wrote = self.db.select, []

        def select(table, columns="*", *a, **k):
            if alerts.FREQUENCY in columns:
                raise SupabaseError(400, "42703", table)
            return real(table, columns, *a, **k)

        upsert = self.db.upsert
        with mock.patch.object(self.db, "select", select), \
                mock.patch.object(self.db, "upsert", lambda t, rows, *a, **k: (wrote.extend(rows), upsert(t, rows, *a, **k))[1]):
            self.assertIsNone(self.c.get("/api/me/alerts").json()["new_notice_frequency"])
            r = self.c.put("/api/me/alerts", json={"deadline_days": 7, "new_notice_frequency": "daily"})
            self.assertEqual((r.status_code, r.json()["deadline_days"], r.json()["new_notice_frequency"]), (200, 7, None))
            self.assertNotIn(alerts.FREQUENCY, wrote[-1])
            r = self.c.put("/api/me/alerts", json={"new_notice_frequency": "weekly"})
            self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (503, "FREQUENCY_NOT_READY"))

    def test_doc_reminder_and_before_migration(self):
        self.assertIs(self.c.get("/api/me/alerts").json()["doc_reminder"], False)
        self.assertIs(self.c.put("/api/me/alerts", json={"email_enabled": True, "doc_reminder": True}).json()["doc_reminder"], True)
        self.assertIs(self.c.put("/api/me/alerts", json={"email_enabled": True}).json()["doc_reminder"], True)  # 보내지 않으면 그대로
        select = self.db.select

        def old(table, columns="*", *a, **k):  # 20261229000000_doc_renewal.sql 적용 전
            if "doc_reminder" in columns:
                raise SupabaseError(400, "42703", table)
            return select(table, columns, *a, **k)

        with mock.patch.object(self.db, "select", old):
            d = self.c.get("/api/me/alerts").json()
            self.assertEqual((d["doc_reminder"], d["new_notice_frequency"]), (None, "daily"))
            self.assertEqual(self.c.put("/api/me/alerts", json={"email_enabled": True, "new_notice_frequency": "weekly"}).status_code, 200)
            r = self.c.put("/api/me/alerts", json={"email_enabled": True, "doc_reminder": True})
            self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (503, "DOC_REMINDER_NOT_READY"))

    def test_delivery_history_is_mine_only(self):
        row = {"kind": "DEADLINE", "notice_id": "BIZINFO:PBLN_1", "status": "SENT", "sent_at": "2026-12-28T00:00:00+00:00"}
        self.db.tables["alert_deliveries"] = [{**row, "user_id": A}, {**row, "user_id": B, "notice_id": "BIZINFO:남의것"},
                                              {**row, "user_id": A, "kind": "DOC_RENEW", "notice_id": "DOC:vat:20260601:1"},
                                              {**row, "user_id": A, "notice_id": "KSTARTUP:9", "status": "SKIPPED"}]
        d = self.c.get("/api/me/alert-deliveries").json()
        self.assertEqual([(x["kind"], x["notice_id"], x["title"]) for x in d["items"]],
                         [("DEADLINE", "BIZINFO:PBLN_1", "청년 창업 지원"), ("DOC_RENEW", None, "부가세 과세표준증명")])
        self.assertNotIn(A, str(d))

    def test_saved_stage_and_memo(self):
        """신청 단계·메모(2026-12-16): 보낸 항목만 바꾸고, 내 행만, 관심 공고에 없으면 404, 'saved'·빈 메모는 NULL로 둔다."""
        self.c.put("/api/me/saved-notices/BIZINFO:PBLN_1")
        self.db.tables["saved_notices"].append({"user_id": B, "notice_id": "BIZINFO:PBLN_1", "created_at": "x"})
        item = self.c.get("/api/me/saved-notices").json()["items"][0]
        self.assertEqual((item["stage"], item["memo"]), ("saved", ""))  # 컬럼이 비어 있으면 저장 단계
        r = self.c.patch("/api/me/saved-notices/BIZINFO:PBLN_1", json={"stage": "preparing", "memo": "  담당자 통화 12/18 "})
        self.assertEqual(r.json(), {"notice_id": "BIZINFO:PBLN_1", "stage": "preparing", "memo": "담당자 통화 12/18"})
        r = self.c.patch("/api/me/saved-notices/BIZINFO:PBLN_1", json={"stage": "selected"})  # 메모는 그대로
        self.assertEqual((r.json()["stage"], r.json()["memo"]), ("selected", "담당자 통화 12/18"))
        mine = next(x for x in self.db.tables["saved_notices"] if x["user_id"] == A)
        other = next(x for x in self.db.tables["saved_notices"] if x["user_id"] == B)
        self.assertEqual((mine["stage"], other.get("stage")), ("selected", None))  # 남의 행은 그대로
        self.c.patch("/api/me/saved-notices/BIZINFO:PBLN_1", json={"stage": "saved", "memo": ""})
        self.assertEqual((mine["stage"], mine["memo"]), (None, None))
        for bad in ({}, {"stage": "done"}, {"memo": "x" * 301}):
            self.assertEqual(self.c.patch("/api/me/saved-notices/BIZINFO:PBLN_1", json=bad).status_code, 422, bad)
        r = self.c.patch("/api/me/saved-notices/KSTARTUP:9", json={"stage": "preparing"})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (404, "NOT_SAVED"))
        for op, table, f in self.db.calls:
            if op == "update" and table == "saved_notices":
                self.assertEqual(f.get("user_id"), f"eq.{A}")

    def test_saved_rejects_bad_id_and_limit(self):
        self.assertEqual(self.c.put("/api/me/saved-notices/%2E%2E%3Bdrop").status_code, 422)
        self.db.tables["saved_notices"] = [{"user_id": A, "notice_id": f"N:{i}"} for i in range(alerts.SAVED_LIMIT)]
        r = self.c.put("/api/me/saved-notices/N:new")
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (409, "SAVED_LIMIT"))
        self.assertEqual(self.c.put("/api/me/saved-notices/N:1").status_code, 200)  # 이미 있는 것은 상한과 관계없다

    def test_alerts_default_and_update(self):
        d = self.c.get("/api/me/alerts").json()
        self.assertEqual((d["email_enabled"], d["deadline_days"], d["new_notices"], d["condition_id"], d["consent_at"]), (False, 3, False, None, None))
        self.assertEqual(d["conditions"], [{"id": COND_A, "name": "내 조건", "kind": "SUPPORT"}])  # 남의 조건은 안 보인다
        r = self.c.put("/api/me/alerts", json={"email_enabled": True, "deadline_days": 7, "new_notices": True, "condition_id": COND_A})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["email_enabled"])
        self.assertEqual((d["deadline_days"], d["condition_id"]), (7, COND_A))
        consent = d["consent_at"]
        self.assertTrue(consent)
        d2 = self.c.put("/api/me/alerts", json={"email_enabled": True, "deadline_days": 5}).json()
        self.assertEqual(d2["consent_at"], consent)  # 켜 둔 채 바꾸면 처음 동의 시각을 둔다
        self.assertEqual(self.c.get("/api/me/alerts").json()["deadline_days"], 5)
        d3 = self.c.put("/api/me/alerts", json={"email_enabled": False}).json()
        self.assertEqual((d3["email_enabled"], d3["consent_at"]), (False, None))
        self.assertEqual(len(self.db.tables["alert_settings"]), 1)
        self.assertEqual(self.db.tables["alert_settings"][0]["user_id"], A)

    def test_alerts_validation(self):
        for bad in ({"deadline_days": 0}, {"deadline_days": 31}, {"condition_id": "not-uuid"}):
            self.assertEqual(self.c.put("/api/me/alerts", json=bad).status_code, 422, bad)
        r = self.c.put("/api/me/alerts", json={"condition_id": COND_B})
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (422, "INVALID_CONDITION"))
        self.assertEqual(self.db.tables["alert_settings"], [])

    def test_unavailable_paths(self):
        self.db.fail = True
        r = self.c.get("/api/me/saved-notices")
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (503, "ALERTS_UNAVAILABLE"))
        self.db.fail = False
        self.user = CurrentUser("local-dev", "user", dev=True)
        self.assertEqual(self.c.get("/api/me/alerts").status_code, 503)

    def test_requires_login(self):
        del self.app.dependency_overrides[get_current_user]
        self.app.dependency_overrides[get_settings] = lambda: SimpleNamespace(environment="prod", dev_auth=False)
        self.assertEqual(self.c.get("/api/me/saved-notices").status_code, 401)

    def test_condition_roundtrip(self):
        self.assertEqual(self.c.get("/api/me/condition").json()["form"], None)
        form = {"region": "REGION:1100000000", "pre_founder": "yes", "applicant_type": ["일반인"]}
        d = self.c.put("/api/me/condition", json={"form": form}).json()
        self.assertEqual(d["form"], form)
        rows = [r for r in self.db.tables["user_conditions"] if r.get("is_default")]
        self.assertEqual((len(rows), rows[0]["user_id"], rows[0]["kind"]), (1, A, "SUPPORT"))
        self.assertTrue(rows[0]["consent_at"])
        self.assertEqual([c["user_id"] for c in self.db.tables["consents"] if c.get("store_conditions")], [A])  # 저장 동의도 남긴다
        self.c.put("/api/me/condition", json={"form": {**form, "pre_founder": "no"}})  # 덮어쓴다(새 행 아님)
        self.assertEqual(len([r for r in self.db.tables["user_conditions"] if r.get("is_default")]), 1)
        self.assertEqual(self.c.get("/api/me/condition").json()["form"]["pre_founder"], "no")
        self.assertIn(rows[0]["id"], [c["id"] for c in self.c.get("/api/me/alerts").json()["conditions"]])  # 알림 지역 조건으로 고를 수 있다
        self.assertEqual(self.c.delete("/api/me/condition").json()["form"], None)
        self.assertEqual(self.c.get("/api/me/condition").json()["form"], None)
        self.assertTrue(any(r["id"] == COND_B for r in self.db.tables["user_conditions"]))  # 남의 조건은 그대로

    def test_condition_keeps_sort_pref(self):
        """보는 순서(2026-12-16 멘토링, 팀 검토 전)는 조건과 함께 저장한다."""
        d = self.c.put("/api/me/condition", json={"form": {"region": "REGION:1100000000", "sort_pref": "relevance_amount"}}).json()
        self.assertEqual(d["form"]["sort_pref"], "relevance_amount")

    def test_condition_rejects_unknown_fields(self):
        for bad in ({"email": "a@b.c"}, {"region": ["x"]}, {"applicant_type": "일반인"}, {"region": "x" * 41}, {"sort_pref": "random"}):
            r = self.c.put("/api/me/condition", json={"form": bad})
            self.assertEqual(r.status_code, 422, bad)
        self.assertFalse(any(r.get("is_default") for r in self.db.tables["user_conditions"]))
        self.assertFalse([c for c in self.db.tables["consents"] if c.get("store_conditions")])  # 거부되면 동의도 남기지 않는다

    def test_not_configured(self):
        del self.app.dependency_overrides[alerts.get_alert_db]
        self.app.dependency_overrides[get_settings] = lambda: SimpleNamespace(supabase_url=None, supabase_secret_key=None)
        r = self.c.get("/api/me/alerts")
        self.assertEqual((r.status_code, r.json()["detail"]["error"]["code"]), (503, "ALERTS_NOT_CONFIGURED"))


if __name__ == "__main__":
    unittest.main()
