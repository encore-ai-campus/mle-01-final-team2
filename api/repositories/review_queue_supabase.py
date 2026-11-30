"""요건 검수 큐를 Supabase `review_queue` 표에 둔다(Q-1 ②, 2026-11-30 사용자 결정·팀 검토 전).

로컬 파일 저장소(`review_queue.py`)와 같은 모양(available·rows·get·update·export_rows·service_dir)이라 라우터는 그대로다.
- 표 열: 조회·필터에 쓰는 값(상태·우선순위·출처·원문·조건). 화면용 공고 정보는 `notice_meta`, 나머지(구역·사전 채움 후보 등)는 `payload`.
- `reviewer` 열은 auth.users uuid만 받는다. uuid가 아니면(개발용 이름 등) `payload.reviewer_label`에 남긴다.
- 목록은 요약 열만 읽어 메모리에 둔다(4,752행·약 3MB). 쓰기 때 그 행만 고치고, TTL이 지나면 다시 읽는다(다른 서버·도구가 바꿨을 때).
- 한 공고는 `notice_id`(요건 단위 req_id는 아직 안 씀)로 찾는다. 같은 공고 동시 저장은 나중 저장이 이긴다(파일 저장소와 같음).
"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .supabase_rest import SupabaseRest

TABLE = "review_queue"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
# 표 열로 옮기는 행 키(나머지는 notice_meta·payload)
COLUMNS = ("notice_id", "schema_version", "source_system", "source_field", "source_text", "source_hash", "gold_conditions",
           "missed_condition_candidates", "gold_logic_roots", "whole_notice_conditions_complete", "priority_rank", "priority_reasons",
           "review_status", "adjudication_status", "reviewed_at", "review_comment", "stale_source")
META = ("title", "detail_url", "is_open", "deadline", "record_type", "dataset_split")
SUMMARY = ("notice_id,source_system,notice_meta,priority_rank,priority_reasons,review_status,adjudication_status,reviewer,"
           "reviewed_at,stale_source,gold_conditions,payload->reviewer_label")


def to_db(row: dict) -> dict:
    """큐 행(파일 모양) → 표 행."""
    out = {k: row.get(k) for k in COLUMNS}
    out["gold_conditions"] = out["gold_conditions"] or []
    out["missed_condition_candidates"] = out["missed_condition_candidates"] or []
    out["gold_logic_roots"] = out["gold_logic_roots"] or []
    out["whole_notice_conditions_complete"] = bool(out["whole_notice_conditions_complete"])
    out["stale_source"] = bool(out["stale_source"])
    out["review_comment"] = out["review_comment"] or ""
    out["review_status"] = out["review_status"] or "UNREVIEWED"
    out["adjudication_status"] = out["adjudication_status"] or "PENDING"
    meta = {k: row.get(k) for k in META}
    meta["n_prefill"] = len(row.get("prefill_candidates") or [])
    out["notice_meta"] = meta
    rest = {k: v for k, v in row.items() if k not in COLUMNS and k not in META and k not in ("reviewer", "updated_at", "created_at")}
    reviewer = row.get("reviewer")
    if reviewer and UUID.match(str(reviewer)):
        out["reviewer"] = str(reviewer)
    else:
        out["reviewer"] = None
        if reviewer:
            rest["reviewer_label"] = str(reviewer)
    out["payload"] = rest
    return out


def from_db(rec: dict) -> dict:
    """표 행 → 큐 행(파일 모양). 표에 없는 키는 그대로 둔다."""
    payload = dict(rec.get("payload") or {})
    label = payload.pop("reviewer_label", None) or rec.get("reviewer_label")
    row = {**payload, **{k: v for k, v in (rec.get("notice_meta") or {}).items()}}
    for k in COLUMNS:
        if k in rec:
            row[k] = rec[k]
    row["reviewer"] = rec.get("reviewer") or label
    if "updated_at" in rec:
        row["updated_at"] = rec["updated_at"]
    return row


class SupabaseReviewQueueStore:
    def __init__(self, db: SupabaseRest, service_dir: Path, ttl_s: float = 60, clock: Callable[[], float] = time.monotonic):
        self.db, self.service_dir, self.ttl_s, self._clock = db, service_dir, ttl_s, clock
        self._lock = threading.Lock()
        self._rows: list[dict] | None = None
        self._loaded_at = 0.0

    def _summaries(self) -> list[dict]:
        if self._rows is None or self._clock() - self._loaded_at > self.ttl_s:
            recs = self.db.select(TABLE, SUMMARY, order="priority_rank.asc.nullslast,notice_id.asc")
            self._rows = [from_db(r) for r in recs]
            self._loaded_at = self._clock()
        return self._rows

    def available(self) -> bool:
        try:
            with self._lock:
                return bool(self._summaries())
        except Exception:  # noqa: BLE001 — 표가 없거나 접속 실패면 "큐 없음"(503)으로 보인다
            return False

    def rows(self) -> list[dict]:
        with self._lock:
            return list(self._summaries())

    def get(self, notice_id: str) -> dict | None:
        recs = self.db.select(TABLE, "*", filters={"notice_id": f"eq.{notice_id}"}, limit=1)
        return from_db(recs[0]) if recs else None

    def update(self, notice_id: str, fn: Callable[[dict], dict]) -> dict | None:
        """행 하나를 fn으로 바꿔 저장한다. 없으면 None."""
        with self._lock:
            cur = self.get(notice_id)
            if cur is None:
                return None
            new = fn(dict(cur))
            vals = to_db(new)
            vals.pop("notice_id")
            saved = self.db.update(TABLE, {"notice_id": f"eq.{notice_id}"}, vals)
            out = from_db(saved[0]) if saved else new
            if self._rows is not None:
                for i, r in enumerate(self._rows):
                    if r["notice_id"] == notice_id:
                        self._rows[i] = out
                        break
            return out

    def export_rows(self) -> list[dict]:
        """판정 반영(ingest)용: 검수 완료 행 전체."""
        return [from_db(r) for r in self.db.select(TABLE, "*", filters={"review_status": "eq.VERIFIED"})]
