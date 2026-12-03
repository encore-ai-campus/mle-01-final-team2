"""메일 알림 수신 거부 토큰(로그인 없이 한 번에 끄기). 사용자 결정(2026-12-03, 팀 검토 전).

- 토큰 = "<사용자 ID>.<서명>". 서명은 사용자 ID에 대한 HMAC-SHA256 앞 18바이트(base64url)다. 새 표를 만들지 않는다.
- 서명 키는 ALERT_UNSUBSCRIBE_SECRET이 있으면 그것, 없으면 서버 비밀 키(SUPABASE_SECRET_KEY)에서 용도 이름으로 파생한다.
  비밀 키를 바꾸면 이미 보낸 메일의 링크는 더 이상 맞지 않는다(그때는 마이페이지에서 끈다).
- 토큰으로 할 수 있는 일은 그 사용자의 메일 알림 끄기뿐이다(켜기·읽기 없음). 만료는 두지 않는다(오래된 메일에서도 끌 수 있게).
- 메일 발송(tools/send_alerts.py)과 API(api/routers/unsubscribe.py)가 같은 함수를 쓴다. 키·토큰은 로그에 남기지 않는다.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import uuid
from collections.abc import Mapping

PURPOSE = b"jiwongak-alert-unsubscribe-v1"
SIG_BYTES = 18


def secret_from(env: Mapping[str, str | None]) -> str | None:
    """서명 원료. 둘 다 없으면 None(링크를 만들지 않는다)."""
    for k in ("ALERT_UNSUBSCRIBE_SECRET", "SUPABASE_SECRET_KEY"):
        v = (env.get(k) or "").strip()
        if v:
            return v
    return None


def _sig(user_id: str, secret: str) -> str:
    key = hmac.new(secret.encode(), PURPOSE, hashlib.sha256).digest()
    raw = hmac.new(key, user_id.encode(), hashlib.sha256).digest()[:SIG_BYTES]
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def make_token(user_id: str, secret: str) -> str:
    uid = str(uuid.UUID(user_id))
    return f"{uid}.{_sig(uid, secret)}"


def read_token(token: str | None, secret: str | None) -> str | None:
    """맞는 토큰이면 사용자 ID, 아니면 None."""
    if not token or not secret or len(token) > 120 or "." not in token:
        return None
    uid, sig = token.split(".", 1)
    try:
        uid = str(uuid.UUID(uid))
    except ValueError:
        return None
    return uid if hmac.compare_digest(_sig(uid, secret), sig) else None
