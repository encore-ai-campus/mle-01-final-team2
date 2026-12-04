#!/usr/bin/env python3
"""관심 공고 마감 알림·새 공고 알림 메일을 보낸다. 사용자 결정(2026-12-02, 팀 검토 전).

표(supabase/migrations/20261202000000_alerts.sql)를 서비스 키(SUPABASE_URL·SUPABASE_SECRET_KEY)로 읽는다.
메일을 켠(email_enabled, 동의 시각 있음) 사용자만 본다.
- DEADLINE: 관심 공고 중 마감까지 남은 날이 0~deadline_days인 공고. 같은 공고는 한 번만 알린다.
- NEW_NOTICE(new_notices를 켠 사용자): 마지막 새 공고 알림 뒤(없으면 최근 1일)에 올라온 모집 중 공고.
  고른 저장 조건(condition_id)의 지역이 있으면 다른 시도 공고는 뺀다(tools/graphrag/region_filter.py, 결정 C-6 ②).
  전 시도 태그지만 다른 시도 사업일 수 있는 공고는 빼지 않고 뒤로 보내며 '○○ 지역 사업일 수 있음'을 붙인다.
  그 조건 전체로 규칙 판정(tools/graphrag/evaluator.py, 규칙은 바꾸지 않는다)을 돌려 '신청 불가'(NOT_ELIGIBLE)인 공고도 뺀다.
  확인 필요·모르는 칸은 빼지 않는다(2026-12-03 사용자 결정, 팀 검토 전). 사용자당 10건까지.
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
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.repositories.supabase_rest import SupabaseRest, base_url  # noqa: E402

KST = timezone(timedelta(hours=9))
NEW_CAP = 10
NEW_LOOKBACK = timedelta(days=1)
DONE = {"SENT", "SKIPPED"}  # FAILED는 다음 실행에서 다시 보낸다(행은 덮어쓴다)


# ---------- 읽기 ----------
def _in(ids) -> str:
    return "in.(" + ",".join(sorted(ids)) + ")"


def fetch_state(db) -> dict:
    """메일을 켠 사용자의 설정·관심 공고·발송 기록·고른 조건. 다른 사용자 것은 읽지 않는다."""
    settings = [s for s in db.select("alert_settings", "user_id,deadline_days,new_notices,condition_id,consent_at",
                                     {"email_enabled": "eq.true"}) if s.get("consent_at")]
    uids = {s["user_id"] for s in settings}
    if not uids:
        return {"settings": [], "saved": [], "deliveries": [], "conditions": {}}
    saved = db.select("saved_notices", "user_id,notice_id", {"user_id": _in(uids)})
    deliveries = db.select("alert_deliveries", "user_id,kind,notice_id,sent_at,status", {"user_id": _in(uids)})
    cids = {s["condition_id"] for s in settings if s.get("condition_id")}
    conds = db.select("user_conditions", "id,user_id,conditions", {"id": _in(cids)}) if cids else []
    return {"settings": settings, "saved": saved, "deliveries": deliveries, "conditions": {c["id"]: c for c in conds}}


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
        except ValueError:
            out[k] = None
    pf = form.get("pre_founder")
    out["pre_founder"] = None if pf in (None, "") else (pf is True or pf == "yes")
    vu = form.get("sme_cert_valid_until")
    out["sme_cert_valid_until"] = vu if out["sme_status"] == "certified" and isinstance(vu, str) and vu else None
    at = form.get("applicant_type")
    out["applicant_type"] = list(at) if isinstance(at, list) and at else None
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
    """(공고, 판정 프로필 dict) → 판정(ELIGIBLE·NEEDS_CHECK·NOT_ELIGIBLE). 엔진에 없는 공고·못 읽는 조건은 None(빼지 않는다)."""
    from api.schemas.eligibility import ApplicantProfile
    from tools.graphrag.evaluator import Profile, evaluate_notice

    cache: dict[str, Profile | None] = {}

    def judge(n: dict, prof: dict) -> str | None:
        key = json.dumps(prof, sort_keys=True, ensure_ascii=False)
        if key not in cache:
            try:
                cache[key] = Profile(**ApplicantProfile(**prof).model_dump())
            except Exception:  # 형식이 틀린 저장 조건은 판정하지 않는다
                cache[key] = None
        en = engine.by_id.get(n["notice_id"])
        if cache[key] is None or en is None:
            return None
        return evaluate_notice(en, cache[key], engine.rg, today=today)["verdict"]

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


def plan(state: dict, notices: Mapping[str, dict], rg, now: datetime,
         judge: Callable[[dict, dict], str | None] | None = None) -> list[dict]:
    """사용자별 보낼 알림: [{user_id, DEADLINE: [공고 dict], NEW_NOTICE: [공고 dict]}]. 보낼 것이 없는 사용자는 뺀다.
    judge가 있으면 새 공고 중 고른 저장 조건으로 '신청 불가'인 것을 뺀다(관심 공고 마감 알림은 거르지 않는다)."""
    from tools.graphrag.region_filter import is_other_region

    today = now.astimezone(KST).date()
    done: set[tuple[str, str, str]] = set()
    last_new: dict[str, datetime] = {}
    for d in state["deliveries"]:
        if d.get("status") in DONE:
            done.add((d["user_id"], d["kind"], d["notice_id"]))
        if d["kind"] == "NEW_NOTICE" and d.get("status") == "SENT" and d.get("sent_at"):
            t = datetime.fromisoformat(d["sent_at"].replace("Z", "+00:00"))
            last_new[d["user_id"]] = max(t, last_new.get(d["user_id"], t))
    saved: dict[str, list[str]] = defaultdict(list)
    for s in state["saved"]:
        saved[s["user_id"]].append(s["notice_id"])
    open_notices = [n for n in notices.values() if _is_open(n, today)]

    out = []
    for st in state["settings"]:
        uid = st["user_id"]
        deadline = []
        for nid in saved.get(uid, []):
            n = notices.get(nid)
            d = _days_left(n, today) if n else None
            if d is not None and 0 <= d <= int(st.get("deadline_days") or 3) and (uid, "DEADLINE", nid) not in done:
                deadline.append(n)
        deadline.sort(key=lambda n: (n.get("application_end") or "", n["notice_id"]))
        new = []
        if st.get("new_notices"):
            since = (last_new.get(uid) or (now - NEW_LOOKBACK)).astimezone(KST).date().isoformat()
            cond = state["conditions"].get(st.get("condition_id"))
            sidos = _user_sidos(cond, rg)
            prof = profile_from_form((cond or {}).get("conditions")) if judge is not None else None
            cand = [n for n in open_notices if _published(n) >= since and (uid, "NEW_NOTICE", n["notice_id"]) not in done
                    and not (rg is not None and is_other_region(n, sidos, rg))
                    and not (prof is not None and judge(n, prof) == "NOT_ELIGIBLE")]
            new = sorted(cand, key=lambda n: (_published(n), n["notice_id"]), reverse=True)[:NEW_CAP]
            new = mark_maybe_region(new, sidos, rg)
        if deadline or new:
            out.append({"user_id": uid, "DEADLINE": deadline, "NEW_NOTICE": new})
    return out


def counts(p: list[dict]) -> dict:
    return {"users": len(p), "DEADLINE": sum(len(x["DEADLINE"]) for x in p), "NEW_NOTICE": sum(len(x["NEW_NOTICE"]) for x in p)}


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


def user_email(http, url: str, key: str, uid: str) -> str | None:
    """Supabase Auth 관리자 API로 받는 주소를 읽는다. 없거나 실패하면 None(주소·응답 본문은 찍지 않는다)."""
    r = http.get(f"{base_url(url)}/auth/v1/admin/users/{uid}", headers={"apikey": key, "Authorization": f"Bearer {key}"})
    if r.status_code != 200:
        return None
    return (r.json() or {}).get("email") or None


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


def deliver(p: list[dict], db, email_of: Callable[[str], str | None], send: Callable[..., None],
            now: datetime, site: str | None,
            links: Callable[[str], tuple[str, list[dict]] | None] | None = None) -> Counter:
    """보내고 발송 기록을 남긴다. 결과는 종류·상태별 건수만. links: 사용자별 수신 거부 링크·헤더(unsub_links)."""
    today = now.astimezone(KST).date()
    result: Counter = Counter()
    for item in p:
        uid = item["user_id"]
        try:
            to = email_of(uid)
        except Exception:  # noqa: BLE001 - 한 사람의 주소 조회 실패로 전체를 멈추지 않는다
            to, status = None, "FAILED"
        else:
            status = "SKIPPED" if not to else None
        if to:
            unsub = links(uid) if links else None
            subject, text, html = compose(item, today, site, unsub[0] if unsub else None)
            try:
                if unsub:
                    send(to, subject, text, html, headers=unsub[1])
                else:
                    send(to, subject, text, html)
                status = "SENT"
            except Exception as e:  # noqa: BLE001
                code = ((getattr(e, "response", None) or {}).get("Error") or {}).get("Code")  # 주소·메시지는 찍지 않는다
                print(f"발송 실패 1건: {type(e).__name__}{f' ({code})' if code else ''}")
                status = "FAILED"
        rows = [{"user_id": uid, "kind": kind, "notice_id": n["notice_id"], "status": status, "sent_at": now.isoformat()}
                for kind in ("DEADLINE", "NEW_NOTICE") for n in item[kind]]
        db.upsert("alert_deliveries", rows, on_conflict="user_id,kind,notice_id")
        for r in rows:
            result[f"{r['kind']}:{status}"] += 1
    return result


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
    p = plan(state, load_notices(), rg, now, judge)
    print(json.dumps({"mode": "send" if a.send else "dry-run", **counts(p)}, ensure_ascii=False))
    if not a.send:
        print("건수만 봤다. 보내려면 --send")
        return 0
    import httpx

    url, key = env["SUPABASE_URL"].strip(), env["SUPABASE_SECRET_KEY"].strip()
    with httpx.Client(timeout=10) as http:
        from api.core.unsubscribe import secret_from

        res = deliver(p, db, lambda uid: user_email(http, url, key, uid), sender(), now, site, unsub_links(site, secret_from(env)))
    print(json.dumps(dict(sorted(res.items())), ensure_ascii=False))
    record_summary(db, {**counts(p), **res, "at": now.isoformat(timespec="seconds")}, now)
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
