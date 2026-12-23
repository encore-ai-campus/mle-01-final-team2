"""메일 알림 수신 거부(로그인 없이). 사용자 결정(2026-12-03, 팀 검토 전).

  POST /api/alerts/unsubscribe?t=<토큰>   그 사용자의 메일 알림을 끈다(email_enabled=false, 동의 시각 비움)

- 토큰은 알림 메일에만 들어 있다(api/core/unsubscribe.py). 토큰으로는 끄기만 할 수 있다.
- 메일 프로그램의 "구독 취소" 단추(RFC 8058 List-Unsubscribe-Post)도 이 주소로 POST한다. 본문은 보지 않는다.
- GET으로는 바꾸지 않는다(메일 보안 검사기가 링크를 미리 열어도 알림이 꺼지지 않게). 사람은 웹 /unsubscribe 화면에서 단추를 누른다.
- 이미 꺼져 있거나 설정 행이 없어도 같은 응답이다. 로그에 사용자 ID·토큰을 남기지 않는다.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query

from ..core.config import Settings, get_settings
from ..core.errors import api_error
from ..core.unsubscribe import read_token
from ..repositories.supabase_rest import SupabaseRest
from ..schemas.me import UnsubscribedResponse
from .alerts import SETTINGS, _db_call, get_alert_db

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
log = logging.getLogger("jiwongak.alerts")


def _secret(settings: Settings) -> str | None:
    for s in (settings.alert_unsubscribe_secret, settings.supabase_secret_key):
        if s is not None and s.get_secret_value().strip():
            return s.get_secret_value().strip()
    return None


@router.post("/unsubscribe", responses={200: {"model": UnsubscribedResponse}})
def unsubscribe(t: str = Query(..., max_length=120), settings: Settings = Depends(get_settings),
                db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid = read_token(t, _secret(settings))
    if uid is None:
        raise api_error(400, "INVALID_UNSUBSCRIBE_LINK", "수신 거부 링크가 올바르지 않습니다. 지원각 마이페이지에서 알림을 끌 수 있습니다.")
    _db_call(lambda: db.update(SETTINGS, {"user_id": f"eq.{uid}"}, {"email_enabled": False, "consent_at": None}, returning=False))
    log.info("alert unsubscribe via mail link")
    return {"unsubscribed": True}
