"""서비스 이용 동의(WBS F1.3, 설계서 SCR-00-1). 표는 public.consents(20261129000000_system_tables.sql)이고 바꾸지 않았다.

  GET /api/me/consents   내 동의 상태. required=true면 웹이 동의 화면을 띄운다
  PUT /api/me/consents   필수 두 가지(서비스 이용 안내·개인정보)에 동의한다. 상담 이력 저장(선택)도 함께 정한다

- 필수 동의가 없으면 /api/me 아래 저장 기능이 403 CONSENT_REQUIRED다(api/dependencies/consent.py). 이 두 경로·/api/me·탈퇴는 열려 있다.
- 기업 조건·서류·메일 알림의 선택 동의는 지금처럼 그 기능을 처음 쓸 때 따로 받는다(alerts.py, web MyDocuments·AlertSettings).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..core.errors import api_error
from ..dependencies.auth import CurrentUser, get_current_user
from ..dependencies.consent import CONSENT_VERSION, CONSENTS, agreed, is_agreed, read_consents
from ..repositories.supabase_rest import SupabaseRest
from ..schemas.me import ConsentResponse
from .alerts import _db_call, _uid, get_alert_db

router = APIRouter(prefix="/api/me", tags=["consents"])


class ConsentIn(BaseModel):
    terms: bool = Field(description="[필수] 서비스 이용 안내")
    privacy: bool = Field(description="[필수] 개인정보 수집·이용")
    version: str = Field(max_length=40, description="화면에 보여 준 글의 판. 지금 판과 다르면 409")
    store_conversations: bool | None = Field(None, description="[선택] 상담 이력을 계정에 저장. 보내지 않으면 그대로 둔다")


def _out(row: dict | None) -> dict:
    r = row or {}
    return {"required": not is_agreed(row), "current_version": CONSENT_VERSION, "agreed_version": r.get("terms_version"),
            **{k: bool(r.get(k)) for k in ("terms", "privacy", "store_conditions", "store_conversations", "store_documents")}}


@router.get("/consents", responses={200: {"model": ConsentResponse}})
def get_consents(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    return _out(read_consents(db, _uid(user)))


@router.put("/consents", responses={200: {"model": ConsentResponse}})
def put_consents(body: ConsentIn, user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid = _uid(user)
    if not (body.terms and body.privacy):
        raise api_error(422, "CONSENT_REQUIRED", "필수 항목 두 가지에 모두 동의해야 로그인 기능을 쓸 수 있습니다.")
    if body.version != CONSENT_VERSION:
        raise api_error(409, "CONSENT_VERSION_CHANGED", "안내 글이 바뀌었습니다. 화면을 새로 고쳐 다시 확인해 주세요.")
    row = {"user_id": uid, "terms": True, "privacy": True, "terms_version": CONSENT_VERSION}
    if body.store_conversations is not None:
        row["store_conversations"] = body.store_conversations
    saved = _db_call(lambda: db.upsert(CONSENTS, [row], on_conflict="user_id", returning=True))
    agreed.add(uid)
    return _out(saved[0] if saved else row)
