"""오류 제보를 서버 파일과 Supabase `error_reports` 표에 함께 둔다(`REPORT_STORE=supabase`, 팀 검토 전).

- 파일(`error_reports.py`)에 먼저 쓰고 표에 복사한다. 표가 아직 없거나 Supabase가 죽어도 제보는 지금처럼 파일에 남는다.
- 표에 못 넣은 행은 다음에 표 쓰기가 되거나 서버가 다시 뜰 때(`sync`) 올린다. 예전 파일의 제보도 이때 올라간다.
  `report_id`가 기본 키라 결과를 모르는 쓰기를 다시 보내도 두 건이 되지 않는다.
- 읽을 때는 둘을 합치고, 같은 제보면 나중에 처리한 쪽을 쓴다. 표를 못 읽으면 파일 것만 주고 `partial=True`로 알린다.
- 표: supabase/migrations/20261222000000_error_reports.sql. 제보 내용·사용자 ID를 로그에 남기지 않는다.
"""
from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from datetime import datetime

from .error_reports import ErrorReportStore, new_row
from .supabase_rest import SupabaseError, SupabaseRest, chunks

log = logging.getLogger("jiwongak.reports")
TABLE = "error_reports"
BATCH = 200
BASE = ("report_id", "created_at", "status", "notice_id", "user_id", "kind", "message", "evaluation_id", "reason_codes")
HANDLED = ("admin_note", "handled_by", "handled_at", "history")  # 처리한 적이 없으면 파일 행에 없는 키


class ReportStoreUnavailable(RuntimeError):
    """파일에도 표에도 남기지 못했거나, 있는 제보인지 확인할 수 없다."""


def to_db(row: dict) -> dict:
    out = {k: row.get(k) for k in BASE + HANDLED}
    try:
        out["user_id"] = str(uuid.UUID(str(row.get("user_id"))))
    except ValueError:  # 개발용 가짜 사용자 등
        out["user_id"] = None
    out["message"], out["reason_codes"], out["history"] = row.get("message") or "", row.get("reason_codes") or [], row.get("history") or []
    return out


def from_db(rec: dict) -> dict:
    return {k: rec.get(k) for k in BASE} | {k: rec[k] for k in HANDLED if rec.get(k)}


def _version(row: dict) -> tuple[float, int]:
    at = row.get("handled_at")
    return (datetime.fromisoformat(at).timestamp() if at else 0.0, len(row.get("history") or []))


class SupabaseReportStore:
    def __init__(self, db: SupabaseRest, file: ErrorReportStore):
        self.db, self.file = db, file
        self._pending = True  # 표에 없는 파일 행이 있을 수 있다(처음에는 모른다)
        self._update_lock = threading.Lock()

    # ---------- 표 쓰기 ----------
    def _upsert(self, recs: list[dict]) -> bool:
        """모두 넣으면 True. 한 행이 제약에 걸리면 나머지는 하나씩 넣는다. 접속 실패는 그대로 올린다."""
        try:
            self.db.upsert(TABLE, recs, on_conflict="report_id")
            return True
        except SupabaseError as e:
            if not (e.code or "").startswith(("22", "23")):  # 값·제약 오류가 아니다
                raise
            if len(recs) > 1:
                return all([self._upsert([r]) for r in recs])
            if e.code == "23503" and recs[0]["user_id"]:  # 그 사이 탈퇴한 사용자
                return self._upsert([{**recs[0], "user_id": None}])
            log.warning("report rejected by table: %s", e.code)
            return False

    def _copy(self, row: dict) -> bool:
        """한 행을 표에 복사한다. 실패는 기록만 하고 False(파일에는 이미 있다)."""
        try:
            ok = self._upsert([to_db(row)])
        except Exception as e:  # noqa: BLE001 — 표 문제로 제보를 막지 않는다
            log.warning("report copy failed: %s", type(e).__name__)
            ok = False
        if not ok:
            self._pending = True
        elif self._pending:
            self.sync()
        return ok

    def sync(self) -> bool:
        """표에 없거나 파일이 더 새로운 제보를 올린다. 실패하면 False이고 다음에 다시 한다."""
        try:
            self._pending = False  # 아래에서 읽은 뒤에 실패한 행은 _copy가 다시 True로 만든다
            have = {r["report_id"]: r for r in self.db.select(TABLE, "*")}
            todo = [to_db(r) for r in self.file.rows()
                    if r.get("report_id") and (r["report_id"] not in have or _version(r) > _version(have[r["report_id"]]))]
            done = all([self._upsert(part) for part in chunks(todo, BATCH)])
        except Exception as e:  # noqa: BLE001
            log.warning("report sync failed: %s", type(e).__name__)
            done = False
        if not done:
            self._pending = True
        return done

    def _save(self, row: dict, to_file: Callable[[dict], None]) -> None:
        try:
            to_file(row)
            in_file = True
        except OSError as e:  # 디스크 가득 참·권한
            log.error("report file write failed: %s", type(e).__name__)
            in_file = False
        if not self._copy(row) and not in_file:
            raise ReportStoreUnavailable("report not stored")

    # ---------- 라우터가 쓰는 모양(ErrorReportStore와 같다) ----------
    def add(self, **fields) -> dict:
        row = new_row(**fields)
        self._save(row, self.file.append)
        return row

    def read(self) -> tuple[list[dict], bool]:
        merged = {r.get("report_id"): r for r in self.file.rows()}
        try:
            recs = self.db.select(TABLE, "*")
        except Exception as e:  # noqa: BLE001
            log.warning("report table read failed: %s", type(e).__name__)
            return list(merged.values()), True
        for rec in recs:
            r, mine = from_db(rec), merged.get(rec["report_id"])
            if mine is None or _version(r) >= _version(mine):
                merged[rec["report_id"]] = r
        return list(merged.values()), False

    def rows(self) -> list[dict]:
        return self.read()[0]

    def update(self, report_id: str, fn: Callable[[dict], dict]) -> dict | None:
        with self._update_lock:
            rows, partial = self.read()
            cur = next((r for r in rows if r.get("report_id") == report_id), None)
            if cur is None:
                if partial:  # 표에만 있는 제보일 수 있다. "없음"이라고 답하지 않는다
                    raise ReportStoreUnavailable("report table unreadable")
                return None
            new = fn(dict(cur))
            self._save(new, self.file.put)
            return new
