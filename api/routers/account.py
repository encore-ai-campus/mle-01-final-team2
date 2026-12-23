"""회원 탈퇴 `DELETE /api/me/account`. 사용자 결정(2026-12-04, 팀 검토 전).

- 로그인한 본인만 지운다. 실수 방지로 본문에 {"confirm": "탈퇴"}가 있어야 한다.
- 순서: 감사 로그 1줄(남는다) → 서류 보관함 파일(Storage user-documents/<ID>/) → Supabase Auth 사용자.
  Auth 사용자를 지우면 조건·동의·대화·관심 공고·알림 설정·발송 기록·상담 이력이 on delete cascade로 함께 지워진다.
- 감사 로그(audit_logs)는 추가 전용이라 남는다(사용자 ID·행동만, 이메일·내용 없음). 처리방침 §5와 같다.
- 서비스 키(SUPABASE_SECRET_KEY)로 부른다. 키·주소·사용자 ID를 로그에 남기지 않는다.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..core.config import Settings, get_settings
from ..core.errors import api_error
from ..dependencies.auth import CurrentUser, get_current_user
from ..repositories.supabase_rest import base_url
from ..schemas.me import AccountDeletedResponse
from .alerts import _uid

router = APIRouter(prefix="/api/me", tags=["account"])
log = logging.getLogger("jiwongak.account")

BUCKET = "user-documents"
PAGE = 100  # Storage 목록·지우기 한 번에 다루는 수
MAX_ROUNDS = 5
CONFIRM = "탈퇴"


class DeleteRequest(BaseModel):
    confirm: str = ""


class AccountAdmin:
    """Supabase 관리 호출(서비스 키). 시험에서는 get_account_admin을 바꿔 끼운다."""

    def __init__(self, url: str, key: str, client: Any = None):
        if client is None:
            import httpx

            client = httpx.Client(timeout=15)
        self._c, self._base = client, base_url(url)
        self._h = {"apikey": key, "Authorization": f"Bearer {key}"}

    def _ok(self, r, what: str):
        if r.status_code >= 300 and r.status_code != 404:
            raise RuntimeError(f"{what}: HTTP {r.status_code}")
        return r

    def audit(self, uid: str) -> None:
        self._ok(self._c.post(f"{self._base}/rest/v1/audit_logs", headers={**self._h, "Prefer": "return=minimal"},
                              json=[{"actor_id": uid, "action": "account.delete", "target_type": "user",
                                     "target_id": uid, "allowed": True}]), "audit")

    def _list_files(self, uid: str) -> list[str]:
        """<uid>/ 아래 모든 파일 경로. 한 번에 PAGE개씩 offset을 늘려 끝까지 보고, 하위 폴더(id가 null인 항목)는 따라 들어간다."""
        out: list[str] = []
        folders = [uid]
        while folders:
            folder = folders.pop()
            offset = 0
            while True:
                r = self._ok(self._c.post(f"{self._base}/storage/v1/object/list/{BUCKET}", headers=self._h,
                                          json={"prefix": folder, "limit": PAGE, "offset": offset,
                                                "sortBy": {"column": "name", "order": "asc"}}), "storage list")
                items = r.json() if r.status_code < 300 else []
                for o in items:
                    name = o.get("name")
                    if not name:
                        continue
                    path = f"{folder}/{name}"
                    (folders if "id" in o and o["id"] is None else out).append(path)
                if len(items) < PAGE:
                    break
                offset += PAGE
        return out

    def delete_documents(self, uid: str) -> int:
        """서류 보관함의 내 폴더(<uid>/)를 비운다. 목록을 끝까지 모은 뒤 PAGE개씩 지우고, 비었는지 다시 본다."""
        n = 0
        for _ in range(MAX_ROUNDS):  # 지우는 사이에 새로 올라온 파일까지. 끝없이 돌지 않게 횟수를 둔다
            paths = self._list_files(uid)
            if not paths:
                return n
            if any(not p.startswith(f"{uid}/") for p in paths):  # 남의 폴더는 절대 건드리지 않는다
                raise RuntimeError("storage list: path outside user folder")
            for i in range(0, len(paths), PAGE):
                self._ok(self._c.request("DELETE", f"{self._base}/storage/v1/object/{BUCKET}", headers=self._h,
                                         json={"prefixes": paths[i:i + PAGE]}), "storage delete")
            n += len(paths)
        raise RuntimeError("storage delete: files remain")

    def delete_user(self, uid: str) -> None:
        self._ok(self._c.delete(f"{self._base}/auth/v1/admin/users/{uid}", headers=self._h), "auth delete")


def get_account_admin(settings: Settings = Depends(get_settings)) -> AccountAdmin:
    if not (settings.supabase_url and settings.supabase_secret_key):
        raise api_error(503, "ACCOUNT_NOT_CONFIGURED", "서버 계정 설정이 없어 탈퇴를 처리할 수 없습니다.")
    return AccountAdmin(settings.supabase_url, settings.supabase_secret_key.get_secret_value())


@router.delete("/account", responses={200: {"model": AccountDeletedResponse}})
def delete_account(body: DeleteRequest, user: CurrentUser = Depends(get_current_user),
                   admin: AccountAdmin = Depends(get_account_admin)) -> dict:
    if body.confirm.strip() != CONFIRM:
        raise api_error(400, "CONFIRM_REQUIRED", f"확인을 위해 '{CONFIRM}'를 입력해 주세요.")
    uid = _uid(user)
    try:
        admin.audit(uid)
        files = admin.delete_documents(uid)
        admin.delete_user(uid)
    except Exception as e:  # noqa: BLE001
        log.warning("account delete failed: %s", type(e).__name__ if not isinstance(e, RuntimeError) else e)
        raise api_error(502, "ACCOUNT_DELETE_FAILED", "탈퇴 처리 중 오류가 났습니다. 잠시 뒤 다시 시도해 주세요.") from None
    log.info("account deleted (files=%d)", files)
    return {"deleted": True, "documents_deleted": files}
