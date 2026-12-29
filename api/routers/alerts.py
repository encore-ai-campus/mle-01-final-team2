"""관심 공고(★)·알림 설정을 서버(Supabase)에 둔다. 사용자 결정(2026-12-02, 팀 검토 전).

  GET    /api/me/saved-notices               내 관심 공고(공고 제목·마감일은 공고 데이터에서 붙인다)
  PUT    /api/me/saved-notices/{notice_id}   관심 공고에 넣기(이미 있으면 그대로)
  DELETE /api/me/saved-notices/{notice_id}   관심 공고에서 빼기
  PATCH  /api/me/saved-notices/{notice_id}   신청 단계·메모 바꾸기(보낸 항목만, 2026-12-16 사용자 결정·팀 검토 전)
  GET    /api/me/alerts                      내 알림 설정 + 고를 수 있는 저장 조건 목록
  GET    /api/me/alert-deliveries            내게 보낸 알림 메일 이력(2026-12-29 멘토링, 팀 검토 전)
  PUT    /api/me/alerts                      알림 설정 바꾸기. 메일을 켜면 동의 시각(consent_at)을 지금으로 남긴다
  GET    /api/me/condition                   계정에 저장한 내 기업 조건(user_conditions 기본 1행, 2026-12-03 사용자 결정·팀 검토 전)
  PUT    /api/me/condition                   내 기업 조건 저장(덮어쓰기, 동의 시각 남김)
  DELETE /api/me/condition                   내 기업 조건 지우기

- 표: supabase/migrations/20261202000000_alerts.sql(saved_notices·alert_settings), 단계·메모 컬럼은 20261216000000_saved_notices_stage.sql.
  메일 발송은 tools/send_alerts.py, 마감 지난 관심 공고 정리는 tools/cleanup_saved.py.
- 서비스 키(SUPABASE_SECRET_KEY)로 부르므로 RLS를 건너뛴다. 그래서 모든 읽기·쓰기를 로그인 사용자 ID로 거른다.
- Supabase 설정이 없거나 개발용 가짜 사용자(APP_DEV_AUTH)면 503. 웹은 이때 브라우저 저장(localStorage)으로 돌아간다.
- 이메일 주소는 저장하지 않는다(보낼 때 auth.users에서 읽는다). 로그에 사용자 ID·공고 ID를 남기지 않는다.
"""
from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from ..core.config import Settings, get_settings
from ..core.errors import api_error, storage_error
from ..dependencies.auth import CurrentUser, get_current_user
from ..dependencies.consent import make_require_consent
from ..repositories.supabase_rest import SupabaseError, SupabaseRest
from ..schemas.me import (
    AlertDeliveryListResponse,
    AlertSettingsResponse,
    MyConditionResponse,
    SavedNoticeListResponse,
    SavedPatchResponse,
    SavedToggleResponse,
)

log = logging.getLogger("jiwongak.alerts")

SAVED, SETTINGS, CONDITIONS, CONSENTS, DELIVERIES = "saved_notices", "alert_settings", "user_conditions", "consents", "alert_deliveries"
DELIVERY_LIMIT = 200  # 한 번에 보여 주는 이력(공고 수)
SAVED_LIMIT = 500  # 한 사용자의 관심 공고 상한(임시 기본값)
STAGES = ("saved", "preparing", "submitted", "selected", "rejected")  # DB check 제약과 같다. NULL은 saved로 본다
MEMO_MAX = 300
NOTICE_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_:.\-]{0,199}$")
FREQUENCY = "new_notice_frequency"  # 20261227000000_alert_frequency.sql. 적용 전 DB에서는 없는 칸이라 '매일'로만 돈다
DOC_REMINDER = "doc_reminder"  # 20261229000000_doc_renewal.sql. 적용 전 DB에서는 고를 수 없다(null)
NO_COLUMN = ("42703", "PGRST204")  # PostgREST: 없는 칸을 읽을 때 / 쓸 때
DEFAULTS = {"email_enabled": False, "deadline_days": 3, "new_notices": False, "condition_id": None, "consent_at": None, "updated_at": None}


def get_alert_db(settings: Settings = Depends(get_settings)) -> SupabaseRest:
    """서비스 키 REST 클라이언트. 시험에서는 이 의존성을 바꿔 끼운다."""
    if not (settings.supabase_url and settings.supabase_secret_key):
        raise api_error(503, "ALERTS_NOT_CONFIGURED", "서버 저장(Supabase) 설정이 없어 관심 공고·알림을 서버에 둘 수 없습니다. 이 기기 브라우저에만 저장됩니다.")
    return SupabaseRest(settings.supabase_url, settings.supabase_secret_key.get_secret_value(), timeout=10)


# 필수 동의(F1.3)를 받은 사용자만 쓴다. 지우기(DELETE)는 동의와 관계없이 열어 둔다
require_consent = make_require_consent(get_alert_db)
router = APIRouter(prefix="/api/me", tags=["alerts"], dependencies=[Depends(require_consent)])


def get_notice_meta() -> Callable[[str], dict | None]:
    """공고 ID → 화면용 정보(제목·마감일·출처·기관). 정리층 원본(마감 보관 공고 포함)을 한 번 읽어 쓴다. 없으면 None."""
    from ..dependencies import cleaned_raw

    def meta(notice_id: str) -> dict | None:
        try:
            r = cleaned_raw().get(notice_id)
        except Exception:  # noqa: BLE001 - 공고 데이터가 없는 환경(시험·CI): 제목 없이 ID만 돌려준다
            return None
        if not r:
            return None
        return {"title": r.get("title"), "deadline": r.get("application_end"), "source": r.get("source_system"),
                "apply_url": r.get("apply_url"), "detail_url": r.get("detail_url"),
                "organization": (r.get("org_names") or [None])[0]}

    return meta


def _uid(user: CurrentUser) -> str:
    """Supabase 사용자 ID(uuid)만 받는다. 개발용 가짜 사용자는 서버 저장을 쓰지 않는다."""
    try:
        if user.dev:
            raise ValueError
        return str(uuid.UUID(user.user_id))
    except ValueError:
        raise api_error(503, "ALERTS_NOT_AVAILABLE", "이 로그인으로는 서버 저장을 쓸 수 없습니다. 이 기기 브라우저에만 저장됩니다.") from None


def _db_call(fn: Callable[[], object]):
    try:
        return fn()
    except SupabaseError as e:
        log.warning("%s", e)
        raise storage_error(e, "ALERTS_UNAVAILABLE") from None


def _check_notice_id(notice_id: str) -> str:
    if not NOTICE_ID.match(notice_id):
        raise api_error(422, "INVALID_NOTICE_ID", "공고 ID 형식이 올바르지 않습니다.")
    return notice_id


# ---------- 관심 공고 ----------
@router.get("/saved-notices", responses={200: {"model": SavedNoticeListResponse}})
def list_saved(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db),
               meta: Callable[[str], dict | None] = Depends(get_notice_meta)) -> dict:
    uid = _uid(user)
    rows = _db_call(lambda: db.select(SAVED, "notice_id,created_at,stage,memo", {"user_id": f"eq.{uid}"}, order="created_at.asc"))
    items = []
    for r in rows:
        m = meta(r["notice_id"]) or {}
        items.append({"notice_id": r["notice_id"], "saved_at": r.get("created_at"), "title": m.get("title"),
                      "deadline": m.get("deadline"), "source": m.get("source"), "organization": m.get("organization"),
                      "apply_url": m.get("apply_url"), "detail_url": m.get("detail_url"),
                      "known": bool(m), "stage": r.get("stage") or "saved", "memo": r.get("memo") or ""})
    return {"items": items, "total": len(items)}


@router.put("/saved-notices/{notice_id}", responses={200: {"model": SavedToggleResponse}})
def save_notice(notice_id: str = Path(..., max_length=200), user: CurrentUser = Depends(get_current_user),
                db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid, nid = _uid(user), _check_notice_id(notice_id)
    have = _db_call(lambda: db.select(SAVED, "notice_id", {"user_id": f"eq.{uid}"}))
    if nid not in {r["notice_id"] for r in have}:
        if len(have) >= SAVED_LIMIT:
            raise api_error(409, "SAVED_LIMIT", f"관심 공고는 {SAVED_LIMIT}개까지 저장할 수 있습니다.")
        _db_call(lambda: db.upsert(SAVED, [{"user_id": uid, "notice_id": nid}], on_conflict="user_id,notice_id", ignore_duplicates=True))
    return {"notice_id": nid, "saved": True}


@router.delete("/saved-notices/{notice_id}", responses={200: {"model": SavedToggleResponse}})
def unsave_notice(notice_id: str = Path(..., max_length=200), user: CurrentUser = Depends(get_current_user),
                  db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid, nid = _uid(user), _check_notice_id(notice_id)
    _db_call(lambda: db.delete(SAVED, {"user_id": f"eq.{uid}", "notice_id": f"eq.{nid}"}))
    return {"notice_id": nid, "saved": False}


class SavedPatchIn(BaseModel):
    stage: Literal["saved", "preparing", "submitted", "selected", "rejected"] | None = Field(None, description="신청 단계")
    memo: str | None = Field(None, max_length=MEMO_MAX, description="메모(300자까지, 빈 글자면 지운다)")


@router.patch("/saved-notices/{notice_id}", responses={200: {"model": SavedPatchResponse}})
def patch_saved(body: SavedPatchIn, notice_id: str = Path(..., max_length=200), user: CurrentUser = Depends(get_current_user),
                db: SupabaseRest = Depends(get_alert_db)) -> dict:
    """관심 공고의 신청 단계·메모를 바꾼다. 보낸 항목만 바꾸고, 관심 공고에 없는 공고면 404."""
    uid, nid = _uid(user), _check_notice_id(notice_id)
    values: dict = {}
    if "stage" in body.model_fields_set:
        values["stage"] = body.stage if body.stage and body.stage != "saved" else None
    if "memo" in body.model_fields_set:
        values["memo"] = (body.memo or "").strip() or None
    if not values:
        raise api_error(422, "NOTHING_TO_UPDATE", "바꿀 항목(stage·memo)이 없습니다.")
    rows = _db_call(lambda: db.update(SAVED, {"user_id": f"eq.{uid}", "notice_id": f"eq.{nid}"}, values))
    if not rows:
        raise api_error(404, "NOT_SAVED", "관심 공고에 없는 공고입니다. 먼저 관심 공고에 넣으세요.")
    row = rows[0]
    return {"notice_id": nid, "stage": row.get("stage") or "saved", "memo": row.get("memo") or ""}


# ---------- 알림 설정 ----------
class AlertSettingsIn(BaseModel):
    email_enabled: bool = False
    deadline_days: int = Field(3, ge=1, le=30, description="관심 공고 마감 며칠 전부터 알릴지(1~30)")
    new_notices: bool = False
    new_notice_frequency: Literal["daily", "weekly"] | None = Field(None, description="새 공고 알림 주기. 보내지 않으면 지금 값을 둔다")
    doc_reminder: bool | None = Field(None, description="보관함 서류 반년 갱신 알림. 보내지 않으면 지금 값을 둔다")
    condition_id: uuid.UUID | None = Field(None, description="새 공고 알림을 거를 저장 조건(user_conditions.id): 다른 시도·신청 불가 공고를 뺀다. 없으면 거르지 않는다")


def _conditions(db: SupabaseRest, uid: str) -> list[dict]:
    rows = _db_call(lambda: db.select(CONDITIONS, "id,name,kind", {"user_id": f"eq.{uid}"}, order="updated_at.desc"))
    return [{"id": r["id"], "name": r.get("name"), "kind": r.get("kind")} for r in rows]


def _current(db: SupabaseRest, uid: str) -> tuple[dict, tuple[str, ...]]:
    """(저장한 설정, 나중에 더한 칸 중 DB에 있는 것)."""
    cols, mine = "email_enabled,deadline_days,new_notices,condition_id,consent_at,updated_at", {"user_id": f"eq.{uid}"}

    def read() -> tuple[list[dict], tuple[str, ...]]:
        for have in ((FREQUENCY, DOC_REMINDER), (FREQUENCY,)):  # 마이그레이션 순서대로 생긴다
            try:
                return db.select(SETTINGS, ",".join((cols, *have)), mine, limit=1), have
            except SupabaseError as e:
                if e.code not in NO_COLUMN:
                    raise
        return db.select(SETTINGS, cols, mine, limit=1), ()

    rows, have = _db_call(read)
    return (rows[0] if rows else {}), have


def _out(row: dict, have: tuple[str, ...], conditions: list[dict]) -> dict:
    return {**DEFAULTS, **{k: v for k, v in row.items() if k in DEFAULTS}, FREQUENCY: (row.get(FREQUENCY) or "daily") if FREQUENCY in have else None,
            DOC_REMINDER: bool(row.get(DOC_REMINDER)) if DOC_REMINDER in have else None, "conditions": conditions}


@router.get("/alerts", responses={200: {"model": AlertSettingsResponse}})
def get_alerts(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid = _uid(user)
    return _out(*_current(db, uid), _conditions(db, uid))


@router.put("/alerts", responses={200: {"model": AlertSettingsResponse}})
def put_alerts(body: AlertSettingsIn, user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid = _uid(user)
    conditions = _conditions(db, uid)
    cid = str(body.condition_id) if body.condition_id else None
    if cid and cid not in {c["id"] for c in conditions}:  # 서비스 키는 RLS를 건너뛰므로 자기 조건인지 여기서 본다
        raise api_error(422, "INVALID_CONDITION", "내가 저장한 조건만 고를 수 있습니다.")
    cur, have = _current(db, uid)
    if body.new_notice_frequency == "weekly" and FREQUENCY not in have:  # 저장하지 못한 것을 저장했다고 하지 않는다
        raise api_error(503, "FREQUENCY_NOT_READY", "알림 주기는 아직 바꿀 수 없습니다. 지금은 매일 보냅니다.")
    if body.doc_reminder and DOC_REMINDER not in have:
        raise api_error(503, "DOC_REMINDER_NOT_READY", "서류 갱신 알림은 아직 켤 수 없습니다. 다른 알림은 그대로 바꿀 수 있습니다.")
    if body.email_enabled:  # 메일을 새로 켤 때 동의 시각을 남긴다(이미 켜 있으면 처음 동의 시각을 둔다)
        consent_at = cur.get("consent_at") if cur.get("email_enabled") and cur.get("consent_at") else datetime.now(timezone.utc).isoformat()
    else:  # 끄면 동의도 거둔 것으로 본다
        consent_at = None
    row = {"user_id": uid, "email_enabled": body.email_enabled, "deadline_days": body.deadline_days, "new_notices": body.new_notices,
           "condition_id": cid, "consent_at": consent_at}
    if FREQUENCY in have:
        row[FREQUENCY] = body.new_notice_frequency or cur.get(FREQUENCY) or "daily"
    if DOC_REMINDER in have:
        row[DOC_REMINDER] = bool(cur.get(DOC_REMINDER)) if body.doc_reminder is None else body.doc_reminder
    saved = _db_call(lambda: db.upsert(SETTINGS, [row], on_conflict="user_id", returning=True))
    return _out(saved[0] if saved else row, have, conditions)


@router.get("/alert-deliveries", responses={200: {"model": AlertDeliveryListResponse}})
def list_deliveries(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db),
                    meta: Callable[[str], dict | None] = Depends(get_notice_meta)) -> dict:
    """내게 보낸 알림 메일에 든 공고·서류, 새것부터. 같은 메일에 든 것은 sent_at이 같다.
    보낸 것(SENT)과 보내지 못한 것(FAILED)만 준다. SKIPPED(보내지 않고 끝낸 것)는 메일이 가지 않아 뺀다."""
    from tools.doc_reminder import label_of

    uid = _uid(user)
    rows = _db_call(lambda: db.select(DELIVERIES, "kind,notice_id,sent_at,status", {"user_id": f"eq.{uid}", "status": "in.(SENT,FAILED)"},
                                      order="sent_at.desc", limit=DELIVERY_LIMIT))
    items = []
    for r in rows:
        doc = label_of(r["notice_id"])
        m = {} if doc else meta(r["notice_id"]) or {}
        items.append({"kind": r["kind"], "notice_id": None if doc else r["notice_id"], "title": doc or m.get("title"),
                      "deadline": m.get("deadline"), "sent_at": r["sent_at"], "status": r["status"]})
    return {"items": items, "total": len(items)}


# ---------- 내 기업 조건(계정 저장) ----------
# 사용자 결정(2026-12-03, 팀 검토 전): 마이페이지의 내 기업 조건을 계정(user_conditions, kind=SUPPORT, is_default)에 둔다.
# 웹 조건 폼(web/lib/profile.ts ProfileForm) 그대로 저장한다. 알 수 있는 칸·값 모양만 받고, 저장하면 동의 시각(consent_at)을 남긴다.
COND_NAME = "내 기업 조건"
FORM_TEXT = {"region", "business_start_date", "business_age_years", "birth_date", "founder_age", "pre_founder", "sme_status",
             "sme_cert_valid_until", "employees", "revenue_million", "sort_pref"}
SORT_PREFS = {"", "relevance", "relevance_amount", "deadline", "latest", "amount"}  # 결과·알림 정렬 선호(2026-12-16, 팀 검토 전)
FORM_LIST = {"applicant_type", "industry_sectors", "business_types", "certifications"}


class ConditionIn(BaseModel):
    form: dict = Field(description="웹 조건 폼(ProfileForm). 모르는 칸은 받지 않는다")


def _clean_form(form: dict) -> dict:
    out: dict = {}
    for k, v in form.items():
        if k == "sort_pref" and v not in SORT_PREFS:
            raise api_error(422, "INVALID_CONDITION_FORM", "보는 순서 값을 저장할 수 없습니다.")
        if k in FORM_TEXT and isinstance(v, str) and len(v) <= 40:
            out[k] = v
        elif k in FORM_LIST and isinstance(v, list) and len(v) <= 20 and all(isinstance(x, str) and len(x) <= 30 for x in v):
            out[k] = v
        else:
            raise api_error(422, "INVALID_CONDITION_FORM", f"조건 칸 '{k}'을(를) 저장할 수 없습니다.")
    return out


def _default_condition(db: SupabaseRest, uid: str) -> dict | None:
    rows = _db_call(lambda: db.select(CONDITIONS, "id,conditions,updated_at",
                                      {"user_id": f"eq.{uid}", "kind": "eq.SUPPORT", "is_default": "eq.true"}, limit=1))
    return rows[0] if rows else None


@router.get("/condition", responses={200: {"model": MyConditionResponse}})
def get_condition(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    """계정에 저장한 내 기업 조건. 없으면 form=null."""
    row = _default_condition(db, _uid(user))
    return {"id": row["id"], "form": row.get("conditions"), "updated_at": row.get("updated_at")} if row else \
        {"id": None, "form": None, "updated_at": None}


@router.put("/condition", responses={200: {"model": MyConditionResponse}})
def put_condition(body: ConditionIn, user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    """내 기업 조건을 계정에 저장(있으면 덮어쓴다). 알림 설정의 '새 공고 지역' 조건으로도 고를 수 있다."""
    uid, form = _uid(user), _clean_form(body.form)
    now = datetime.now(timezone.utc).isoformat()
    # '계정에 저장'을 누른 것이 조건 저장 동의다(RLS 정책과 같은 규칙: consents.store_conditions). 다른 동의 칸은 건드리지 않는다
    _db_call(lambda: db.upsert(CONSENTS, [{"user_id": uid, "store_conditions": True, "updated_at": now}], on_conflict="user_id"))
    row = _default_condition(db, uid)
    if row:
        saved = _db_call(lambda: db.update(CONDITIONS, {"id": f"eq.{row['id']}", "user_id": f"eq.{uid}"},
                                           {"conditions": form, "consent_at": now}))
    else:
        saved = _db_call(lambda: db.insert(CONDITIONS, [{"user_id": uid, "name": COND_NAME, "kind": "SUPPORT", "is_default": True,
                                                          "conditions": form, "consent_at": now}], returning=True))
    r = saved[0] if saved else {}
    return {"id": r.get("id") or (row or {}).get("id"), "form": form, "updated_at": r.get("updated_at") or now}


@router.delete("/condition", responses={200: {"model": MyConditionResponse}})
def delete_condition(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    """계정에 저장한 내 기업 조건을 지운다. 알림 설정이 이 조건을 가리키면 FK(on delete set null)로 지역 거르기만 풀린다."""
    uid = _uid(user)
    row = _default_condition(db, uid)
    if row:
        _db_call(lambda: db.delete(CONDITIONS, {"id": f"eq.{row['id']}", "user_id": f"eq.{uid}"}))
    return {"id": None, "form": None, "updated_at": None}
