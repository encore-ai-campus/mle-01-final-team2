"""오류 제보를 서버 파일과 Supabase `error_reports` 표에 함께 둔다(`REPORT_STORE=supabase`, 팀 검토 전).

- 파일(`error_reports.py`)에 먼저 쓰고 표에 복사한다. 표가 아직 없거나 Supabase가 죽어도 제보는 지금처럼 파일에 남는다.
- 표에 못 넣은 행은 다음에 표 쓰기가 되거나 서버가 다시 뜰 때(`sync`) 올린다. 예전 파일의 제보도 이때 올라간다.
  `report_id`가 기본 키라 결과를 모르는 쓰기를 다시 보내도 두 건이 되지 않는다.
- 표 쓰기는 한 번에 하나만 한다(`_table_lock`). 보낼 내용은 잠금을 잡은 뒤 파일에서 다시 읽으므로 늦게 끝난 옛 쓰기가 표를 되돌리지 않는다.
  다른 쓰기가 도는 중이면 기다리지 않고 표시(`_dirty`)만 남긴다. 돌던 쪽이 끝내기 전에 이어서 올린다.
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
ORDER = "report_id.asc"  # 1,000건을 넘으면 나눠 읽는다. 순서가 고정돼야 페이지 사이에서 빠지거나 겹치지 않는다
DIRECT_WAIT_S = 10  # 파일에 못 쓴 제보를 표에 바로 넣을 때 앞선 표 쓰기를 기다리는 한도(초)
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
        self._mark = threading.Lock()  # 아래 두 표시용. 네트워크 호출 동안 쥐지 않는다
        self._pending = True  # 표에 없는 파일 행이 있을 수 있다(처음에는 모른다). 전체를 맞춘다
        self._dirty: set[str] = set()  # 파일에 방금 쓴 제보. 이것만 올린다
        self._table_lock = threading.Lock()  # 표 쓰기 한 번에 하나
        self._update_lock = threading.Lock()  # 파일 행을 읽고 고쳐 쓰는 동안만. 네트워크 호출 동안 쥐지 않는다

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

    def _push(self) -> bool:
        """표시된 제보를 파일의 지금 내용으로 올린다. `_table_lock`을 쥐고 부른다."""
        with self._mark:
            full, ids = self._pending, self._dirty
            self._pending, self._dirty = False, set()
        try:
            if full:
                have = {r["report_id"]: r for r in self.db.select(TABLE, "*", order=ORDER)}
                rows = [r for r in self.file.rows()
                        if r.get("report_id") and (r["report_id"] not in have or _version(r) > _version(have[r["report_id"]]))]
            else:
                rows = [r for r in self.file.rows() if r.get("report_id") in ids]
            done = all([self._upsert(part) for part in chunks([to_db(r) for r in rows], BATCH)])
        except Exception as e:  # noqa: BLE001 — 표 문제로 제보를 막지 않는다
            log.warning("report copy failed: %s", type(e).__name__)
            done = False
        if not done:
            with self._mark:
                self._pending = True
        return done

    def _drain(self) -> None:
        """올릴 것이 없을 때까지 올린다. 다른 쓰기가 도는 중이면 맡기고 바로 돌아간다. 실패하면 멈추고 다음 기회에 다시 한다."""
        while (self._pending or self._dirty) and self._table_lock.acquire(blocking=False):
            try:
                done = self._push()
            finally:
                self._table_lock.release()  # 놓은 뒤 표시를 다시 본다(놓기 직전에 맡긴 것을 빠뜨리지 않게)
            if not done:
                return

    def sync(self) -> bool:
        """표에 없거나 파일이 더 새로운 제보를 올린다. 남은 것이 있으면 False이고 다음에 다시 한다."""
        with self._mark:
            self._pending = True
        self._drain()
        return not self._pending

    def _direct(self, row: dict) -> bool:
        """파일에 못 쓴 제보를 표에 바로 넣는다."""
        if not self._table_lock.acquire(timeout=DIRECT_WAIT_S):
            return False
        try:
            return self._upsert([to_db(row)])
        except Exception as e:  # noqa: BLE001
            log.warning("report direct write failed: %s", type(e).__name__)
            return False
        finally:
            self._table_lock.release()

    def _save(self, row: dict, to_file: Callable[[dict], None]) -> bool:
        """파일에 쓰고 True. 파일이 안 되면 표에 바로 쓰고 False. 둘 다 안 되면 예외."""
        try:
            to_file(row)
        except OSError as e:  # 디스크 가득 참·권한
            log.error("report file write failed: %s", type(e).__name__)
            if not self._direct(row):
                raise ReportStoreUnavailable("report not stored") from None
            return False
        with self._mark:
            self._dirty.add(row["report_id"])
        return True

    # ---------- 라우터가 쓰는 모양(ErrorReportStore와 같다) ----------
    def add(self, **fields) -> dict:
        row = new_row(**fields)
        if self._save(row, self.file.append):
            self._drain()
        return row

    def _table_rows(self) -> list[dict] | None:
        try:
            return [from_db(r) for r in self.db.select(TABLE, "*", order=ORDER)]
        except Exception as e:  # noqa: BLE001
            log.warning("report table read failed: %s", type(e).__name__)
            return None

    def _merge(self, table: list[dict] | None) -> dict[str, dict]:
        merged = {r.get("report_id"): r for r in self.file.rows()}
        for r in table or []:
            mine = merged.get(r["report_id"])
            if mine is None or _version(r) >= _version(mine):
                merged[r["report_id"]] = r
        return merged

    def read(self) -> tuple[list[dict], bool]:
        table = self._table_rows()
        return list(self._merge(table).values()), table is None

    def rows(self) -> list[dict]:
        return self.read()[0]

    def update(self, report_id: str, fn: Callable[[dict], dict]) -> dict | None:
        table = self._table_rows()
        with self._update_lock:  # 파일은 여기서 다시 읽는다. 표를 읽는 사이 이 서버가 바꾼 내용도 들어온다
            cur = self._merge(table).get(report_id)
            if cur is None:
                if table is None:  # 표에만 있는 제보일 수 있다. "없음"이라고 답하지 않는다
                    raise ReportStoreUnavailable("report table unreadable")
                return None
            new = fn(dict(cur))
            in_file = self._save(new, self.file.put)
        if in_file:
            self._drain()
        return new
