"""감사 로그 저장소. 추가와 조회만 있다(표가 고치기·지우기를 막는다: supabase/migrations/20261129000000_system_tables.sql).

- SupabaseAuditStore: 배포 환경. `audit_logs` 표(서비스 키).
- MemoryAuditStore: 로컬 개발과 시험. 서버를 끄면 사라진다. 로컬 실행이 운영 표에 줄을 남기지 않게 따로 둔다.
"""
from __future__ import annotations

import threading
import uuid
from collections import deque
from datetime import datetime, timezone

TABLE = "audit_logs"
COLUMNS = "id,actor_id,action,target_type,target_id,allowed,created_at"


class MemoryAuditStore:
    persistent = False

    def __init__(self, maxlen: int = 1000):
        self._rows: deque[dict] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(self, row: dict) -> None:
        with self._lock:
            self._rows.append({"id": str(uuid.uuid4()), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **row})

    def page(self, *, since: datetime | None = None, until: datetime | None = None, action: str | None = None, allowed: bool | None = None,
             actor: str | None = None, offset: int = 0, limit: int = 50) -> tuple[list[dict], int]:
        def hit(r: dict) -> bool:
            at = datetime.fromisoformat(r["created_at"])
            return ((since is None or at >= since) and (until is None or at < until) and (action is None or r["action"] == action)
                    and (allowed is None or r["allowed"] is allowed) and (actor is None or r["actor_id"] == actor))

        with self._lock:
            rows = [dict(r) for r in reversed(self._rows) if hit(r)]
        return rows[offset:offset + limit], len(rows)


class SupabaseAuditStore:
    persistent = True

    def __init__(self, db):
        self._db = db

    def add(self, row: dict) -> None:
        self._db.insert(TABLE, [row])

    def page(self, *, since: datetime | None = None, until: datetime | None = None, action: str | None = None, allowed: bool | None = None,
             actor: str | None = None, offset: int = 0, limit: int = 50) -> tuple[list[dict], int]:
        f: dict[str, str] = {}
        span = [f"created_at.{op}.{at.isoformat()}" for op, at in (("gte", since), ("lt", until)) if at is not None]
        if span:  # 같은 열에 조건이 둘이라 and로 묶는다
            f["and"] = f"({','.join(span)})"
        if action:
            f["action"] = f"eq.{action}"
        if allowed is not None:
            f["allowed"] = f"is.{str(allowed).lower()}"
        if actor:
            f["actor_id"] = f"eq.{actor}"
        return self._db.page(TABLE, COLUMNS, f, order="created_at.desc,id.desc", offset=offset, limit=limit)
