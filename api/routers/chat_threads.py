"""챗봇 상담 이력을 로그인 사용자 계정(Supabase)에 둔다. 사용자 결정(2026-12-03, 팀 검토 전).

  GET    /api/me/chat-threads              내 상담 이력(최근 10개, 새것부터)
  PUT    /api/me/chat-threads/{thread_id}  대화 한 묶음 저장(있으면 덮어쓰기). 10개를 넘으면 오래된 것부터 지운다
  DELETE /api/me/chat-threads/{thread_id}  하나 지우기
  DELETE /api/me/chat-threads              모두 지우기

- 표: supabase/migrations/20261203100000_chat_threads.sql. 서비스 키로 부르므로 모든 읽기·쓰기를 로그인 사용자 ID로 거른다.
- Supabase 설정이 없거나 개발용 가짜 사용자면 503(alerts와 같다). 웹은 이때 브라우저 저장(localStorage)으로 돌아간다.
- 상담 이력 저장(선택 동의, consents.store_conversations)을 켠 사용자만 저장한다. 아니면 403 CHAT_STORE_OFF. 읽기·지우기는 된다.
- 대화 내용·사용자 ID를 로그에 남기지 않는다.
"""
from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from ..core.errors import api_error
from ..dependencies.auth import CurrentUser, get_current_user
from ..repositories.supabase_rest import SupabaseRest
from ..schemas.me import (
    ChatThread,
    ChatThreadListResponse,
    ThreadDeletedResponse,
    ThreadsClearedResponse,
)
from ..dependencies.consent import read_consents
from .alerts import _db_call, _uid, get_alert_db, require_consent

router = APIRouter(prefix="/api/me", tags=["chat-threads"], dependencies=[Depends(require_consent)])

TABLE = "chat_threads"
THREAD_LIMIT = 10  # 사용자당 상담 이력 수(웹 브라우저 저장과 같다)
MAX_TURNS = 8
MAX_BYTES = 900_000  # 대화 한 묶음 JSON 상한(문자 수). 요청 본문 전체 상한(APP_MAX_BODY_BYTES, 1MB)보다 작게
THREAD_ID = re.compile(r"^[A-Za-z0-9_:.\-]{1,100}$")
COLS = "id,title,notice_title,turns,updated_at"


class ThreadIn(BaseModel):
    title: str = Field("", max_length=200)
    notice_title: str | None = Field(None, max_length=300)
    turns: list[dict[str, Any]] = Field(..., min_length=1, max_length=MAX_TURNS)


def _check_id(thread_id: str) -> str:
    if not THREAD_ID.match(thread_id):
        raise api_error(422, "INVALID_THREAD_ID", "상담 이력 ID 형식이 올바르지 않습니다.")
    return thread_id


def _out(r: dict) -> dict:
    return {"id": r["id"], "title": r.get("title") or "", "notice_title": r.get("notice_title"),
            "turns": r.get("turns") or [], "updated_at": r.get("updated_at")}


@router.get("/chat-threads", responses={200: {"model": ChatThreadListResponse}})
def list_threads(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid = _uid(user)
    rows = _db_call(lambda: db.select(TABLE, COLS, {"user_id": f"eq.{uid}"}, order="updated_at.desc", limit=THREAD_LIMIT))
    items = [_out(r) for r in rows]
    return {"items": items, "total": len(items)}


@router.put("/chat-threads/{thread_id}", responses={200: {"model": ChatThread}})
def save_thread(body: ThreadIn, thread_id: str = Path(..., max_length=100), user: CurrentUser = Depends(get_current_user),
                db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid, tid = _uid(user), _check_id(thread_id)
    if not (read_consents(db, uid) or {}).get("store_conversations"):  # 선택 동의(2026-12-27). 거절해도 챗봇은 그대로 쓴다
        raise api_error(403, "CHAT_STORE_OFF", "상담 이력 저장에 동의하지 않아 계정에 저장하지 않았습니다. 마이페이지 상담 이력에서 바꿀 수 있습니다.")
    if len(json.dumps(body.turns, ensure_ascii=False)) > MAX_BYTES:
        raise api_error(413, "THREAD_TOO_LARGE", "대화가 너무 길어 저장하지 못했습니다.")
    row = {"user_id": uid, "id": tid, "title": body.title, "notice_title": body.notice_title, "turns": body.turns}
    saved = _db_call(lambda: db.upsert(TABLE, [row], on_conflict="user_id,id", returning=True))
    # 상한을 넘으면 오래된 것부터 지운다(방금 저장한 것은 남긴다)
    have = _db_call(lambda: db.select(TABLE, "id", {"user_id": f"eq.{uid}"}, order="updated_at.desc"))
    for old in [r["id"] for r in have if r["id"] != tid][THREAD_LIMIT - 1:]:
        _db_call(lambda old=old: db.delete(TABLE, {"user_id": f"eq.{uid}", "id": f"eq.{old}"}))
    return _out(saved[0] if saved else {**row, "updated_at": None})


@router.delete("/chat-threads/{thread_id}", responses={200: {"model": ThreadDeletedResponse}})
def delete_thread(thread_id: str = Path(..., max_length=100), user: CurrentUser = Depends(get_current_user),
                  db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid, tid = _uid(user), _check_id(thread_id)
    _db_call(lambda: db.delete(TABLE, {"user_id": f"eq.{uid}", "id": f"eq.{tid}"}))
    return {"id": tid, "deleted": True}


@router.delete("/chat-threads", responses={200: {"model": ThreadsClearedResponse}})
def delete_all(user: CurrentUser = Depends(get_current_user), db: SupabaseRest = Depends(get_alert_db)) -> dict:
    uid = _uid(user)
    _db_call(lambda: db.delete(TABLE, {"user_id": f"eq.{uid}"}))
    return {"deleted": True}
