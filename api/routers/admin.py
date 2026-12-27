"""운영자 API(명세 §9, 화면 SCR-06). 관리자만 쓴다(`require_admin`). M-01·M-03(EXTRACT 단계)·M-06(감사 로그) 구현."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..core.config import Settings, get_settings
from ..core.errors import api_error, not_implemented
from ..dependencies import cleaned_raw, data_snapshot, get_audit_log, get_eligibility_service, get_review_store
from ..dependencies.auth import CurrentUser, require_admin
from ..schemas.admin import AdminStatusResponse, AuditLogResponse, ReprocessJobResponse

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/status", responses={200: {"model": AdminStatusResponse}})
def admin_status(user: CurrentUser = Depends(require_admin), settings: Settings = Depends(get_settings),
                 service=Depends(get_eligibility_service), store=Depends(get_review_store)) -> dict:
    """M-01 운영 현황·수집 상태: 출처별 마지막 수집 시각·건수, 검수·재처리 대기열, 기간 상태. 없는 파일 항목은 null."""
    from tools.graphrag import cleaned

    from ..services.admin_status import _read_json, build_status, extraction_failures

    engine = getattr(service, "_engine", None)
    notices = engine.notices if engine is not None else []
    snap = data_snapshot()
    report = _read_json(cleaned.CLEANED / snap / "cleaning_report.json") if snap else None
    return build_status(notices, queue_rows=store.rows() if store.available() else None, raw=cleaned_raw(), cleaning_report=report,
                        extraction=extraction_failures(cleaned.REPO / "data" / "bizinfo" / "extracted"),
                        stale_hours=settings.stale_hours, runs=ingest_runs(settings))


_RUNS: dict = {"cache": None}


def ingest_runs(settings: Settings, ttl_s: float = 60) -> dict | None:
    """Supabase `ingest_runs`의 출처별 마지막 실행. 설정이 없거나 실패하면 None.

    1분이 지나면 옛 값을 바로 주고 뒤에서 새로 읽는다(api/core/stale.py). 요청 안에서 Supabase를 기다리면 0.5초쯤 걸렸다."""
    if not (settings.supabase_url and settings.supabase_secret_key):
        return None
    if _RUNS["cache"] is None:
        from ..core.stale import StaleCache
        from ..repositories.supabase_rest import SupabaseRest
        from ..services.admin_status import latest_runs

        db = SupabaseRest(settings.supabase_url, settings.supabase_secret_key.get_secret_value(), timeout=5)
        _RUNS["cache"] = StaleCache(lambda: latest_runs(db), ttl_s)
    try:
        return _RUNS["cache"].get()
    except Exception:  # noqa: BLE001 — 첫 읽기 실패는 캐시하지 않고 다음 요청 때 다시 읽는다
        return None


class ReprocessRequest(BaseModel):
    stage: Literal["FETCH", "EXTRACT", "NORMALIZE"]
    run_id: str | None = Field(None, max_length=100, pattern=r"^[0-9A-Za-z_\-]+$")
    notice_ids: list[str] | None = Field(None, max_length=500)


@lru_cache
def get_reprocess_jobs():
    from tools.graphrag import cleaned

    from ..services.reprocess import ReprocessJobs

    return ReprocessJobs(cleaned.REPO / "data" / "reviews" / "jobs" / "reprocess.jsonl")


def _extracted_root():
    from tools.graphrag import cleaned

    return cleaned.REPO / "data" / "bizinfo" / "extracted"


@router.post("/reprocess", status_code=202, responses={202: {"model": ReprocessJobResponse}})
def admin_reprocess(body: ReprocessRequest, user: CurrentUser = Depends(require_admin), jobs=Depends(get_reprocess_jobs),
                    audit=Depends(get_audit_log)) -> dict:
    """M-03 실패 건 재처리. `{stage, run_id 또는 notice_ids}` → 202 `{job_id}`. 실패 건만 대상으로 잡는다.

    EXTRACT: 첨부 추출 보고서에서 OK가 아닌 파일. 처리는 수집 PC의 `tools/run_reprocess_jobs.py`가 한다(서버에는 원본·추출 도구가 없다).
    FETCH·NORMALIZE는 아직 501. 같은 단계가 대기·진행 중이면 409 CONFLICT, 실패 건이 없으면 422 NOTHING_TO_REPROCESS.
    """
    from ..services.reprocess import SUPPORTED, failed_extractions, public

    if body.run_id and body.notice_ids:
        raise api_error(422, "INVALID_INPUT", "run_id와 notice_ids 중 하나만 주세요.")
    if body.stage not in SUPPORTED:
        raise not_implemented("M-03", f"{body.stage} 재처리는 수집·정규화 파이프라인을 작업기로 묶은 뒤 연다(지금은 EXTRACT만)")
    targets = failed_extractions(_extracted_root(), body.run_id, body.notice_ids)
    if not targets:
        raise api_error(422, "NOTHING_TO_REPROCESS", "다시 처리할 실패 건이 없습니다.")
    job = jobs.create(body.stage, targets, run_id=body.run_id, notice_ids=body.notice_ids, requested_by=user.user_id)
    if job is None:
        active = jobs.active(body.stage)
        raise api_error(409, "CONFLICT", "같은 단계의 재처리가 이미 대기·진행 중입니다.", job_id=active["job_id"] if active else None)
    audit.record(user.user_id, "reprocess.create", "job", job["job_id"])
    return public(job)


@router.get("/reprocess/{job_id}", responses={200: {"model": ReprocessJobResponse}})
def admin_reprocess_status(job_id: str, user: CurrentUser = Depends(require_admin), jobs=Depends(get_reprocess_jobs)) -> dict:
    """M-03 재처리 작업 상태(QUEUED → RUNNING → DONE·FAILED)와 결과 개수."""
    from ..services.reprocess import public

    job = jobs.get(job_id)
    if job is None:
        raise api_error(404, "NOT_FOUND", "재처리 작업을 찾지 못했습니다.")
    return public(job)


KST = timezone(timedelta(hours=9))


@router.get("/audit-logs", responses={200: {"model": AuditLogResponse}})
def audit_logs(date_from: date | None = Query(None, alias="from", description="이 날부터(한국 날짜)"),
               date_to: date | None = Query(None, alias="to", description="이 날까지(한국 날짜, 그날 포함)"),
               action: str | None = Query(None, max_length=40), allowed: bool | None = Query(None, description="true 허용, false 거절"),
               actor: UUID | None = Query(None, description="사용자 ID"), offset: int = Query(0, ge=0, le=100_000), limit: int = Query(50, ge=1, le=100),
               user: CurrentUser = Depends(require_admin), audit=Depends(get_audit_log)) -> dict:
    """M-06 감사 로그. 관리자만 본다. 최근 순. 사용자 ID·행동·대상 ID만 있고 이메일이나 내용은 없다."""
    from ..services.audit import ACTIONS

    if date_from and date_to and date_from > date_to:
        raise api_error(422, "INVALID_INPUT", "시작 날짜가 끝 날짜보다 늦습니다.")

    def midnight(d: date | None, plus: int = 0) -> datetime | None:
        return None if d is None else datetime(d.year, d.month, d.day, tzinfo=KST) + timedelta(days=plus)

    try:
        since, until = midnight(date_from), midnight(date_to, 1)
    except OverflowError:
        raise api_error(422, "INVALID_INPUT", "날짜를 확인하세요.") from None
    items, total = audit.store.page(since=since, until=until, action=action or None, allowed=allowed, actor=str(actor) if actor else None,
                                    offset=offset, limit=limit)
    return {"total": total, "items": items, "actions": ACTIONS, "persistent": audit.store.persistent}
