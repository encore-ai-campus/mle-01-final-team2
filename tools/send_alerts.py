#!/usr/bin/env python3
"""관심 공고 마감 알림·새 공고 알림 메일을 보낸다. 사용자 결정(2026-12-02, 팀 검토 전).

표(supabase/migrations/20261202000000_alerts.sql)를 서비스 키(SUPABASE_URL·SUPABASE_SECRET_KEY)로 읽는다.
메일을 켠(email_enabled, 동의 시각 있음) 사용자만 본다.
- DEADLINE: 관심 공고 중 마감까지 남은 날이 0~deadline_days인 공고. 같은 공고는 한 번만 알린다.
  이미 낸 공고(신청 단계가 제출 완료·선정·미선정)는 알리지 않는다(2026-12-29 멘토링).
- NEW_NOTICE(new_notices를 켠 사용자): 마지막 새 공고 알림 뒤(없으면 최근 1일)에 올라온 모집 중 공고.
  고른 저장 조건(condition_id)의 지역이 있으면 다른 시도 공고는 뺀다(tools/graphrag/region_filter.py, 결정 C-6 ②).
  전 시도 태그지만 다른 시도 사업일 수 있는 공고는 빼지 않고 뒤로 보내며 '○○ 지역 사업일 수 있음'을 붙인다.
  그 조건 전체로 규칙 판정(tools/graphrag/evaluator.py, 규칙은 바꾸지 않는다)을 돌려 '신청 불가'(NOT_ELIGIBLE)인 공고도 뺀다.
  확인 필요·모르는 칸은 빼지 않는다(2026-12-03 사용자 결정, 팀 검토 전). 사용자당 10건까지.
  10건은 조건이 맞는 공고(신청 가능 → 기본 조건 충족 → 확인 필요)부터 고른다. 이미 관심 공고에 있거나, 다른 포털·다른 ID로
  이미 보낸 같은 공고는 뺀다(2026-12-29 멘토링, 팀 검토 전).
- DOC_RENEW(doc_reminder를 켠 사용자): 보관함 서류가 올린 지 반년이 지날 때마다 한 번(tools/doc_reminder.py).
- 공고 데이터는 정리층(data/cleaned/LATEST + 마감 보관)을 읽는다(tools/graphrag/cleaned.py).

사용:
  python tools/send_alerts.py            # 기본 --dry-run: 종류별 건수만 보여 준다(메일·기록 없음)
  python tools/send_alerts.py --send     # AWS SES로 보내고 alert_deliveries에 남긴다

--send 환경 변수: ALERT_EMAIL_FROM(SES에서 확인한 보내는 주소), AWS_REGION(기본 ap-northeast-2),
  ALERT_SITE_URL(메일의 공고 링크 앞부분, 없으면 링크 없이), AWS 자격 증명(boto3 기본 방식). boto3가 필요하다.
메일마다 수신 거부 링크(본문)와 List-Unsubscribe·List-Unsubscribe-Post 헤더(RFC 8058 한 번에 끄기)를 넣는다.
  토큰은 api/core/unsubscribe.py(ALERT_UNSUBSCRIBE_SECRET, 없으면 SUPABASE_SECRET_KEY에서 파생). ALERT_SITE_URL이 없으면 넣지 않는다.
받는 주소는 표에 두지 않고 보낼 때 Supabase Auth 관리자 API(GET /auth/v1/admin/users/{id})에서 읽는다.
화면에는 건수만 찍는다. 사용자 ID·이메일 주소·키 값은 찍지 않는다.

발송 신뢰성(2026-12-04 사용자 결정, 팀 검토 전). 표는 바꾸지 않는다(alert_deliveries의 status·sent_at만 쓴다):
- SES 일시 오류(속도 제한·5xx·연결 오류)는 한 실행 안에서 2·4초 간격으로 다시 보낸다(모두 3번). 그 밖의 오류는 다시 보내지 않는다
- 영구 오류(주소 형식 오류·MessageRejected·수신 거부 목록)는 SKIPPED로 끝낸다(다시 보내지 않음). 단 이번 실행에서
  한 통이라도 보냈을 때만 끝낸다. 한 통도 못 보냈으면 보내는 쪽 설정 문제일 수 있어 FAILED로 두고 다음 날 다시 본다
- FAILED 행의 sent_at은 첫 실패 시각으로 둔다(다시 실패해도 덮지 않는다). 첫 실패 날(KST)부터 MAX_FAIL_DAYS일이
  지나면 다시 보내지 않는다(하루 1번 실행이면 최대 3번). 행은 FAILED로 남아 실패 사실이 보인다
- 보내기 전에 행을 SKIPPED로 먼저 써 둔다(이 쓰기가 실패하면 그 사용자는 보내지 않고 다음 실행으로 미룬다).
  보낸 뒤 SENT·FAILED 쓰기는 몇 번 다시 시도하고, 끝내 실패해도 SKIPPED가 남아 다음 날 같은 메일을 또 보내지 않는다
- 그날 실행이 실패하면 서버가 같은 날 네 번까지 다시 부른다(deploy/aws/send_alerts.sh --retry, 2026-12-28). 이때는 --resend로 돌아
  오늘 이미 받은(또는 SKIPPED로 끝난) 사용자를 뺀다. 위의 '3일'은 날수로 세므로 같은 날 여러 번 실패해도 줄지 않는다
- 발송·기록 실패가 하나라도 있으면 요약을 남긴 뒤 종료 코드 1을 돌려준다
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Iterable
from datetime import date, datetime, timedelta, timezone
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.repositories.supabase_rest import SupabaseError, SupabaseRest, base_url  # noqa: E402
from tools.graphrag.clock import past_year_plan  # noqa: E402

KST = timezone(timedelta(hours=9))
NEW_CAP = 10
NEW_LOOKBACK = timedelta(days=1)
WEEK = timedelta(days=7)
WEEKLY_DAY = 0  # 주 1회 새 공고 알림을 보내는 요일(KST 월요일)
DONE = {"SENT", "SKIPPED"}  # FAILED는 다음 실행에서 다시 보낸다(첫 실패부터 MAX_FAIL_DAYS일까지)
KINDS = ("DEADLINE", "NEW_NOTICE", "DOC_RENEW")
FILED = {"submitted", "selected", "rejected"}  # 이미 낸 공고의 신청 단계: 마감을 알리지 않는다
MAX_FAIL_DAYS = 3  # 첫 실패 날(KST)부터 이 날수가 지나면 FAILED를 다시 보내지 않는다(하루 1번 → 최대 3번)
SEND_ATTEMPTS = 3  # 한 실행 안에서 일시 오류일 때 보내기 시도 횟수(처음 포함)
WRITE_ATTEMPTS = 3  # 발송 기록 쓰기 시도 횟수(처음 포함)
BACKOFF_BASE = 2.0  # 다시 시도 전 기다림: 2초, 4초, …


# ---------- 읽기 ----------
def _in(ids) -> str:
    return "in.(" + ",".join(sorted(ids)) + ")"


def fetch_state(db) -> dict:
    """메일을 켠 사용자의 설정·관심 공고·발송 기록·고른 조건. 다른 사용자 것은 읽지 않는다."""
    cols, on = "user_id,deadline_days,new_notices,condition_id,consent_at", {"email_enabled": "eq.true"}
    for extra in (",new_notice_frequency,doc_reminder", ",new_notice_frequency", ""):  # 나중에 더한 칸이 아직 없는 DB: 없는 칸은 빼고 읽는다
        try:
            rows = db.select("alert_settings", cols + extra, on)
            break
        except SupabaseError as e:
            if e.code != "42703" or not extra:
                raise
    settings = [s for s in rows if s.get("consent_at")]
    uids = {s["user_id"] for s in settings}
    if not uids:
        return {"settings": [], "saved": [], "deliveries": [], "conditions": {}}
    deadline_stage_available = True
    try:
        saved = db.select("saved_notices", "user_id,notice_id,stage", {"user_id": _in(uids)})
    except SupabaseError as e:
        if e.code != "42703":
            raise
        # Keep IDs to suppress duplicate NEW_NOTICE alerts, but fail closed for deadline reminders.
        print("경고: saved_notices.stage를 읽을 수 없어 마감 알림을 생략합니다. 기존 관심 공고는 새 공고 알림에서도 제외합니다.")
        saved = db.select("saved_notices", "user_id,notice_id", {"user_id": _in(uids)})
        deadline_stage_available = False
    deliveries = db.select("alert_deliveries", "user_id,kind,notice_id,sent_at,status", {"user_id": _in(uids)})
    cids = {s["condition_id"] for s in settings if s.get("condition_id")}
    conds = db.select("user_conditions", "id,user_id,conditions", {"id": _in(cids)}) if cids else []
    return {"settings": settings, "saved": saved, "deadline_stage_available": deadline_stage_available,
            "deliveries": deliveries, "conditions": {c["id"]: c for c in conds}}


def load_notices() -> dict[str, dict]:
    from tools.graphrag import cleaned

    if not cleaned.available():
        raise SystemExit("정리층 공고(data/cleaned/LATEST)가 없다")
    return {r["notice_id"]: r for r in cleaned.raw_rows()}


# ---------- 계산 ----------
def _published(n: dict) -> str:
    return (n.get("published_at") or n.get("application_start") or n.get("fetched_at") or "")[:10]


def _days_left(n: dict, today: date) -> int | None:
    try:
        return (date.fromisoformat(n["application_end"][:10]) - today).days if n.get("application_end") else None
    except ValueError:
        return None


def _is_open(n: dict, today: date) -> bool:
    d = _days_left(n, today)
    if past_year_plan(n.get("title"), n.get("apply_status_kind"), n.get("application_end"), today):
        return False  # 목록(Engine.is_open)과 같은 기준
    return bool(n.get("is_open", True)) and (d is None or d >= 0)


_FORM_NUM = {"business_age_years": float, "founder_age": int, "employees": int}
_NONE = "해당 없음"


def profile_from_form(form: dict | None) -> dict | None:
    """저장 조건(웹 ProfileForm, web/lib/profile.ts toApiProfile과 같은 규칙) → 판정 프로필 dict. 비었거나 못 읽으면 None."""
    if not isinstance(form, dict):
        return None
    out: dict = {}
    for k in ("region", "business_start_date", "birth_date", "sme_status"):
        v = form.get(k)
        out[k] = v.strip() if isinstance(v, str) and v.strip() else None
    for k, typ in _FORM_NUM.items():
        v = form.get(k)
        try:
            out[k] = typ(float(v)) if isinstance(v, (int, float, str)) and str(v).strip() != "" else None
        except (ValueError, OverflowError):
            out[k] = None
    pf = form.get("pre_founder")
    out["pre_founder"] = None if pf in (None, "") else (pf is True or pf == "yes")
    vu = form.get("sme_cert_valid_until")
    out["sme_cert_valid_until"] = vu if out["sme_status"] == "certified" and isinstance(vu, str) and vu else None
    for k in ("applicant_type", "industry_sectors"):
        at = form.get(k)
        out[k] = list(at) if isinstance(at, list) and at else None
    for k in ("business_types", "certifications"):
        xs = form.get(k)
        out[k] = [x for x in xs if x != _NONE] if isinstance(xs, list) and xs else None
    rm = form.get("revenue_million")
    try:
        out["revenue_krw"] = float(rm) * 1_000_000 if isinstance(rm, (int, float, str)) and str(rm).strip() != "" else None
    except ValueError:
        out["revenue_krw"] = None
    return out if any(v is not None for v in out.values()) else None


def engine_judge(engine, today: date) -> Callable[[dict, dict], str | None]:
    """(공고, 판정 프로필 dict) → ELIGIBLE·BASIC_MET(확인 필요 중 기본 조건 충족)·NEEDS_CHECK·NOT_ELIGIBLE. 화면과 같은 나눔이다.
    엔진에 없는 공고·못 읽는 조건은 None(빼지 않는다)."""
    from api.schemas.eligibility import ApplicantProfile
    from tools.graphrag.evaluator import Profile, basic_conditions_met, evaluate_notice

    cache: dict[str, Profile | None] = {}

    def judge(n: dict, prof: dict) -> str | None:
        key = json.dumps(prof, sort_keys=True, ensure_ascii=False)
        if key not in cache:
            try:
                cache[key] = Profile(**ApplicantProfile(**prof).model_dump(exclude={"fact_contract"}))
            except Exception:  # 형식이 틀린 저장 조건은 판정하지 않는다
                cache[key] = None
        en = engine.by_id.get(n["notice_id"])
        if cache[key] is None or en is None:
            return None
        r = evaluate_notice(en, cache[key], engine.rg, today=today)
        return "BASIC_MET" if r["verdict"] == "NEEDS_CHECK" and basic_conditions_met(r) else r["verdict"]

    return judge


def _user_sidos(cond_row: dict | None, rg) -> set[str]:
    """저장 조건의 지역(개념 ID 또는 시도 약칭) → 시도 집합. 모르면 빈 집합(지역을 거르지 않는다)."""
    if not cond_row or rg is None:
        return set()
    from tools.graphrag.region_filter import sido_of

    region = ((cond_row.get("conditions") or {}).get("region") or "").strip()
    rid = region if region in rg.nodes else rg.resolve_abbr(region)
    return sido_of(rid, rg) if rid else set()


def mark_maybe_region(ns: list[dict], sidos: set[str], rg) -> list[dict]:
    """전 시도 태그지만 다른 시도 사업일 수 있는 공고에 maybe_region(시도 약칭)을 붙이고 뒤로 보낸다(빼지 않는다).
    공고 찾기 화면과 같은 규칙(region_filter.is_maybe_other_region, 2026-12-02 사용자 결정). 원본 dict는 바꾸지 않는다."""
    if not sidos or rg is None:
        return ns
    from tools.graphrag.region_filter import is_maybe_other_region, maybe_regional_sidos, short_name

    out = [{**n, "maybe_region": "·".join(short_name(x, rg) for x in sorted(maybe_regional_sidos(n, rg)))}
           if is_maybe_other_region(n, sidos, rg) else n for n in ns]
    return sorted(out, key=lambda n: bool(n.get("maybe_region")))  # 안정 정렬: 같은 무리 안의 순서는 그대로


def _amount(n: dict) -> float:
    if n.get("support_amount_max") is not None:
        return float(n["support_amount_max"] or 0)
    from tools.graphrag.amount import support_amount

    return float(support_amount(n.get("support_text"), n.get("body_text")) or 0)


def order_new(cand: list[dict], pref: str | None) -> list[dict]:
    """새 공고 알림 순서 = 저장 조건의 '보는 순서'(2026-12-16 멘토링, 사용자 결정·팀 검토 전). 몇 건을 보낼지(NEW_CAP)도 이 순서로 고른다.
    deadline: 마감 가까운 순(마감일 없으면 뒤) · amount: 지원 금액 큰 순(못 읽으면 뒤) · relevance_amount: 최신순에 금액 가중치(0.3) ·
    그 밖(기본·latest·relevance): 최신 등록순(알림에는 검색어가 없어 관련도가 없다)."""
    latest = sorted(cand, key=lambda n: (_published(n), n["notice_id"]), reverse=True)
    if pref == "deadline":
        return sorted(latest, key=lambda n: (not n.get("application_end"), n.get("application_end") or ""))
    if pref == "amount":
        return sorted(latest, key=lambda n: -_amount(n))
    if pref == "relevance_amount" and len(latest) > 1:
        import math

        logs = [math.log10(a) if (a := _amount(n)) > 0 else None for n in latest]
        known = [x for x in logs if x is not None]
        lo, hi = (min(known), max(known)) if known else (0.0, 0.0)
        k = len(latest) - 1

        def score(i: int) -> float:
            amt = 0.0 if logs[i] is None else ((logs[i] - lo) / (hi - lo) if hi > lo else 1.0)
            return 0.7 * (1 - i / k) + 0.3 * amt

        return [latest[i] for i in sorted(range(len(latest)), key=lambda i: (-score(i), i))]
    return latest


FIT = {"ELIGIBLE": 0, "BASIC_MET": 1, "NOT_ELIGIBLE": 2}  # 그 밖(확인 필요·모름)은 3
OWN_ORDER = {"deadline", "amount", "latest", "relevance_amount"}  # 사용자가 고른 순서가 뚜렷한 값. 그 밖은 조건이 맞는 순서로 보인다


def pick_new(cand: list[dict], pref: str | None, cap: int = NEW_CAP) -> list[dict]:
    """보낼 새 공고. 자리(cap)는 조건이 맞는 공고부터 채운다: 최신순으로만 자르면 신청할 수 있는 공고가 확인 필요 공고에 밀려 빠진다.
    고른 뒤에는 사용자가 정한 '보는 순서'로 보인다(정하지 않았으면 조건이 맞는 순서, 같으면 최신순)."""
    ranked = order_new(cand, pref)
    best = sorted(ranked, key=lambda n: (bool(n.get("maybe_region")), FIT.get(n.get("fit"), 3)))[:cap]
    if pref not in OWN_ORDER:
        return best
    ids = {n["notice_id"] for n in best}
    return sorted((n for n in ranked if n["notice_id"] in ids), key=lambda n: bool(n.get("maybe_region")))


MIN_TITLE = 12  # 기관이 다르면 이보다 짧은 제목('입주기업 모집 공고')은 같은 공고로 보지 않는다


def _same(a: dict, b: dict) -> bool:
    """제목(띄어쓰기·기호 무시)이 같은 두 공고가 같은 공고인지. 마감일이 같아야 하고, 제목이 짧으면 기관도 같아야 한다.
    기업마당과 K-Startup은 기관 이름을 다르게 적거나 한쪽에 마감일을 비워 두는 일이 많아, 출처가 다르고 제목이 길면 한쪽 마감일이 없어도 같다고 본다."""
    ends = [(n.get("application_end") or "")[:10] for n in (a, b)]
    orgs = ["".join((n.get("org_raw") or "").split()) for n in (a, b)]
    long_title = len(a["_title"]) >= MIN_TITLE
    other_source = a["notice_id"].split(":")[0] != b["notice_id"].split(":")[0]
    return (ends[0] == ends[1] or (long_title and other_source and not all(ends))) and (long_title or (orgs[0] == orgs[1] != ""))


def drop_same(cand: list[dict], seen: Iterable[dict]) -> list[dict]:
    """앞에 나왔거나 이미 아는(seen: 보낸 공고·관심 공고) 공고와 같은 공고를 뺀다."""
    from tools.graphrag.duplicates import title_key

    by: dict[str, list[dict]] = defaultdict(list)
    for n in seen:
        t = title_key(n.get("title"))
        by[t].append({**n, "_title": t})
    out = []
    for n in cand:
        x = {**n, "_title": title_key(n.get("title"))}
        if x["_title"] and any(_same(x, y) for y in by[x["_title"]]):
            continue
        by[x["_title"]].append(x)
        out.append(n)
    return out


def weekly_due(today: date, last: datetime | None, retry: bool) -> bool:
    """주 1회로 고른 사용자에게 오늘 새 공고를 보낼지: 월요일, 못 보낸 것을 다시 보낼 때, 월요일 실행이 빠져 마지막 발송 뒤 7일이 넘었을 때."""
    return today.weekday() == WEEKLY_DAY or retry or (last is not None and today - last.astimezone(KST).date() > WEEK)


def plan(state: dict, notices: Mapping[str, dict], rg, now: datetime,
         judge: Callable[[dict, dict], str | None] | None = None, resend: bool = False, broken: list[str] | None = None) -> list[dict]:
    """사용자별 보낼 알림: [{user_id, DEADLINE: [공고 dict], NEW_NOTICE: [공고 dict]}]. 보낼 것이 없는 사용자는 뺀다.
    갱신할 서류가 있으면 DOC_RENEW, 새 공고가 있으면 그 기준(new_info)도 넣는다.
    judge가 있으면 새 공고 중 고른 저장 조건으로 '신청 불가'인 것을 뺀다(관심 공고 마감 알림은 거르지 않는다).
    resend(같은 날 다시 보내기)면 오늘 이미 끝난 사용자를 뺀다: 한 통에 못 담은 새 공고나 그 뒤 들어온 공고로 하루 두 통이 가지 않게.
    한 사용자의 저장 값 때문에 계산이 실패하면 그 사람만 건너뛰고 broken에 오류 이름을 넣는다(다른 사람 메일은 그대로 나간다)."""
    from tools import doc_reminder
    from tools.graphrag.region_filter import is_other_region

    today = now.astimezone(KST).date()
    done: set[tuple[str, str, str]] = set()
    first_failed: dict[tuple[str, str, str], str] = {}  # 아직 다시 보낼 FAILED → 첫 실패 시각(deliver가 그대로 둔다)
    last_new: dict[str, datetime] = {}
    today_done: set[str] = set()
    for d in state["deliveries"]:
        key = (d["user_id"], d["kind"], d["notice_id"])
        if d.get("status") in DONE:
            done.add(key)
            if d.get("sent_at") and _ts(d["sent_at"]).astimezone(KST).date() == today:
                today_done.add(d["user_id"])
        elif d.get("status") == "FAILED" and d.get("sent_at"):
            if (today - _ts(d["sent_at"]).astimezone(KST).date()).days >= MAX_FAIL_DAYS:
                done.add(key)  # 여러 날 실패한 것은 그만 보낸다(행은 FAILED로 남긴다)
            else:
                first_failed[key] = d["sent_at"]
        if d["kind"] == "NEW_NOTICE" and d.get("status") == "SENT" and d.get("sent_at"):
            t = _ts(d["sent_at"])
            last_new[d["user_id"]] = max(t, last_new.get(d["user_id"], t))
    saved: dict[str, dict[str, str]] = defaultdict(dict)
    for s in state["saved"]:
        # Missing/NULL is the pre-stage schema and means the saved stage.
        saved[s["user_id"]][s["notice_id"]] = s.get("stage") or "saved"
    known: dict[str, set[str]] = defaultdict(set)  # 새 공고로 다시 알리지 않을 것: 이미 보낸 새 공고와 관심 공고
    for uid, kind, nid in done:
        if kind == "NEW_NOTICE":
            known[uid].add(nid)
    open_notices = [n for n in notices.values() if _is_open(n, today)]

    def one(st: dict) -> dict | None:
        uid = st["user_id"]
        if resend and uid in today_done:
            return None
        deadline = []
        if state.get("deadline_stage_available", True):
            for nid, stage in saved.get(uid, {}).items():
                if stage not in {"saved", "preparing"} or stage in FILED:
                    continue
                n = notices.get(nid)
                d = _days_left(n, today) if n else None
                if d is not None and 0 <= d <= int(st.get("deadline_days") or 3) and (uid, "DEADLINE", nid) not in done:
                    deadline.append(n)
        deadline.sort(key=lambda n: (n.get("application_end") or "", n["notice_id"]))
        new, info = [], None
        weekly = st.get("new_notice_frequency") == "weekly"
        retry = any(u == uid and k == "NEW_NOTICE" for u, k, _ in first_failed)
        if st.get("new_notices") and (not weekly or weekly_due(today, last_new.get(uid), retry)):
            since = (last_new.get(uid) or (now - (WEEK if weekly else NEW_LOOKBACK))).astimezone(KST).date().isoformat()
            cond = state["conditions"].get(st.get("condition_id"))
            sidos = _user_sidos(cond, rg)
            prof = profile_from_form((cond or {}).get("conditions")) if judge is not None else None
            skip = known[uid] | set(saved.get(uid, {}))
            cand = [n for n in open_notices if _published(n) >= since and n["notice_id"] not in skip
                    and not (rg is not None and is_other_region(n, sidos, rg))]
            if prof is not None:
                cand = [{**n, "fit": judge(n, prof)} for n in cand]
            form = (cond or {}).get("conditions")
            pref = form.get("sort_pref") if isinstance(form, dict) else None
            pref = pref if isinstance(pref, str) else None
            # 같은 공고가 두 포털에 있으면 판정이 더 뚜렷한 쪽(충족 → 신청 불가 → 확인 필요)을 남기고, 그다음에 신청 불가를 뺀다
            cand = sorted(order_new(mark_maybe_region(cand, sidos, rg), pref), key=lambda n: FIT.get(n.get("fit"), 3))
            cand = [n for n in drop_same(cand, [notices[x] for x in skip if x in notices]) if n.get("fit") != "NOT_ELIGIBLE"]
            new = pick_new(cand, pref)
            info = {"total": len(cand), "filtered": prof is not None or bool(sidos), "judged": prof is not None, "pref": pref if pref in OWN_ORDER else None}
        docs = [d for d in doc_reminder.due((state.get("documents") or {}).get(uid, []), today) if (uid, doc_reminder.KIND, d["notice_id"]) not in done]
        if deadline or new or docs:
            item = {"user_id": uid, "DEADLINE": deadline, "NEW_NOTICE": new, **({"new_info": info} if new else {}), **({doc_reminder.KIND: docs} if docs else {})}
            ff = {f"{k}:{n['notice_id']}": first_failed[(uid, k, n["notice_id"])] for k in KINDS
                  for n in item.get(k, []) if (uid, k, n["notice_id"]) in first_failed}
            return {**item, **({"first_failed": ff} if ff else {})}
        return None

    out = []
    for st in state["settings"]:
        try:
            item = one(st)
        except Exception as e:  # noqa: BLE001
            if broken is None:
                raise
            broken.append(type(e).__name__)
            continue
        if item:
            out.append(item)
    return out


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def counts(p: list[dict]) -> dict:
    docs = sum(len(x.get("DOC_RENEW", [])) for x in p)
    return {"users": len(p), "DEADLINE": sum(len(x["DEADLINE"]) for x in p), "NEW_NOTICE": sum(len(x["NEW_NOTICE"]) for x in p),
            **({"DOC_RENEW": docs} if docs else {})}


# ---------- 메일 ----------
def compose(item: dict, today: date, site: str | None, unsub: str | None = None) -> tuple[str, str, str]:
    """(제목, 글자 본문, HTML 본문). 모양은 tools/alert_mail.py."""
    from tools.alert_mail import compose as _compose

    return _compose(item, today, site, unsub)


def unsub_links(site: str | None, secret: str | None) -> Callable[[str], tuple[str, list[dict]] | None]:
    """사용자 ID → (수신 거부 화면 주소, 메일 헤더). 사이트 주소·서명 키가 없거나 ID가 uuid가 아니면 None."""
    from urllib.parse import quote

    from api.core.unsubscribe import make_token

    def links(uid: str) -> tuple[str, list[dict]] | None:
        if not (site and secret):
            return None
        try:
            t = quote(make_token(uid, secret), safe="")
        except ValueError:
            return None
        return f"{site}/unsubscribe?t={t}", unsub_headers(f"{site}/api/alerts/unsubscribe?t={t}")

    return links


def unsub_headers(one_click_url: str) -> list[dict]:
    return [{"Name": "List-Unsubscribe", "Value": f"<{one_click_url}>"},
            {"Name": "List-Unsubscribe-Post", "Value": "List-Unsubscribe=One-Click"}]


NAME_MAX = 20


def user_contact(http, url: str, key: str, uid: str) -> tuple[str | None, str | None]:
    """Supabase Auth 관리자 API로 (받는 주소, 표시 이름)을 읽는다. 사용자·주소가 없으면 주소 None(SKIPPED).
    이름은 Google 로그인 등이 채운 user_metadata의 full_name·name(없으면 None, 메일에는 '회원님'으로 나간다).
    그 밖의 응답(5xx·429 등)은 예외로 올려 FAILED(다음 실행에서 다시)로 남긴다. 주소·이름·응답 본문은 찍지 않는다."""
    r = http.get(f"{base_url(url)}/auth/v1/admin/users/{uid}", headers={"apikey": key, "Authorization": f"Bearer {key}"})
    if r.status_code == 404:
        return None, None
    if r.status_code != 200:
        raise RuntimeError(f"auth admin HTTP {r.status_code}")
    body = r.json() or {}
    meta = body.get("user_metadata") or {}
    name = next((v.strip() for v in (meta.get("full_name"), meta.get("name")) if isinstance(v, str) and v.strip()), None)
    return body.get("email") or None, (name[:NAME_MAX] if name else None)


def user_email(http, url: str, key: str, uid: str) -> str | None:
    """받는 주소만(user_contact의 앞쪽)."""
    return user_contact(http, url, key, uid)[0]


def ses_sender(region: str, sender: str) -> Callable[..., None]:
    import boto3

    ses = boto3.client("sesv2", region_name=region)

    def send(to: str, subject: str, text: str, html: str | None = None, headers: list[dict] | None = None) -> None:
        body = {"Text": {"Data": text, "Charset": "UTF-8"}}
        if html:  # HTML을 못 보는 메일 프로그램은 글자 본문을 보인다
            body["Html"] = {"Data": html, "Charset": "UTF-8"}
        simple = {"Subject": {"Data": subject, "Charset": "UTF-8"}, "Body": body}
        if headers:  # SESv2 Simple 메시지의 사용자 헤더(List-Unsubscribe 등)
            simple["Headers"] = headers
        ses.send_email(FromEmailAddress=sender, Destination={"ToAddresses": [to]}, Content={"Simple": simple})

    return send


# ---------- 발송 오류 나누기·다시 시도 ----------
# 일시 오류: 잠시 뒤 다시 보내면 될 수 있는 것(SES 속도 제한·서버 오류·연결 오류)
TRANSIENT_CODES = {"Throttling", "ThrottlingException", "TooManyRequestsException", "ServiceUnavailable",
                   "ServiceUnavailableException", "InternalFailure", "InternalServerError", "InternalServiceError",
                   "RequestTimeout", "RequestTimeoutException"}
# 영구 오류: 같은 주소로 다시 보내도 안 되는 것(수신 거부·반송 계열만. SNS 주제 등 AWS 자원은 만들지 않는다)
PERMANENT_CODES = {"MessageRejected"}
PERMANENT_WORDS = ("suppression list", "suppressed", "illegal address", "invalid address", "missing final '@domain'",
                   "domain contains illegal", "local address contains")
CONN_ERRORS = {"EndpointConnectionError", "ConnectionClosedError", "ReadTimeoutError", "ConnectTimeoutError",
               "HTTPClientError", "ConnectionError"}  # botocore 연결 오류(이름으로 본다. botocore를 들이지 않으려고)


def _err(e: BaseException) -> tuple[str, str, int | None]:
    resp = getattr(e, "response", None) or {}
    err, meta = resp.get("Error") or {}, resp.get("ResponseMetadata") or {}
    return str(err.get("Code") or ""), str(err.get("Message") or "").lower(), meta.get("HTTPStatusCode")


def classify_send_error(e: BaseException) -> str:
    """SES 발송 예외 → 'permanent'(다시 보내지 않음)·'transient'(이번 실행에서 다시)·'other'(다음 실행에서 다시)."""
    code, msg, http = _err(e)
    if code in PERMANENT_CODES or any(w in msg for w in PERMANENT_WORDS):
        return "permanent"
    if code in TRANSIENT_CODES or (isinstance(http, int) and (http == 429 or http >= 500)):
        return "transient"
    if isinstance(e, (ConnectionError, TimeoutError)) or {c.__name__ for c in type(e).__mro__} & CONN_ERRORS:
        return "transient"
    return "other"


def send_with_retry(fn: Callable[[], None], sleep: Callable[[float], None] = time.sleep,
                    attempts: int = SEND_ATTEMPTS) -> tuple[str, int]:
    """fn()으로 한 통 보낸다. 일시 오류면 2·4초… 기다려 다시. (SENT·FAILED·PERMANENT, 다시 시도한 횟수).
    오류는 종류와 코드만 찍는다(메시지에 주소가 들어 있을 수 있다)."""
    for i in range(attempts):
        try:
            fn()
            return "SENT", i
        except Exception as e:  # noqa: BLE001
            kind = classify_send_error(e)
            code = _err(e)[0]
            label = f"{type(e).__name__}{f' ({code})' if code else ''}"
            if kind == "transient" and i + 1 < attempts:
                delay = BACKOFF_BASE * 2 ** i
                print(f"발송 일시 오류: {label}. {delay:g}초 뒤 다시({i + 2}/{attempts})")
                sleep(delay)
                continue
            print(f"발송 실패 1건: {label}{' — 영구 오류(다시 보내지 않음)' if kind == 'permanent' else ''}")
            return ("PERMANENT" if kind == "permanent" else "FAILED"), i
    return "FAILED", attempts - 1  # 닿지 않는다(attempts < 1일 때만)


def write_rows(db, rows: list[dict], sleep: Callable[[float], None] = time.sleep, attempts: int = WRITE_ATTEMPTS) -> bool:
    """발송 기록을 쓴다. 실패하면 2·4초… 기다려 다시. 끝내 실패하면 False(예외 종류만 찍는다)."""
    for i in range(attempts):
        try:
            db.upsert("alert_deliveries", rows, on_conflict="user_id,kind,notice_id")
            return True
        except Exception as e:  # noqa: BLE001
            if i + 1 < attempts:
                sleep(BACKOFF_BASE * 2 ** i)
            else:
                print(f"발송 기록 쓰기 실패 1명({len(rows)}행): {type(e).__name__}")
    return False


def delivery_rows(item: dict, status: str, now: datetime) -> list[dict]:
    """한 사용자 알림의 발송 기록 행. FAILED는 첫 실패 시각(item['first_failed'])을 그대로 둔다(며칠째 실패인지 셀 수 있게)."""
    first = item.get("first_failed") or {}
    return [{"user_id": item["user_id"], "kind": kind, "notice_id": n["notice_id"], "status": status,
             "sent_at": (first.get(f"{kind}:{n['notice_id']}") if status == "FAILED" else None) or now.isoformat()}
            for kind in KINDS for n in item.get(kind, [])]


def deliver(p: list[dict], db, email_of: Callable[[str], str | None | tuple[str | None, str | None]], send: Callable[..., None],
            now: datetime, site: str | None,
            links: Callable[[str], tuple[str, list[dict]] | None] | None = None,
            sleep: Callable[[float], None] = time.sleep) -> Counter:
    """보내고 발송 기록을 남긴다. 결과는 종류·상태별 건수와 실패 건수만. links: 사용자별 수신 거부 링크·헤더(unsub_links).
    email_of는 주소 또는 (주소, 이름)을 돌려준다. 이름이 있으면 메일 머리·제목에 '○○님'으로 넣는다.
    한 사용자의 주소 조회·발송·기록 실패로 나머지 사용자를 멈추지 않는다.
    - 보내기 전 SKIPPED를 먼저 쓴다: 보낸 뒤 기록이 실패해도 다음 날 같은 메일을 또 보내지 않는다
    - 영구 오류는 일단 FAILED로 쓰고, 이번 실행에서 한 통이라도 보냈으면 끝에 SKIPPED로 바꾼다(설정 문제일 때 모두 끊기지 않게)
    결과 키: '종류:상태'(행 수), send_retries(다시 보낸 횟수), permanent_failures·write_failures(사용자 수)"""
    today = now.astimezone(KST).date()
    result: Counter = Counter()
    permanent: list[list[dict]] = []
    for item in p:
        uid = item["user_id"]
        msg = None
        try:
            got = email_of(uid)
            to, name = got if isinstance(got, tuple) else (got, None)
            status = "SKIPPED" if not to else None
            if to:
                unsub = links(uid) if links else None
                subject, text, html = compose({**item, "name": name} if name else item, today, site, unsub[0] if unsub else None)
                msg = (to, subject, text, html, unsub)
        except Exception as e:  # noqa: BLE001 - 한 사람의 주소 조회·본문 만들기 실패로 전체를 멈추지 않는다
            print(f"주소 조회·본문 실패 1명: {type(e).__name__}")
            status = "FAILED"
        if msg is not None:
            if not write_rows(db, delivery_rows(item, "SKIPPED", now), sleep):  # 먼저 '보냄 처리'를 잡는다. 못 잡으면 보내지 않는다
                result["write_failures"] += 1
                print("발송 기록을 못 남겨 이 사용자는 보내지 않았다(다음 실행에서 다시)")
                continue
            to, subject, text, html, unsub = msg
            kw = {"headers": unsub[1]} if unsub else {}
            status, retried = send_with_retry(partial(send, to, subject, text, html, **kw), sleep)
            if retried:
                result["send_retries"] += retried
            if status == "PERMANENT":
                result["permanent_failures"] += 1
                permanent.append(delivery_rows(item, "SKIPPED", now))
                status = "FAILED"
        rows = delivery_rows(item, status, now)
        if not write_rows(db, rows, sleep):
            result["write_failures"] += 1  # 보낸 메일은 앞서 쓴 SKIPPED가 있어 다시 보내지 않는다
        for r in rows:
            result[f"{r['kind']}:{status}"] += 1
    if permanent and any(k.endswith(":SENT") for k in result):
        for rows in permanent:
            if not write_rows(db, rows, sleep):
                result["write_failures"] += 1
    return result


def run_failed(res: Mapping[str, int]) -> bool:
    """발송·주소 조회·기록 실패가 하나라도 있으면 True(종료 코드 1)."""
    return any(v and (k.endswith(":FAILED") or k in ("write_failures", "permanent_failures")) for k, v in res.items())


def preview_item(notices: Mapping[str, dict], region: str, now: datetime, n_new: int = 6, n_deadline: int = 2) -> dict:
    """견본 메일 내용: 마감 임박 공고 n_deadline건 + 최근 공고 n_new건(다른 지역일 수 있는 공고가 있으면 하나 넣는다)."""
    from tools.graphrag.region_filter import is_maybe_other_region, is_other_region
    from tools.graphrag.regions import RegionGraph

    rg = RegionGraph()
    rid = region if region in rg.nodes else rg.resolve_abbr(region)
    from tools.graphrag.region_filter import sido_of

    sidos = sido_of(rid, rg) if rid else set()
    today = now.astimezone(KST).date()
    open_ = [n for n in notices.values() if _is_open(n, today) and not is_other_region(n, sidos, rg)]  # 실제 알림처럼 다른 시도는 뺀다
    soon = sorted((n for n in open_ if (_days_left(n, today) or 99) <= 3), key=lambda n: (n.get("application_end") or "", n["notice_id"]))
    recent = sorted(open_, key=lambda n: (_published(n), n["notice_id"]), reverse=True)
    maybe = [n for n in recent if is_maybe_other_region(n, sidos, rg)][:1]
    new = [n for n in recent if n not in maybe][: n_new - len(maybe)] + maybe
    return {"user_id": "preview", "DEADLINE": soon[:n_deadline], "NEW_NOTICE": mark_maybe_region(new, sidos, rg)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="건수만 보여 준다(기본)")
    g.add_argument("--send", action="store_true", help="SES로 보내고 발송 기록을 남긴다")
    g.add_argument("--preview-to", metavar="ADDR", help="최근 모집 중 공고로 만든 견본 메일 1통만 ADDR로 보낸다(발송 기록 없음)")
    ap.add_argument("--resend", action="store_true", help="같은 날 다시 보내기: 오늘 이미 받은 사용자는 뺀다(--send와 함께)")
    ap.add_argument("--preview-region", default="서울", help="견본의 사용자 시도(다른 지역 표시 확인용, 기본 서울)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from dotenv import dotenv_values

    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    db = SupabaseRest.from_env(env)
    if db is None:
        print("SUPABASE_URL·SUPABASE_SECRET_KEY가 없다")
        return 1
    if (a.send or a.preview_to) and not (env.get("ALERT_EMAIL_FROM") or "").strip():
        print("ALERT_EMAIL_FROM(SES에서 확인한 보내는 주소)이 없다")
        return 1
    now = datetime.now(timezone.utc)
    site = (env.get("ALERT_SITE_URL") or "").strip().rstrip("/") or None
    sender = lambda: ses_sender((env.get("AWS_REGION") or "ap-northeast-2").strip(), env["ALERT_EMAIL_FROM"].strip())  # noqa: E731
    if a.preview_to:
        item = preview_item(load_notices(), a.preview_region, now)
        # 견본은 실제 사용자가 아니라 토큰 대신 'preview'를 넣는다(눌러도 끌 알림이 없다는 안내가 뜬다)
        unsub = (f"{site}/unsubscribe?t=preview", unsub_headers(f"{site}/api/alerts/unsubscribe?t=preview")) if site else None
        subj, text, html = compose(item, now.astimezone(KST).date(), site, unsub[0] if unsub else None)
        sender()(a.preview_to.strip(), "[견본] " + subj, text, html, headers=unsub[1] if unsub else None)
        print(json.dumps({"mode": "preview", **counts([item])}, ensure_ascii=False))  # 주소는 찍지 않는다
        return 0
    from tools.graphrag.engine import Engine

    state = fetch_state(db)
    engine = Engine(live=True) if any(s.get("new_notices") and s.get("condition_id") for s in state["settings"]) else None
    if engine is not None:
        rg, judge = engine.rg, engine_judge(engine, now.astimezone(KST).date())
    else:
        from tools.graphrag.regions import RegionGraph

        rg, judge = RegionGraph(), None
    import httpx

    from tools import doc_reminder

    url, key = (env.get("SUPABASE_URL") or "").strip(), (env.get("SUPABASE_SECRET_KEY") or "").strip()
    if with_docs := [s["user_id"] for s in state["settings"] if s.get("doc_reminder")]:
        with httpx.Client(timeout=10) as http:
            state["documents"] = doc_reminder.fetch(http, base_url(url), key, with_docs)
    broken: list[str] = []
    p = plan(state, load_notices(), rg, now, judge, a.resend, broken)
    broken += ["DocListError"] * (len(with_docs) - len(state.get("documents") or {}))
    if broken:
        print(f"!! 계산하지 못한 사용자 {len(broken)}명: {', '.join(sorted(set(broken)))}")
    print(json.dumps({"mode": ("resend" if a.resend else "send") if a.send else "dry-run", **counts(p)}, ensure_ascii=False))
    if not a.send:
        print("건수만 봤다. 보내려면 --send")
        return 0
    error = None
    res: Counter = Counter()
    try:
        with httpx.Client(timeout=10) as http:
            from api.core.unsubscribe import secret_from

            res = deliver(p, db, lambda uid: user_contact(http, url, key, uid), sender(), now, site, unsub_links(site, secret_from(env)))
    except Exception as e:  # noqa: BLE001 - 예상 못 한 실패도 요약은 남긴다
        error = type(e).__name__
        print(f"!! 발송 중단: {error}")
    print(json.dumps(dict(sorted(res.items())), ensure_ascii=False))
    failed = error is not None or run_failed(res) or bool(broken)
    record_summary(db, {**counts(p), **res, "ok": not failed, **({"plan_failures": len(broken)} if broken else {}), **({"error": error} if error else {}),
                        "at": now.isoformat(timespec="seconds")}, now)
    if failed:
        print("!! 발송·기록 실패가 있다(종료 코드 1)")
        return 1
    return 0


def record_summary(db, summary: dict, now: datetime) -> None:
    """발송 요약을 그날(KST) 수집 기록(ingest_runs.steps.alerts)에 붙이고 로그 끝에 한 줄 남긴다. 실패해도 발송 결과는 그대로."""
    from tools.pipeline.run_summary import attach

    day0 = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    try:
        summary = {**summary, "recorded_rows": attach(db, "alerts", summary, day0.isoformat(timespec="seconds"))}
    except Exception as e:  # noqa: BLE001
        summary = {**summary, "recorded_rows": 0, "record_error": type(e).__name__}
    print("요약 " + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
