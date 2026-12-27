"""오류 제보 API(EX-03 "오류 제보" 버튼). 임시 기본값 R-1(사용자 결정 2026-11-29, 팀 검토 전): 로컬 jsonl에 저장.

  POST /api/notices/{notice_id}/reports   로그인 사용자가 공고의 조건 해석·원문·판정 오류를 알린다
  GET  /api/admin/reports                 검수자·관리자가 받은 제보를 최근 순으로 본다(종류·상태·공고 필터, 건수, 공고명). 화면 /admin/reports
  PATCH /api/admin/reports/{report_id}    검수자·관리자가 처리 상태를 바꾼다(NEW·IN_REVIEW·RESOLVED·DISMISSED, 메모 300자)

- 내용은 판정·목록과 같은 입력 가드를 거친다(식별 정보·지시 주입은 422). 걸린 내용은 저장하지 않는다.
- 같은 사용자는 10분에 5건까지(메모리, 서버를 다시 켜면 풀림). 한도도 임시 기본값이다.
- 받을 곳·처리 담당·보관 기간은 팀 결정 뒤 `api/repositories/error_reports.py`만 바꾼다.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..core.errors import api_error, guard_text
from ..dependencies import get_audit_log, get_notice_service, get_report_store
from ..dependencies.auth import CurrentUser, get_current_user, require_reviewer
from ..repositories.error_reports import ErrorReportStore
from ..repositories.error_reports_supabase import ReportStoreUnavailable
from ..schemas.admin import (
    ReportCreatedResponse,
    ReportListResponse,
    ReportUpdatedResponse,
)
from ..services.notices import NoticeService

router = APIRouter(tags=["reports"])
log = logging.getLogger("jiwongak.reports")

KINDS = {"REQ_PARSE": "조건 해석이 틀림", "SOURCE_MISSING": "원문에 있는데 빠짐", "VERDICT_WRONG": "판정 결과가 틀림", "OTHER": "기타",
         "AUTO_HANDOFF": "자동 전환(답변 유보·장애)"}  # AUTO_HANDOFF는 서버만 남긴다(api/services/handoff.py). 사용자는 보낼 수 없다
# 처리 상태: 임시 기본값(R-1, 팀 검토 전). 처리 담당·흐름을 팀이 정하면 바꾼다. 어느 상태로든 옮길 수 있다(되돌리기 포함)
STATUSES = {"NEW": "새 제보", "IN_REVIEW": "확인 중", "RESOLVED": "반영함", "DISMISSED": "해당 없음"}
LIMIT, WINDOW = 5, 600
_hits: dict[str, deque[float]] = {}
_lock = threading.Lock()


def _check_rate(who: str, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    with _lock:
        q = _hits.setdefault(who, deque())
        while q and q[0] < now - WINDOW:
            q.popleft()
        if len(q) >= LIMIT:
            raise api_error(429, "RATE_LIMITED", "제보가 짧은 시간에 많이 왔습니다. 몇 분 뒤 다시 보내 주세요.", retry_after_min=WINDOW // 60)
        q.append(now)


def _stored(fn: Callable):
    """남기지 못했으면 성공으로 답하지 않는다(디스크 가득 참·권한, 표까지 실패)."""
    try:
        return fn()
    except (ReportStoreUnavailable, OSError) as e:
        log.error("report store failed: %s", type(e).__name__)
        raise api_error(503, "REPORTS_UNAVAILABLE", "제보 저장소에 닿지 않습니다. 잠시 뒤 다시 시도하세요.") from None


class ReportIn(BaseModel):
    kind: Literal["REQ_PARSE", "SOURCE_MISSING", "VERDICT_WRONG", "OTHER"]
    message: str = Field("", max_length=500)
    evaluation_id: str | None = Field(None, max_length=80)
    reason_codes: list[str] = Field(default_factory=list, max_length=10)


class StatusIn(BaseModel):
    status: Literal["NEW", "IN_REVIEW", "RESOLVED", "DISMISSED"]
    note: str = Field("", max_length=300, description="처리 메모(왜 반영·제외했는지)")


@router.post("/api/notices/{notice_id}/reports", status_code=201, responses={201: {"model": ReportCreatedResponse}})
def create_report(notice_id: str, body: ReportIn, user: CurrentUser = Depends(get_current_user),
                  store: ErrorReportStore = Depends(get_report_store)) -> dict:
    if len(notice_id) > 80:
        raise api_error(422, "INVALID_NOTICE_ID", "공고 ID가 너무 깁니다.")
    message = body.message.strip()
    guard_text(message, user.user_id)
    _check_rate(user.user_id)
    row = _stored(lambda: store.add(notice_id=notice_id, user_id=user.user_id, kind=body.kind, message=message,
                                    evaluation_id=body.evaluation_id, reason_codes=[c[:40] for c in body.reason_codes]))
    return {"report_id": row["report_id"], "created_at": row["created_at"],
            "note": "제보를 받았습니다. 운영자가 확인한 뒤 요건 검수에 반영합니다."}


def _title(notices: NoticeService, nid: str, cache: dict[str, str | None]) -> str | None:
    if nid not in cache:
        try:
            d = notices.get(nid)
            cache[nid] = d.title if d else None
        except Exception:  # 공고 데이터가 없는 환경(시험 등): 제목 없이 ID만
            cache[nid] = None
    return cache[nid]


@router.get("/api/admin/reports", responses={200: {"model": ReportListResponse}})
def list_reports(notice_id: str | None = Query(None, max_length=80), kind: str | None = Query(None, max_length=20),
                 status: str | None = Query(None, max_length=20), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                 user: CurrentUser = Depends(require_reviewer), store: ErrorReportStore = Depends(get_report_store),
                 notices: NoticeService = Depends(get_notice_service)) -> dict:
    rows, partial = _stored(store.read)  # partial: Supabase 표를 못 읽어 서버 파일의 제보만 있다
    rows = [r for r in rows if not notice_id or notice_id in (r.get("notice_id") or "")]
    counts = {k: 0 for k in KINDS}
    for r in rows:
        counts[r.get("kind", "OTHER")] = counts.get(r.get("kind", "OTHER"), 0) + 1
    by_status = {k: 0 for k in STATUSES}
    for r in rows:
        by_status[r.get("status", "NEW")] = by_status.get(r.get("status", "NEW"), 0) + 1
    rows = [r for r in rows if (not kind or r.get("kind") == kind) and (not status or r.get("status", "NEW") == status)]
    rows.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    cache: dict[str, str | None] = {}
    # 보낸 사람은 관리자만 본다. 검수에는 필요하지 않다
    items = [{**r, "notice_title": _title(notices, r.get("notice_id", ""), cache), **({} if user.role == "admin" else {"user_id": None})}
             for r in rows[offset:offset + limit]]
    return {"total": len(rows), "counts": counts, "status_counts": by_status, "kinds": KINDS, "statuses": STATUSES, "items": items,
            "partial": partial}


@router.patch("/api/admin/reports/{report_id}", responses={200: {"model": ReportUpdatedResponse}})
def update_report(report_id: str, body: StatusIn, user: CurrentUser = Depends(require_reviewer),
                  store: ErrorReportStore = Depends(get_report_store), audit=Depends(get_audit_log)) -> dict:
    note = body.note.strip()
    guard_text(note, user.user_id)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def change(r: dict) -> dict:
        hist = list(r.get("history", []))[-19:] + [{"from": r.get("status", "NEW"), "to": body.status, "by": user.user_id, "at": now}]
        return {**r, "status": body.status, "admin_note": note, "handled_by": user.user_id, "handled_at": now, "history": hist}

    row = _stored(lambda: store.update(report_id, change))
    if row is None:
        raise api_error(404, "NOT_FOUND", "없는 제보입니다.", report_id=report_id)
    audit.record(user.user_id, "report.update", "report", report_id)
    return {"report": row if user.role == "admin" else {**row, "user_id": None}}
