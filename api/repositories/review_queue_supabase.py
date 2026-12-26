"""요건 검수 큐를 Supabase `review_queue` 표에 둔다(Q-1 ②, 2026-11-30 사용자 결정·팀 검토 전).

로컬 파일 저장소(`review_queue.py`)와 같은 모양(available·rows·get·update·export_rows·service_dir)이라 라우터는 그대로다.
- 표 열: 조회·필터에 쓰는 값(상태·우선순위·출처·원문·조건). 화면용 공고 정보는 `notice_meta`, 나머지(구역·사전 채움 후보 등)는 `payload`.
- `reviewer` 열은 auth.users uuid만 받는다. uuid가 아니면(개발용 이름 등) `payload.reviewer_label`에 남긴다.
- 목록은 요약 열만 읽어 메모리에 둔다(4,752행·약 3MB). 쓰기 때 그 행만 고치고, TTL이 지나면 다시 읽는다(다른 서버·도구가 바꿨을 때).
- 목록 잠금(`_lock`)은 저장(update)의 네트워크 호출 동안 쥐지 않는다. 저장 하나가 멈춰도 목록·상세·운영 현황은 돈다(2026-12-22).
  같은 공고의 저장끼리는 공고별 잠금으로 차례를 지킨다(읽고 고쳐 쓰는 사이에 끼어들지 않게).
- 첫 읽기가 실패하면 RETRY_S 동안 다시 부르지 않고 같은 오류를 준다(요청마다 시간 초과를 차례로 기다리지 않게).
- 한 공고는 `notice_id`(요건 단위 req_id는 아직 안 씀)로 찾는다. 같은 공고 동시 저장은 나중 저장이 이긴다(파일 저장소와 같음).
"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .supabase_rest import SupabaseError, SupabaseRest

TABLE = "review_queue"
RETRY_S = 5  # 첫 읽기 실패 뒤 다시 부르기까지(초)
WRITE_LOCKS = 64  # 공고별 저장 잠금 수. 다른 공고가 같은 잠금에 걸리면 기다릴 뿐 결과는 같다
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
# 표 열로 옮기는 행 키(나머지는 notice_meta·payload)
COLUMNS = ("notice_id", "schema_version", "source_system", "source_field", "source_text", "source_hash", "gold_conditions",
           "missed_condition_candidates", "gold_logic_roots", "whole_notice_conditions_complete", "priority_rank", "priority_reasons",
           "review_status", "adjudication_status", "reviewed_at", "review_comment", "stale_source")
META = ("title", "detail_url", "is_open", "deadline", "record_type", "dataset_split")
SUMMARY = ("notice_id,source_system,notice_meta,priority_rank,priority_reasons,review_status,adjudication_status,reviewer,"
           "reviewed_at,stale_source,gold_conditions,payload->reviewer_label,payload->auto_review")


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
    # sync_sha는 동기화 도구의 표시다. 여기서 빼 두면 사람이 저장할 때 사라져 다음 동기화가 그 행을 다시 맞춘다
    row = {**payload, **{k: v for k, v in (rec.get("notice_meta") or {}).items() if k != "sync_sha"}}
    for k in COLUMNS:
        if k in rec:
            row[k] = rec[k]
    row["reviewer"] = rec.get("reviewer") or label
    if rec.get("auto_review") is not None:  # 요약 조회(payload->auto_review)
        row["auto_review"] = rec["auto_review"]
    if "updated_at" in rec:
        row["updated_at"] = rec["updated_at"]
    return row


class SupabaseReviewQueueStore:
    def __init__(self, db: SupabaseRest, service_dir: Path, ttl_s: float = 60, clock: Callable[[], float] = time.monotonic):
        self.db, self.service_dir, self.ttl_s, self._clock = db, service_dir, ttl_s, clock
        self._lock = threading.Lock()  # 캐시 전용
        self._write_locks = [threading.Lock() for _ in range(WRITE_LOCKS)]
        self.last_error: SupabaseError | None = None  # 마지막 첫 읽기 실패(성공하면 None)
        self._failed_at = 0.0
        self._rows: list[dict] | None = None
        self._loaded_at = 0.0
        self._gen = 0  # update()마다 오른다. 새로 읽는 사이 고친 행이 옛 값으로 덮이지 않게 한다
        self._refreshing = False
        self._spawn: Callable[[Callable[[], None]], object] = lambda fn: threading.Thread(target=fn, name="review-refresh", daemon=True).start()

    def _fetch(self) -> list[dict]:
        recs = self.db.select(TABLE, SUMMARY, order="priority_rank.asc.nullslast,notice_id.asc")
        return [from_db(r) for r in recs]

    def _summaries(self) -> list[dict]:
        """요약 행(5천여 행, 읽는 데 1초 안팎). 처음에만 기다리고, TTL이 지나면 옛 값을 바로 주고 뒤에서 새로 읽는다. 잠금 안에서 부른다."""
        if self._rows is None:
            if self.last_error is not None and self._clock() - self._failed_at < RETRY_S:
                raise self.last_error
            try:
                self._rows, self._loaded_at = self._fetch(), self._clock()
            except SupabaseError as e:
                self.last_error, self._failed_at = e, self._clock()
                raise
            self.last_error = None
        elif self._clock() - self._loaded_at > self.ttl_s and not self._refreshing:
            self._refreshing = True
            gen = self._gen  # 예약한 때의 세대. 그 뒤 update()가 있었으면 읽은 값을 버린다
            self._spawn(lambda: self._refresh(gen))
        return self._rows

    def _refresh(self, gen: int) -> None:
        try:
            rows = self._fetch()
        except Exception:  # noqa: BLE001 — 실패하면 옛 값을 두고 다음 요청 때 다시 시도한다
            rows = None
        with self._lock:
            self._refreshing = False
            if rows is not None and gen == self._gen:
                self._rows, self._loaded_at = rows, self._clock()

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
        """행 하나를 fn으로 바꿔 저장한다. 없으면 None. 저장됐는지 모르는 실패면 목록 캐시를 다음 요청 때 새로 읽게 한다."""
        with self._write_locks[hash(notice_id) % WRITE_LOCKS]:
            cur = self.get(notice_id)
            if cur is None:
                return None
            new = fn(dict(cur))
            vals = to_db(new)
            vals.pop("notice_id")
            try:
                saved = self.db.update(TABLE, {"notice_id": f"eq.{notice_id}"}, vals)
            except SupabaseError as e:
                if e.uncertain:
                    with self._lock:
                        self._gen += 1
                        self._loaded_at = float("-inf")
                raise
            out = from_db(saved[0]) if saved else new
            with self._lock:
                self._gen += 1
                for i, r in enumerate(self._rows or []):
                    if r["notice_id"] == notice_id:
                        self._rows[i] = out
                        break
            return out

    def export_rows(self) -> list[dict]:
        """판정 반영(ingest)용: 검수 완료 행 전체."""
        return [from_db(r) for r in self.db.select(TABLE, "*", filters={"review_status": "eq.VERIFIED"}, order="notice_id.asc")]
