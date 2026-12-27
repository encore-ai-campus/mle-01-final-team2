"""필수 동의(WBS F1.3, 설계서 FR-N16) 확인. 로그인 사용자의 저장 기능(/api/me 아래)이 쓴다.

- 서비스 이용 안내와 개인정보 수집·이용에 모두 동의하고, 동의한 글의 판(terms_version)이 지금 판과 같아야 한다.
  글의 뜻이 바뀌어 CONSENT_VERSION을 올리면 이미 가입한 사용자도 다시 한 번 동의한다.
- 동의하지 않아도 자기 자료를 지우는 일(DELETE)·탈퇴·메일 끄기 링크는 막지 않는다.
- 동의한 사실만 잠깐 기억한다(요청마다 저장소를 한 번 더 부르지 않게). 동의하지 않은 상태는 기억하지 않는다.
"""
from __future__ import annotations

import threading
import time

from fastapi import Depends, Request

from ..core.errors import api_error, storage_error
from ..repositories.supabase_rest import SupabaseError, SupabaseRest
from .auth import CurrentUser, get_current_user

CONSENTS = "consents"
CONSENT_VERSION = "2026-12-27"  # 웹(web/lib/consent.ts)과 같아야 한다(tests/test_consents_api.py가 견준다)
CONSENT_COLS = "terms,privacy,store_conditions,store_conversations,store_documents,terms_version"
CACHE_S = 600
CACHE_MAX = 5000


class _Agreed:
    """동의를 확인한 사용자 ID → 확인한 시각."""

    def __init__(self) -> None:
        self._at: dict[str, float] = {}
        self._lock = threading.Lock()

    def has(self, uid: str) -> bool:
        with self._lock:
            t = self._at.get(uid)
            return t is not None and time.monotonic() - t < CACHE_S

    def add(self, uid: str) -> None:
        with self._lock:
            if len(self._at) >= CACHE_MAX:
                self._at.clear()
            self._at[uid] = time.monotonic()

    def drop(self, uid: str) -> None:
        with self._lock:
            self._at.pop(uid, None)

    def clear(self) -> None:
        with self._lock:
            self._at.clear()


agreed = _Agreed()


def is_agreed(row: dict | None) -> bool:
    return bool(row and row.get("terms") and row.get("privacy") and row.get("terms_version") == CONSENT_VERSION)


def read_consents(db: SupabaseRest, uid: str) -> dict | None:
    try:
        rows = db.select(CONSENTS, CONSENT_COLS, {"user_id": f"eq.{uid}"}, limit=1)
    except SupabaseError as e:
        raise storage_error(e, "ALERTS_UNAVAILABLE") from None
    return rows[0] if rows else None


def make_require_consent(get_db):
    """저장소 의존성을 받아 라우터에 거는 확인 함수를 만든다."""

    def require_consent(request: Request, user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_db)) -> None:
        if request.method == "DELETE" or user.dev or agreed.has(user.user_id):
            return
        if not is_agreed(read_consents(db, user.user_id)):
            raise api_error(403, "CONSENT_REQUIRED", "서비스 이용 안내와 개인정보 수집·이용에 동의해야 쓸 수 있습니다. 화면을 새로 고쳐 동의해 주세요.")
        agreed.add(user.user_id)

    return require_consent
