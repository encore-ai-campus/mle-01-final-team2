"""감사 로그 기록(요구 FR-N12, MR-N5). 운영자·검수자가 바꾼 일과 거절된 관리자 접근을 남긴다.

- 남기는 것: 사용자 ID, 행동, 대상 종류와 ID, 허용 여부, 시각. 이메일·메모·원문·주소의 물음표 뒤(검색어)는 남기지 않는다.
- 기록은 뒤에서 한 줄로 처리한다. 저장에 실패해도 원래 작업은 그대로 끝나고, 실패는 서버 로그(`jiwongak.audit`)에 남는다.
- 같은 사용자가 같은 곳에서 거듭 거절되면 1분에 한 번만 표에 쓴다. 지울 수 없는 표라 반복 요청으로 커지지 않게 한다. 서버 로그에는 모두 남는다.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("jiwongak.audit")

# 행동 코드 → 화면 이름. 화면의 고르기 목록도 이 표를 쓴다
ACTIONS = {
    "review.save": "검수 저장",
    "review.verify": "검수 완료",
    "review.reopen": "검수 다시 열기",
    "review.ingest": "검수 결과 판정 반영",
    "engine.reload": "판정 엔진 다시 읽기",
    "reprocess.create": "실패 건 재처리 요청",
    "report.update": "오류 제보 처리",
    "account.delete": "회원 탈퇴",
    "admin.access": "관리자 화면 접근",
}
MAX_PENDING = 200
DENIED_WINDOW = 60.0


def _uuid(value: str | None) -> str | None:
    """표의 actor_id는 uuid다. 개발용 가짜 사용자('local-dev')처럼 uuid가 아니면 비운다."""
    try:
        return str(uuid.UUID(value or ""))
    except ValueError:
        return None


class AuditLog:
    def __init__(self, store):
        self.store = store
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audit")
        self._lock = threading.Lock()
        self._pending = 0
        self._denied: dict[tuple[str, str], float] = {}

    def record(self, user_id: str | None, action: str, target_type: str | None = None, target_id: str | None = None, allowed: bool = True) -> None:
        """한 줄을 남긴다. 어떤 이유로든 예외를 올리지 않는다."""
        try:
            row = {"actor_id": _uuid(user_id), "action": action, "target_type": target_type,
                   "target_id": target_id[:200] if target_id else None, "allowed": allowed}
            with self._lock:
                if self._pending >= MAX_PENDING:
                    log.error("audit dropped (queue full) action=%s allowed=%s", action, allowed)
                    return
                self._pending += 1
            try:
                self._pool.submit(self._write, row)
            except RuntimeError:  # 서버가 꺼지는 중
                with self._lock:
                    self._pending -= 1
                raise
        except Exception as e:  # noqa: BLE001 — 기록 실패가 원래 작업을 막지 않는다
            log.error("audit failed action=%s: %s", action, type(e).__name__)

    def _write(self, row: dict) -> None:
        try:
            self.store.add(row)
        except Exception as e:  # noqa: BLE001
            log.error("audit write failed action=%s actor=%s target=%s: %s", row["action"], row["actor_id"], row["target_id"], type(e).__name__)
        finally:
            with self._lock:
                self._pending -= 1

    def denied(self, user_id: str, target: str) -> None:
        """권한이 없어 거절한 관리자 접근. target은 '메서드 경로 틀'(실제 ID·검색어 없음)."""
        now = time.monotonic()
        with self._lock:
            if len(self._denied) > 1000:
                self._denied = {k: t for k, t in self._denied.items() if now - t < DENIED_WINDOW}
            if now - self._denied.get((user_id, target), -DENIED_WINDOW) < DENIED_WINDOW:
                return
            self._denied[(user_id, target)] = now
        self.record(user_id, "admin.access", "route", target, allowed=False)

    def flush(self, timeout: float = 5) -> None:
        """기다리는 기록이 다 써질 때까지 기다린다(시험용)."""
        self._pool.submit(lambda: None).result(timeout)
