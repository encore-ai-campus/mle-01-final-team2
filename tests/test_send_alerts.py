"""알림 발송 도구(tools/send_alerts.py) 시험. Supabase·SES·Auth 관리자 API는 가짜로 바꾼다. 네트워크 없이 돈다.

실행: python -m unittest tests.test_send_alerts -v
"""
import importlib.util
import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import send_alerts as S  # noqa: E402
from tools.graphrag.regions import RegionGraph  # noqa: E402

A = "00000000-0000-0000-0000-00000000000a"
B = "00000000-0000-0000-0000-00000000000b"
SEOUL, BUSAN = "REGION:1100000000", "REGION:2600000000"
NOW = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)  # KST 2026-12-02 09:00


def notice(nid, end=None, pub="2026-12-02T08:00:00+09:00", region=None, title=None, is_open=True):
    return {"notice_id": nid, "title": title or f"공고 {nid}", "application_end": end, "published_at": pub, "is_open": is_open,
            "region_concept_ids": [region] if region else [], "region_tags_hint": [], "region_scope_hint": None}


NOTICES = {n["notice_id"]: n for n in [
    notice("N:soon", end="2026-12-04", pub="2026-11-01"),      # D-2
    notice("N:far", end="2026-12-30", pub="2026-11-01"),       # D-28
    notice("N:past", end="2026-12-01", pub="2026-11-01"),      # 마감 지남
    notice("N:seoul", end="2026-12-31", region=SEOUL),
    notice("N:busan", end="2026-12-31", region=BUSAN),
    notice("N:old", end="2026-12-31", pub="2026-11-20"),       # 하루보다 오래전 게시
]}


class FakeDb:
    def __init__(self, tables):
        self.tables = tables
        self.upserts = []

    def select(self, table, columns="*", filters=None, order=None, limit=None):
        rows = self.tables.get(table, [])
        for k, v in (filters or {}).items():
            op, _, val = v.partition(".")
            if op == "eq":
                rows = [r for r in rows if str(r.get(k)).lower() == val]
            elif op == "in":
                ids = set(val.strip("()").split(","))
                rows = [r for r in rows if r.get(k) in ids]
        return [dict(r) for r in rows]

    def upsert(self, table, rows, on_conflict, ignore_duplicates=False, returning=False):
        self.upserts.append((table, on_conflict, rows))
        return []


def state(**over):
    base = {"settings": [{"user_id": A, "deadline_days": 3, "new_notices": True, "condition_id": "C1", "consent_at": "2026-12-01"}],
            "saved": [{"user_id": A, "notice_id": x} for x in ("N:soon", "N:far", "N:past", "N:gone")],
            "deliveries": [], "conditions": {"C1": {"id": "C1", "user_id": A, "conditions": {"region": SEOUL}}}}
    return {**base, **over}


class PlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rg = RegionGraph()

    def test_deadline_and_new_with_region(self):
        p = S.plan(state(), NOTICES, self.rg, NOW)
        self.assertEqual(len(p), 1)
        self.assertEqual([n["notice_id"] for n in p[0]["DEADLINE"]], ["N:soon"])  # 3일 안 · 지난 것·모르는 ID 빼고
        new = {n["notice_id"] for n in p[0]["NEW_NOTICE"]}
        self.assertIn("N:seoul", new)
        self.assertNotIn("N:busan", new)  # 고른 조건이 서울 → 다른 시도 공고는 뺀다
        self.assertNotIn("N:old", new)
        self.assertEqual(S.counts(p), {"users": 1, "DEADLINE": 1, "NEW_NOTICE": len(new)})

    def test_deadline_stage_policy_and_null_legacy_stage(self):
        rows = []
        for nid, stage in (("N:saved", "saved"), ("N:preparing", "preparing"), ("N:submitted", "submitted"),
                           ("N:selected", "selected"), ("N:rejected", "rejected"), ("N:null", None)):
            rows.append({"user_id": A, "notice_id": nid, "stage": stage})
        rows.append({"user_id": A, "notice_id": "N:missing"})  # old row without a stage value
        notices = {r["notice_id"]: notice(r["notice_id"], end="2026-12-04", pub="2026-11-01") for r in rows}
        st = state(saved=rows)
        st["settings"][0]["new_notices"] = False
        p = S.plan(st, notices, self.rg, NOW)
        self.assertEqual({n["notice_id"] for n in p[0]["DEADLINE"]},
                         {"N:saved", "N:preparing", "N:null", "N:missing"})

    def test_deadline_stage_is_isolated_per_user(self):
        same = notice("N:soon", end="2026-12-04", pub="2026-11-01")
        st = state(
            settings=[{"user_id": A, "deadline_days": 3, "new_notices": False, "consent_at": "x"},
                      {"user_id": B, "deadline_days": 3, "new_notices": False, "consent_at": "x"}],
            saved=[{"user_id": A, "notice_id": "N:soon", "stage": "submitted"},
                   {"user_id": B, "notice_id": "N:soon", "stage": "preparing"}],
            deliveries=[], conditions={},
        )
        p = S.plan(st, {"N:soon": same}, self.rg, NOW)
        self.assertEqual([(x["user_id"], [n["notice_id"] for n in x["DEADLINE"]]) for x in p], [(B, ["N:soon"])])

    def test_reverting_stage_respects_existing_delivery_dedupe_and_failed_retry(self):
        submitted = state(saved=[{"user_id": A, "notice_id": "N:soon", "stage": "submitted"}])
        submitted["settings"][0]["new_notices"] = False
        self.assertEqual(S.plan(submitted, NOTICES, self.rg, NOW), [])
        st = state(saved=[{"user_id": A, "notice_id": "N:soon", "stage": "preparing"}])
        st["settings"][0]["new_notices"] = False
        self.assertEqual([n["notice_id"] for n in S.plan(st, NOTICES, self.rg, NOW)[0]["DEADLINE"]], ["N:soon"])
        sent = {"user_id": A, "kind": "DEADLINE", "notice_id": "N:soon", "status": "SENT", "sent_at": "2026-12-01T00:00:00Z"}
        self.assertEqual(S.plan({**st, "deliveries": [sent]}, NOTICES, self.rg, NOW), [])
        failed = {**sent, "status": "FAILED"}
        p = S.plan({**st, "deliveries": [failed]}, NOTICES, self.rg, NOW)
        self.assertEqual([n["notice_id"] for n in p[0]["DEADLINE"]], ["N:soon"])
        self.assertEqual(p[0]["first_failed"]["DEADLINE:N:soon"], failed["sent_at"])

    def test_completed_saved_notice_is_excluded_from_new_notice_alert(self):
        st = state(saved=[{"user_id": A, "notice_id": "N:seoul", "stage": "submitted"}])
        notices = {**NOTICES, "N:other": notice("N:other", region=SEOUL)}
        p = S.plan(st, notices, self.rg, NOW)
        self.assertFalse(any(n["notice_id"] == "N:seoul" for n in p[0]["DEADLINE"]))
        self.assertNotIn("N:seoul", [n["notice_id"] for n in p[0]["NEW_NOTICE"]])
        self.assertIn("N:other", [n["notice_id"] for n in p[0]["NEW_NOTICE"]])  # 다른 새 공고 추천은 유지

    def test_dedupe_failed_retry_and_since(self):
        deliveries = [{"user_id": A, "kind": "DEADLINE", "notice_id": "N:soon", "status": "SENT", "sent_at": "2026-12-01T00:00:00Z"},
                      {"user_id": A, "kind": "NEW_NOTICE", "notice_id": "N:seoul", "status": "FAILED", "sent_at": "2026-12-01T00:00:00Z"},
                      {"user_id": A, "kind": "NEW_NOTICE", "notice_id": "N:x", "status": "SENT", "sent_at": "2026-12-03T00:00:00Z"}]
        p = S.plan(state(deliveries=deliveries), NOTICES, self.rg, NOW)
        self.assertEqual(p, [])  # 마감 알림은 이미 보냄, 새 공고는 마지막 발송(12-03) 뒤에 올라온 것이 없음
        deliveries[2]["sent_at"] = "2026-11-30T00:00:00Z"
        p = S.plan(state(deliveries=deliveries), NOTICES, self.rg, NOW)
        self.assertIn("N:seoul", [n["notice_id"] for n in p[0]["NEW_NOTICE"]])  # 실패한 것은 다시 보낸다

    def test_resend_skips_users_done_today(self):
        """같은 날 다시 보내기: 오늘 받은 사람은 새 공고가 남아 있어도 빼고, 실패한 사람·어제 받은 사람만 다시 본다."""
        uid = state()["settings"][0]["user_id"]

        def users(status, at, resend=True):
            row = {"user_id": uid, "kind": "NEW_NOTICE", "notice_id": "N:old", "status": status, "sent_at": at.isoformat()}
            return [x["user_id"] for x in S.plan(state(deliveries=[row]), NOTICES, self.rg, NOW, resend=resend)]
        self.assertIn(uid, users("SENT", NOW, resend=False))
        self.assertNotIn(uid, users("SENT", NOW))
        self.assertNotIn(uid, users("SKIPPED", NOW))
        self.assertIn(uid, users("FAILED", NOW))
        self.assertIn(uid, users("SENT", NOW - timedelta(days=1)))

    def test_weekly_new_notices(self):
        """주 1회: 월요일(KST)에만 지난 7일 새 공고를 보낸다. 관심 공고 마감 알림은 매일 그대로다."""
        def run(day, deliveries=()):
            st = state(deliveries=list(deliveries))
            st["settings"][0]["new_notice_frequency"] = "weekly"
            p = S.plan(st, NOTICES, self.rg, datetime(2026, 12, day, tzinfo=timezone.utc))
            return ([n["notice_id"] for n in p[0]["DEADLINE"]], [n["notice_id"] for n in p[0]["NEW_NOTICE"]]) if p else ([], [])

        self.assertEqual(run(2), (["N:soon"], []))  # 수요일
        self.assertEqual(run(7)[1], ["N:seoul"])  # 월요일: 12-02 공고도 들어온다. 11-20 공고는 빠진다
        sent = {"user_id": A, "kind": "NEW_NOTICE", "notice_id": "N:x", "status": "SENT", "sent_at": "2026-11-30T00:00:00Z"}
        self.assertEqual(run(7, [sent])[1], ["N:seoul"])
        self.assertEqual(run(8, [sent])[1], ["N:seoul"])  # 월요일 실행이 빠졌으면 다음 날 보낸다
        failed = {**sent, "notice_id": "N:seoul", "status": "FAILED", "sent_at": "2026-12-07T00:00:00Z"}
        self.assertEqual(run(8, [failed])[1], ["N:seoul"])  # 월요일에 실패한 메일은 다음 날 다시
        self.assertEqual(run(9, [{**sent, "sent_at": "2026-12-07T00:00:00Z"}])[1], [])

    def test_state_without_frequency_column(self):
        from api.repositories.supabase_rest import SupabaseError

        class OldDb(FakeDb):
            code = "42703"

            def select(self, table, columns="*", *a, **k):
                if "new_notice_frequency" in columns:
                    raise SupabaseError(400, self.code, table)
                return super().select(table, columns, *a, **k)

        db = OldDb({"alert_settings": [{"user_id": A, "email_enabled": True, "consent_at": "x"}]})
        self.assertEqual(len(S.fetch_state(db)["settings"]), 1)
        db.code = "57014"  # 다른 오류까지 '칸이 없다'로 읽지 않는다
        with self.assertRaises(SupabaseError):
            S.fetch_state(db)

    def test_no_region_cap_and_off(self):
        many = {f"N:{i}": notice(f"N:{i}", end="2026-12-31", region=BUSAN) for i in range(15)}
        st = state(saved=[], conditions={})
        p = S.plan(st, many, self.rg, NOW)
        self.assertEqual(len(p[0]["NEW_NOTICE"]), S.NEW_CAP)  # 조건이 없으면 지역을 거르지 않고 10건까지
        st["settings"][0]["new_notices"] = False
        self.assertEqual(S.plan(st, many, self.rg, NOW), [])

    def test_full_condition_drops_not_eligible_new_only(self):
        form = {"region": SEOUL, "founder_age": "45", "pre_founder": "no", "business_types": ["해당 없음"], "revenue_million": "120"}
        st = state(conditions={"C1": {"id": "C1", "user_id": A, "conditions": form}})
        seen = []

        def judge(n, prof):
            seen.append(prof)
            return "NOT_ELIGIBLE" if n["notice_id"] in ("N:seoul", "N:no") else "NEEDS_CHECK"

        st["saved"].append({"user_id": A, "notice_id": "N:seoul"})  # 관심 공고 마감 알림은 판정으로 거르지 않는다
        p = S.plan(st, {**NOTICES, "N:seoul": notice("N:seoul", end="2026-12-03", region=SEOUL),
                       "N:no": notice("N:no", end="2026-12-31", region=SEOUL)}, self.rg, NOW, judge)
        self.assertEqual([n["notice_id"] for n in p[0]["NEW_NOTICE"]], [])
        self.assertIn("N:seoul", [n["notice_id"] for n in p[0]["DEADLINE"]])
        self.assertEqual(seen[0]["founder_age"], 45)
        self.assertIs(seen[0]["pre_founder"], False)
        self.assertEqual(seen[0]["business_types"], [])
        self.assertEqual(seen[0]["revenue_krw"], 120_000_000)
        # 판정을 모르면(None) 빼지 않는다
        p = S.plan(state(), NOTICES, self.rg, NOW, lambda n, prof: None)
        self.assertEqual([n["notice_id"] for n in p[0]["NEW_NOTICE"]], ["N:seoul"])

    def test_filed_notices_get_no_deadline_alert(self):
        """이미 낸 공고(제출 완료·선정·미선정)는 마감을 알리지 않는다. 저장·준비 중은 알린다."""
        for stage, want in ((None, 1), ("saved", 1), ("preparing", 1), ("submitted", 0), ("selected", 0), ("rejected", 0)):
            st = state(saved=[{"user_id": A, "notice_id": "N:soon", "stage": stage}])
            st["settings"][0]["new_notices"] = False
            p = S.plan(st, NOTICES, self.rg, NOW)
            self.assertEqual(sum(len(x["DEADLINE"]) for x in p), want, stage)

    def test_new_notices_skip_saved_and_same_notice_from_other_portal(self):
        t = "2026년 청년 창업 매장 입점자 모집 공고"
        ns = {n["notice_id"]: n for n in [
            {**notice("BIZINFO:1", end="2026-12-31", title=t), "org_raw": "한국도로공사"},
            {**notice("KSTARTUP:1", end="2026-12-31", title="2026년 청년창업매장 입점자 모집공고 "), "org_raw": "도로공사"},
            {**notice("KSTARTUP:2", end="2026-12-30", title=t), "org_raw": "도로공사"},  # 마감이 다르면 다른 공고
            {**notice("N:a", end="2026-12-31", title="입주기업 모집"), "org_raw": "가 센터"},
            {**notice("N:b", end="2026-12-31", title="입주기업 모집"), "org_raw": "나 센터"},  # 짧은 제목은 기관이 다르면 다른 공고
        ]}

        def new(**over):
            p = S.plan(state(**{"saved": [], **over}), ns, self.rg, NOW)
            return {n["notice_id"] for x in p for n in x["NEW_NOTICE"]}

        got = new()
        self.assertEqual(len(got & {"BIZINFO:1", "KSTARTUP:1"}), 1)
        self.assertLessEqual({"KSTARTUP:2", "N:a", "N:b"}, got)
        self.assertEqual(new(saved=[{"user_id": A, "notice_id": "BIZINFO:1"}]), {"KSTARTUP:2", "N:a", "N:b"})  # 관심 공고와 그 쌍둥이
        sent = [{"user_id": A, "kind": "NEW_NOTICE", "notice_id": "KSTARTUP:1", "status": "SENT", "sent_at": "2026-12-01T00:00:00Z"}]
        self.assertEqual(new(deliveries=sent), {"KSTARTUP:2", "N:a", "N:b"})  # 어제 다른 포털 것으로 보냈다

    def test_same_notice_with_missing_deadline_or_clearer_verdict(self):
        t = "2026년 기술창업 투자연계 지원계획 통합 공고"
        ns = {n["notice_id"]: n for n in [notice("BIZINFO:1", end=None, title=t, region=SEOUL, pub="2026-12-02"), notice("KSTARTUP:1", end="2026-12-31", title=t, region=SEOUL)]}
        form = {"region": SEOUL, "founder_age": "30"}

        def new(verdicts, **over):
            p = S.plan(state(**{"saved": [], "conditions": {"C1": {"id": "C1", "user_id": A, "conditions": form}}, **over}), ns, self.rg, NOW,
                       lambda n, prof: verdicts.get(n["notice_id"], "NEEDS_CHECK"))
            return [n["notice_id"] for x in p for n in x["NEW_NOTICE"]]

        self.assertEqual(len(new({})), 1)  # 한쪽 포털에 마감일이 비어 있어도 같은 공고다
        self.assertEqual(new({"KSTARTUP:1": "ELIGIBLE"}), ["KSTARTUP:1"])
        self.assertEqual(new({"BIZINFO:1": "ELIGIBLE"}), ["BIZINFO:1"])
        self.assertEqual(new({"KSTARTUP:1": "NOT_ELIGIBLE"}), [])  # 한쪽이 신청 불가로 확인되면 쌍둥이도 추천하지 않는다
        self.assertEqual(new({}, saved=[{"user_id": A, "notice_id": "KSTARTUP:1"}]), [])

    def test_one_broken_user_does_not_stop_others(self):
        st = state(conditions={"C1": {"id": "C1", "user_id": A, "conditions": {"region": SEOUL, "employees": "inf", "sort_pref": ["x"]}}})
        self.assertTrue(S.plan(st, NOTICES, self.rg, NOW, lambda n, prof: None))  # 이상한 저장 값은 모름으로 본다
        other = "00000000-0000-0000-0000-00000000000b"
        st["settings"].append({**st["settings"][0], "user_id": other, "deadline_days": "숫자 아님"})
        st["saved"].append({"user_id": other, "notice_id": "N:soon"})
        broken = []
        self.assertEqual([x["user_id"] for x in S.plan(st, NOTICES, self.rg, NOW, None, False, broken)], [A])
        self.assertEqual(broken, ["ValueError"])

    def test_fitting_notices_take_the_slots_first(self):
        """자리는 10건: 최신이지만 확인이 필요한 공고 12건에 밀려 신청할 수 있는 공고가 빠지지 않는다."""
        ns = {f"N:{i:02}": notice(f"N:{i:02}", end="2026-12-31", title=f"서로 다른 지원사업 공고 {i}호", region=SEOUL) for i in range(12)}
        ns["N:fit"] = notice("N:fit", end="2026-12-20", pub="2026-12-01", title="조건이 맞는 공고", region=SEOUL)
        ns["N:basic"] = notice("N:basic", end="2026-12-10", pub="2026-12-01", title="기본 조건이 맞는 공고", region=SEOUL)
        fits = {"N:fit": "ELIGIBLE", "N:basic": "BASIC_MET"}

        def run(pref):
            form = {"region": SEOUL, "sort_pref": pref}
            p = S.plan(state(saved=[], conditions={"C1": {"id": "C1", "user_id": A, "conditions": form}}), ns, self.rg, NOW,
                       lambda n, prof: fits.get(n["notice_id"], "NEEDS_CHECK"))
            return p[0]

        item = run("")
        self.assertEqual([n["notice_id"] for n in item["NEW_NOTICE"]][:2], ["N:fit", "N:basic"])
        self.assertEqual((len(item["NEW_NOTICE"]), item["new_info"]["total"]), (10, 14))
        _, text, html = S.compose(item, date(2026, 12, 2), "https://www.jiwongak.site")
        for body in (text, html):
            self.assertIn("조건이 맞는 공고부터", body)
            self.assertIn("새 공고 14건 중 10건", body)
            self.assertIn("/notices/N:fit?save=1", body)
        self.assertIn("내 조건: 조건 충족(참고)", text)
        by_deadline = [n["notice_id"] for n in run("deadline")["NEW_NOTICE"]]
        self.assertEqual(by_deadline[:2], ["N:basic", "N:fit"])  # 사용자가 고른 순서로 보인다

    def test_doc_renewal_every_half_year(self):
        def run(days, deliveries=()):
            at = (NOW - timedelta(days=days)).isoformat()
            st = state(saved=[], deliveries=list(deliveries), documents={A: [{"id": "f", "name": "1.national_tax-x", "created_at": at}]})
            st["settings"][0]["new_notices"] = False
            return S.plan(st, NOTICES, self.rg, NOW)

        self.assertEqual(run(181), [])
        p = run(182)
        rows = S.delivery_rows(p[0], "SENT", NOW)
        self.assertEqual([(r["kind"], r["notice_id"]) for r in rows], [("DOC_RENEW", "DOC:national_tax:20260603:1")])
        self.assertEqual(run(182, rows), [])  # 한 번만
        subj, text, html = S.compose(p[0], date(2026, 12, 2), "https://www.jiwongak.site")
        self.assertEqual(subj, "[지원각] 서류 갱신 1건")
        for body in (text, html):
            self.assertIn("갱신할 서류 1건", body)
            self.assertIn("국세 납세증명서", body)
            self.assertIn("/my/docs", body)

    def test_profile_from_form(self):
        self.assertIsNone(S.profile_from_form({}))
        self.assertIsNone(S.profile_from_form({"region": "", "applicant_type": [], "certifications": []}))
        self.assertIsNone(S.profile_from_form(None))
        f = S.profile_from_form({"sme_status": "expected", "sme_cert_valid_until": "2027-03-31", "employees": "x", "certifications": ["벤처기업", "해당 없음"]})
        self.assertIsNone(f["sme_cert_valid_until"])
        self.assertIsNone(f["employees"])
        self.assertEqual(f["certifications"], ["벤처기업"])

    def test_engine_judge_uses_evaluator(self):
        class Eng:
            rg = self.rg
            by_id = {"N:seoul": {"notice_id": "N:seoul"}}

        with mock.patch("tools.graphrag.evaluator.evaluate_notice", return_value={"verdict": "NOT_ELIGIBLE"}) as ev:
            j = S.engine_judge(Eng(), date(2026, 12, 2))
            self.assertEqual(j({"notice_id": "N:seoul"}, {"region": SEOUL}), "NOT_ELIGIBLE")
            self.assertIsNone(j({"notice_id": "N:none"}, {"region": SEOUL}))  # 엔진에 없는 공고
            self.assertIsNone(j({"notice_id": "N:seoul"}, {"founder_age": -3}))  # 형식이 틀린 조건
        self.assertEqual(ev.call_count, 1)

    def test_fetch_state_only_enabled_with_consent(self):
        db = FakeDb({"alert_settings": [{"user_id": A, "email_enabled": True, "consent_at": "x", "condition_id": None},
                                        {"user_id": B, "email_enabled": True, "consent_at": None, "condition_id": None}],
                     "saved_notices": [{"user_id": A, "notice_id": "N:1"}, {"user_id": B, "notice_id": "N:2"}],
                     "alert_deliveries": [], "user_conditions": []})
        st = S.fetch_state(db)
        self.assertEqual([s["user_id"] for s in st["settings"]], [A])
        self.assertEqual(st["saved"], [{"user_id": A, "notice_id": "N:1"}])
        self.assertEqual(S.fetch_state(FakeDb({"alert_settings": []}))["settings"], [])

    def test_stage_column_unavailable_suppresses_deadline_but_preserves_new_notices(self):
        from api.repositories.supabase_rest import SupabaseError

        class NoStageDb(FakeDb):
            def select(self, table, columns="*", *args, **kwargs):
                if table == "saved_notices" and "stage" in columns:
                    raise SupabaseError(400, "42703", table)
                return super().select(table, columns, *args, **kwargs)

        db = NoStageDb({"alert_settings": [{"user_id": A, "email_enabled": True, "consent_at": "x", "deadline_days": 3,
                                             "new_notices": True, "condition_id": "C1"}],
                        "saved_notices": [{"user_id": A, "notice_id": "N:soon"}], "alert_deliveries": [],
                        "user_conditions": [{"id": "C1", "user_id": A, "conditions": {"region": SEOUL}}]})
        out = io.StringIO()
        with redirect_stdout(out):
            st = S.fetch_state(db)
        self.assertFalse(st["deadline_stage_available"])
        self.assertIn("마감 알림을 생략", out.getvalue())
        p = S.plan(st, NOTICES, self.rg, NOW)
        self.assertFalse(any(x["DEADLINE"] for x in p))
        self.assertIn("N:seoul", [n["notice_id"] for n in p[0]["NEW_NOTICE"]])
        self.assertNotIn("N:soon", [n["notice_id"] for n in p[0]["NEW_NOTICE"]])


class DeliverTest(unittest.TestCase):
    def test_send_records_and_hides_addresses(self):
        rg = RegionGraph()
        p = S.plan(state(), NOTICES, rg, NOW)
        p.append({"user_id": B, "DEADLINE": [NOTICES["N:far"]], "NEW_NOTICE": []})
        db, sent = FakeDb({}), []
        emails = {A: "a@example.test", B: None}
        out = io.StringIO()
        with redirect_stdout(out):
            res = S.deliver(p, db, emails.get, lambda to, subj, body, html=None: sent.append((to, subj, body, html)), NOW, "https://site.test")
        self.assertEqual(len(sent), 1)
        to, subj, body, html = sent[0]
        self.assertIn('<table', html)
        self.assertIn('href="https://site.test/notices/N:soon"', html)
        self.assertEqual(to, "a@example.test")
        self.assertIn("관심 공고 마감 임박 1건", subj)
        self.assertIn("D-2", body)
        self.assertIn("https://site.test/notices/N:soon", body)
        self.assertIn("끌 수 있습니다", body)
        self.assertEqual(res["DEADLINE:SKIPPED"], 1)  # 주소가 없는 사용자
        self.assertEqual(res["DEADLINE:SENT"], 1)
        rows = [r for _, _, rs in db.upserts for r in rs]
        self.assertTrue(all(set(r) == {"user_id", "kind", "notice_id", "status", "sent_at"} for r in rows))  # 이메일 컬럼 없음
        self.assertTrue(all(oc == "user_id,kind,notice_id" for _, oc, _ in db.upserts))
        self.assertNotIn("example.test", out.getvalue())

    def test_send_failure_marked_failed(self):
        db = FakeDb({})
        item = [{"user_id": A, "DEADLINE": [NOTICES["N:soon"]], "NEW_NOTICE": []}]

        def boom(*a):
            raise RuntimeError("secret detail a@example.test")

        out = io.StringIO()
        with redirect_stdout(out):
            res = S.deliver(item, db, lambda uid: "a@example.test", boom, NOW, None)
        self.assertEqual(res, {"DEADLINE:FAILED": 1})
        self.assertNotIn("example.test", out.getvalue())

    def test_user_email_uses_admin_api(self):
        http = mock.Mock()
        http.get.return_value = mock.Mock(status_code=200, json=lambda: {"email": "a@example.test"})
        self.assertEqual(S.user_email(http, "https://x.supabase.co/rest/v1/", "k", A), "a@example.test")
        self.assertEqual(http.get.call_args.args[0], f"https://x.supabase.co/auth/v1/admin/users/{A}")
        http.get.return_value = mock.Mock(status_code=404)
        self.assertIsNone(S.user_email(http, "https://x.supabase.co", "k", A))


class MainTest(unittest.TestCase):
    def test_dry_run_prints_counts_only(self):
        db = FakeDb({"alert_settings": [{"user_id": A, "email_enabled": True, "consent_at": "x", "deadline_days": 3,
                                         "new_notices": False, "condition_id": None}],
                     "saved_notices": [{"user_id": A, "notice_id": "N:soon"}], "alert_deliveries": []})
        out = io.StringIO()
        with mock.patch.object(S.SupabaseRest, "from_env", return_value=db), mock.patch.object(S, "load_notices", return_value=NOTICES), \
                mock.patch.object(S, "datetime", wraps=datetime) as dt, mock.patch.object(S, "ses_sender") as ses, redirect_stdout(out):
            dt.now.return_value = NOW
            self.assertEqual(S.main([]), 0)
        ses.assert_not_called()
        self.assertEqual(db.upserts, [])
        self.assertIn('"DEADLINE": 1', out.getvalue())
        self.assertNotIn(A, out.getvalue())


class SesError(Exception):
    """botocore ClientError 모양(response 속성)만 흉내 낸다."""

    def __init__(self, code, message="", http=400):
        super().__init__(f"{code}: {message}")
        self.response = {"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": http}}


class EndpointConnectionError(Exception):  # botocore 연결 오류와 같은 이름
    pass


class FlakyDb(FakeDb):
    """fail(rows)가 True인 upsert는 예외를 낸다."""

    def __init__(self, tables, fail):
        super().__init__(tables)
        self.fail = fail

    def upsert(self, table, rows, on_conflict, ignore_duplicates=False, returning=False):
        if self.fail(rows):
            raise RuntimeError("db down")
        return super().upsert(table, rows, on_conflict)


def item(uid, *nids, kind="DEADLINE"):
    other = "NEW_NOTICE" if kind == "DEADLINE" else "DEADLINE"
    return {"user_id": uid, kind: [NOTICES[n] for n in nids], other: []}


def final_status(db):
    """마지막에 쓴 (user, kind, notice) → (status, sent_at)."""
    out = {}
    for _, _, rows in db.upserts:
        for r in rows:
            out[(r["user_id"], r["kind"], r["notice_id"])] = (r["status"], r["sent_at"])
    return out


class ReliabilityTest(unittest.TestCase):
    """발송 신뢰성(2026-12-04 사용자 결정, 팀 검토 전): 다시 시도·영구 오류·여러 날 상한·기록 실패·종료 코드."""

    def run_deliver(self, p, db, send, emails=None):
        waits = []
        with redirect_stdout(io.StringIO()) as out:
            res = S.deliver(p, db, (emails or {A: "a@example.test", B: "b@example.test"}).get, send, NOW, None, sleep=waits.append)
        self.assertNotIn("example.test", out.getvalue())
        return res, waits

    def test_classify(self):
        self.assertEqual(S.classify_send_error(SesError("TooManyRequestsException", http=429)), "transient")
        self.assertEqual(S.classify_send_error(SesError("Whatever", http=503)), "transient")
        self.assertEqual(S.classify_send_error(EndpointConnectionError()), "transient")
        self.assertEqual(S.classify_send_error(ConnectionResetError()), "transient")
        self.assertEqual(S.classify_send_error(SesError("MessageRejected", "Email address is not verified")), "permanent")
        self.assertEqual(S.classify_send_error(SesError("BadRequestException", "Illegal address")), "permanent")
        self.assertEqual(S.classify_send_error(SesError("BadRequestException", "address is on the suppression list")), "permanent")
        self.assertEqual(S.classify_send_error(SesError("SendingPausedException")), "other")  # 계정 문제: 다음 날 다시
        self.assertEqual(S.classify_send_error(RuntimeError("x")), "other")

    def test_transient_retry_then_success(self):
        calls = []

        def send(*a, **k):
            calls.append(1)
            if len(calls) <= 2:
                raise SesError("Throttling", "Maximum sending rate exceeded.", http=400)

        db = FakeDb({})
        res, waits = self.run_deliver([item(A, "N:soon")], db, send)
        self.assertEqual(len(calls), 3)
        self.assertEqual(waits, [2.0, 4.0])  # 지수 백오프
        self.assertEqual(res["DEADLINE:SENT"], 1)
        self.assertEqual(res["send_retries"], 2)
        self.assertEqual(final_status(db)[(A, "DEADLINE", "N:soon")][0], "SENT")
        self.assertFalse(S.run_failed(res))

    def test_transient_gives_up_after_attempts(self):
        calls = []

        def send(*a, **k):
            calls.append(1)
            raise EndpointConnectionError()

        res, _ = self.run_deliver([item(A, "N:soon")], FakeDb({}), send)
        self.assertEqual(len(calls), S.SEND_ATTEMPTS)
        self.assertEqual(res["DEADLINE:FAILED"], 1)
        self.assertTrue(S.run_failed(res))

    def test_permanent_not_retried_and_finalized_only_if_something_sent(self):
        calls = []

        def send(to, *a, **k):
            calls.append(to)
            if to == "a@example.test":
                raise SesError("MessageRejected", "Address blacklisted.")

        db = FakeDb({})
        res, waits = self.run_deliver([item(A, "N:soon"), item(B, "N:far")], db, send)
        self.assertEqual(calls.count("a@example.test"), 1)  # 다시 보내지 않는다
        self.assertEqual(waits, [])
        self.assertEqual(res["permanent_failures"], 1)
        self.assertEqual(res["DEADLINE:SENT"], 1)
        self.assertEqual(final_status(db)[(A, "DEADLINE", "N:soon")][0], "SKIPPED")  # 다른 사람은 보냈으니 끝낸다
        self.assertTrue(S.run_failed(res))
        # 한 통도 못 보냈으면(보내는 쪽 설정 문제일 수 있음) FAILED로 두고 다음 날 다시 본다
        db2 = FakeDb({})
        self.run_deliver([item(A, "N:soon")], db2, send)
        self.assertEqual(final_status(db2)[(A, "DEADLINE", "N:soon")][0], "FAILED")

    def test_cross_day_retry_cap(self):
        rg = RegionGraph()

        def failed(at):
            return [{"user_id": A, "kind": "DEADLINE", "notice_id": "N:soon", "status": "FAILED", "sent_at": at}]

        st = state(deliveries=failed("2026-11-30T00:00:00+00:00"), saved=[{"user_id": A, "notice_id": "N:soon"}])
        st["settings"][0]["new_notices"] = False
        p = S.plan(st, NOTICES, rg, NOW)  # 첫 실패 2일 전 → 아직 다시 보낸다
        self.assertEqual(p[0]["first_failed"], {"DEADLINE:N:soon": "2026-11-30T00:00:00+00:00"})
        db = FakeDb({})

        def boom(*a, **k):
            raise RuntimeError("x")

        self.run_deliver(p, db, boom)
        self.assertEqual(final_status(db)[(A, "DEADLINE", "N:soon")], ("FAILED", "2026-11-30T00:00:00+00:00"))  # 첫 실패 시각 유지
        st["deliveries"] = failed("2026-11-29T00:00:00+00:00")  # 첫 실패 3일 전 → 그만 보낸다
        self.assertEqual(S.plan(st, NOTICES, rg, NOW), [])
        st["deliveries"] = failed("2026-11-28T23:00:00+00:00")  # KST로는 11-29 08:00 → 3일 전
        self.assertEqual(S.plan(st, NOTICES, rg, NOW), [])

    def test_delivery_write_failure_continues_with_other_users(self):
        sent = []
        db = FlakyDb({}, fail=lambda rows: rows[0]["user_id"] == A)  # A의 기록은 늘 실패
        res, waits = self.run_deliver([item(A, "N:soon"), item(B, "N:far")], db, lambda to, *a, **k: sent.append(to))
        self.assertEqual(sent, ["b@example.test"])  # A는 '보냄 처리'를 못 잡아 보내지 않고, B는 보낸다
        self.assertEqual(res["write_failures"], 1)
        self.assertEqual(res["DEADLINE:SENT"], 1)
        self.assertEqual(len(waits), S.WRITE_ATTEMPTS - 1)  # 기록 쓰기는 다시 시도했다
        self.assertTrue(S.run_failed(res))

    def test_write_after_send_fails_keeps_claim_so_no_resend(self):
        sent = []
        db = FlakyDb({}, fail=lambda rows: rows[0]["status"] == "SENT")  # 보낸 뒤 기록만 실패
        res, _ = self.run_deliver([item(A, "N:soon"), item(B, "N:far")], db, lambda to, *a, **k: sent.append(to))
        self.assertEqual(len(sent), 2)
        self.assertEqual(res["write_failures"], 2)
        st = final_status(db)
        self.assertEqual(st[(A, "DEADLINE", "N:soon")][0], "SKIPPED")  # 보내기 전 쓴 행이 남는다
        deliveries = [{"user_id": u, "kind": k, "notice_id": n, "status": s, "sent_at": t} for (u, k, n), (s, t) in st.items()]
        nxt = S.plan(state(deliveries=deliveries, saved=[{"user_id": A, "notice_id": "N:soon"}]), NOTICES, RegionGraph(), NOW)
        self.assertFalse(any(x["DEADLINE"] for x in nxt))  # 다음 실행에서 같은 마감 알림을 또 보내지 않는다

    def test_lookup_failure_does_not_stop_others(self):
        def email_of(uid):
            if uid == A:
                raise RuntimeError("auth admin HTTP 503")
            return "b@example.test"

        sent, db = [], FakeDb({})
        with redirect_stdout(io.StringIO()):
            res = S.deliver([item(A, "N:soon"), item(B, "N:far")], db, email_of, lambda to, *a, **k: sent.append(to), NOW, None,
                            sleep=lambda s: None)
        self.assertEqual(sent, ["b@example.test"])
        self.assertEqual(res["DEADLINE:FAILED"], 1)
        self.assertEqual(final_status(db)[(A, "DEADLINE", "N:soon")][0], "FAILED")  # 다음 실행에서 다시

    def test_user_email_server_error_is_not_skipped(self):
        http = mock.Mock()
        http.get.return_value = mock.Mock(status_code=503)
        with self.assertRaises(RuntimeError):
            S.user_email(http, "https://x.supabase.co", "k", A)

    def main_send(self, send):
        db = FakeDb({"alert_settings": [{"user_id": A, "email_enabled": True, "consent_at": "x", "deadline_days": 3,
                                         "new_notices": False, "condition_id": None}],
                     "saved_notices": [{"user_id": A, "notice_id": "N:soon"}], "alert_deliveries": [], "ingest_runs": []})
        env = {"SUPABASE_URL": "https://x.supabase.test", "SUPABASE_SECRET_KEY": "k", "ALERT_EMAIL_FROM": "from@example.test",
               "ALERT_SITE_URL": ""}
        out = io.StringIO()
        with mock.patch.dict(S.os.environ, env), mock.patch.object(S.SupabaseRest, "from_env", return_value=db), \
                mock.patch.object(S, "load_notices", return_value=NOTICES), mock.patch.object(S, "datetime", wraps=datetime) as dt, \
                mock.patch.object(S, "ses_sender", return_value=send), mock.patch.object(S, "user_contact", return_value=("a@example.test", "홍길동")), \
                mock.patch.object(S.time, "sleep"), redirect_stdout(out):
            dt.now.return_value = NOW
            rc = S.main(["--send"])
        self.assertNotIn("example.test", out.getvalue())
        return rc, out.getvalue()

    @unittest.skipUnless(importlib.util.find_spec("httpx"), "httpx가 없다(--send 경로가 쓴다)")
    def test_main_exit_code_reflects_failures(self):
        def boom(*a, **k):
            raise SesError("Throttling", http=400)

        rc, out = self.main_send(boom)
        self.assertEqual(rc, 1)
        self.assertIn('"ok": false', out)  # 요약은 그래도 남긴다
        self.assertIn('"DEADLINE:FAILED": 1', out)
        rc, out = self.main_send(lambda *a, **k: None)
        self.assertEqual(rc, 0)
        self.assertIn('"ok": true', out)


class SummaryTest(unittest.TestCase):
    """메일 공고 요약(tools/notice_summary.py, 2026-12-03 사용자 결정·팀 검토 전)."""

    def test_amount_and_lines(self):
        from tools.notice_summary import first_line, max_amount, summary_lines

        self.assertEqual(max_amount("기업당 2억원 이내, 수수료 5,000원"), "2억원")
        self.assertEqual(max_amount("1억 5천만원 지원, 과제당 3천만 원"), "1억 5천만원")
        self.assertIsNone(max_amount("총 1조 2천억원 규모"))  # 총예산 오인 방지(1조 이상 버림)
        self.assertEqual(first_line("가. 방 법: 방문접수, 우편접수"), "방 법: 방문접수, 우편접수")
        n = {**notice("N:s", end="2026-12-04"), "support_text": "○ 기업당 최대 5천만원 지원", "eligibility_text": "1. 서울 소재 예비창업자",
             "apply_method_text": None}
        self.assertEqual(summary_lines(n), ["지원: 최대 5천만원(원문 확인)", "대상: 서울 소재 예비창업자"])

    def test_compose_includes_summary(self):
        n = {**notice("N:s", end="2026-12-04"), "support_text": "기업당 2억원 이내", "apply_method_text": "온라인 접수(K-Startup)"}
        _, body, _html = S.compose({"DEADLINE": [n], "NEW_NOTICE": []}, date(2026, 12, 2), "https://www.jiwongak.site")
        self.assertIn("  지원: 최대 2억원(원문 확인)\n  신청: 온라인 접수(K-Startup)\n  https://www.jiwongak.site/notices/N:s", body)
        plain = S.compose({"DEADLINE": [notice("N:p", end="2026-12-04")], "NEW_NOTICE": []}, date(2026, 12, 2), None)[1]
        self.assertNotIn("지원:", plain)  # 요약 글이 없으면 줄을 만들지 않는다


ULSAN = "REGION:3100000000"
MAYBE = {**notice("BIZINFO:PBLN_1", end="2026-12-31", title="2026년 울산 남구 청년창업점포 지원사업 참여자 모집 공고"),
         "source": "BIZINFO", "region_concept_ids": [ULSAN], "region_scope_hint": "ALL_SIDO_TAGGED",
         "region_tags_hint": ["서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"]}


class MailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rg = RegionGraph()

    def test_maybe_region_marked_and_last_not_dropped(self):
        ns = [MAYBE, NOTICES["N:old"]]
        out = S.mark_maybe_region(ns, {SEOUL}, self.rg)
        self.assertEqual([n["notice_id"] for n in out], ["N:old", "BIZINFO:PBLN_1"])
        self.assertEqual(out[1]["maybe_region"], "울산")
        self.assertNotIn("maybe_region", MAYBE)  # 원본은 그대로
        self.assertEqual(S.mark_maybe_region(ns, {ULSAN}, self.rg), ns)  # 같은 시도 사용자는 표시 없음
        self.assertEqual(S.mark_maybe_region(ns, set(), self.rg), ns)  # 지역을 모르면 그대로

    def test_text_and_html_show_maybe_region_and_escape(self):
        evil = {**notice("N:x", end="2026-12-04", title='<script>alert(1)</script> & "공고"'), "maybe_region": "울산",
                "support_text": "기업당 2억원 이내"}
        subj, text, html = S.compose({"DEADLINE": [], "NEW_NOTICE": [evil]}, date(2026, 12, 2), "https://www.jiwongak.site")
        self.assertEqual(subj, "[지원각] 새 공고 추천 1건")
        self.assertIn("※ 울산 지역 사업일 수 있음(원문 확인)", text)
        self.assertIn("울산 지역 사업일 수 있음", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("https://www.jiwongak.site/my", html)
        self.assertIn("D-2", html)
        _, _, nosite = S.compose({"DEADLINE": [evil], "NEW_NOTICE": []}, date(2026, 12, 2), None)
        self.assertNotIn("href=", nosite)  # 사이트 주소가 없으면 링크를 걸지 않는다

    def test_personal_header_category_agency_and_all_button(self):
        n = {**notice("N:c", end="2026-12-04"), "category_major": "창업", "org_raw": "중소벤처기업부"}
        subj, text, html = S.compose({"DEADLINE": [], "NEW_NOTICE": [n], "name": "홍길동"}, date(2026, 12, 2), "https://www.jiwongak.site")
        self.assertEqual(subj, "[지원각] 홍길동님, 새 공고 추천 1건")
        self.assertTrue(text.startswith("홍길동님, 오늘 확인할 공고 1건입니다."))
        self.assertIn("  [창업] · 중소벤처기업부", text)
        self.assertIn("전체 공고 보기: https://www.jiwongak.site/notices", text)
        self.assertIn("홍길동님, 오늘 확인할 공고 1건", html)
        self.assertIn(">창업</span>", html)
        self.assertIn("중소벤처기업부", html)
        self.assertIn('href="https://www.jiwongak.site/notices"', html)
        # 이름이 없으면 '회원님', 사이트가 없으면 전체 보기 버튼도 없다. 이름은 이스케이프한다
        subj2, text2, html2 = S.compose({"DEADLINE": [], "NEW_NOTICE": [notice("N:d", end="2026-12-04")]}, date(2026, 12, 2), None)
        self.assertEqual(subj2, "[지원각] 새 공고 추천 1건")
        self.assertTrue(text2.startswith("회원님,"))
        self.assertNotIn("전체 공고 보기", text2 + html2)
        html3 = S.compose({"DEADLINE": [], "NEW_NOTICE": [n], "name": "<b>x</b>"}, date(2026, 12, 2), None)[2]
        self.assertNotIn("<b>x</b>", html3)

    def test_user_contact_reads_name(self):
        http = mock.Mock()
        http.get.return_value = mock.Mock(status_code=200, json=lambda: {"email": "a@example.test",
                                                                          "user_metadata": {"full_name": " 홍길동 "}})
        self.assertEqual(S.user_contact(http, "https://x.supabase.co", "k", A), ("a@example.test", "홍길동"))
        http.get.return_value = mock.Mock(status_code=200, json=lambda: {"email": "a@example.test", "user_metadata": {}})
        self.assertEqual(S.user_contact(http, "https://x.supabase.co", "k", A), ("a@example.test", None))
        http.get.return_value = mock.Mock(status_code=404)
        self.assertEqual(S.user_contact(http, "https://x.supabase.co", "k", A), (None, None))

    def test_deliver_puts_name_in_mail(self):
        db = FakeDb({"alert_deliveries": []})
        sent = []
        S.deliver([{"user_id": A, "DEADLINE": [NOTICES["N:soon"]], "NEW_NOTICE": []}], db, lambda uid: ("a@example.test", "홍길동"),
                  lambda to, subj, *a, **k: sent.append(subj), NOW, None)
        self.assertEqual(sent, ["[지원각] 홍길동님, 관심 공고 마감 임박 1건"])

    def test_preview_item_uses_open_notices(self):
        item = S.preview_item({**NOTICES, MAYBE["notice_id"]: MAYBE}, "서울", NOW)
        self.assertEqual([n["notice_id"] for n in item["DEADLINE"]], ["N:soon"])
        self.assertNotIn("N:past", [n["notice_id"] for n in item["NEW_NOTICE"]])
        self.assertEqual(item["NEW_NOTICE"][-1].get("maybe_region"), "울산")
        self.assertNotIn("N:busan", [n["notice_id"] for n in item["NEW_NOTICE"]])  # 다른 시도 공고는 견본에도 없다


if __name__ == "__main__":
    unittest.main()
