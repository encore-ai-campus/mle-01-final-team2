"""정정 공고 비교 API(요구 FR-N11, 명세 M-05). 검수자와 관리자가 쓴다. 읽기만 한다.

  GET /api/admin/changes                 내용이 바뀐 공고 목록. 이전 판이 있는지 함께 보인다
  GET /api/admin/changes/{notice_id}     이전 판과 새 판의 항목·조건·원문 비교, 대표 프로필의 판정 비교
"""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Depends, Query

from ..core.errors import api_error
from ..dependencies import cleaned_raw, get_eligibility_service, get_review_store
from ..dependencies.auth import CurrentUser, require_reviewer
from ..schemas.admin import NoticeChangeDetail, NoticeChangeListResponse
from ..services import notice_changes as svc

router = APIRouter(prefix="/api/admin/changes", tags=["admin"])
log = logging.getLogger("jiwongak.changes")


@lru_cache
def get_change_store() -> svc.ChangeStore:
    return svc.ChangeStore()


def _queue(read):
    """(검수 큐에서 읽은 값, 읽지 못했나). 큐가 없거나 닿지 않아도 저장된 이전 판은 보인다."""
    try:
        return read(), False
    except Exception as e:  # noqa: BLE001
        log.warning("review queue unavailable: %s", type(e).__name__)
        return None, True


@router.get("", responses={200: {"model": NoticeChangeListResponse}})
def list_changes(state: Literal["STORED", "REVIEW_ONLY", "NONE"] | None = Query(None, description="이전 판이 있는지"),
                 source: str | None = Query(None, max_length=20), open_only: bool = Query(False), q: str | None = Query(None, max_length=100),
                 offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), user: CurrentUser = Depends(require_reviewer),
                 store: svc.ChangeStore = Depends(get_change_store), service=Depends(get_eligibility_service),
                 raw: dict = Depends(cleaned_raw), queue=Depends(get_review_store)) -> dict:
    engine = getattr(service, "_engine", None)
    rows, partial = _queue(lambda: queue.rows() if queue.available() else [])
    open_ids = {n["notice_id"] for n in engine.notices if engine.is_open(n)} if engine is not None else set()
    items = svc.listing(store, rows or [], raw, open_ids)
    word = (q or "").strip().lower()
    items = [x for x in items if (not source or x["source_system"] == source) and (not open_only or x["is_open"])
             and (not word or word in (x["title"] or "").lower() or word in x["notice_id"].lower())]
    counts = {k: sum(1 for x in items if x["state"] == k) for k in svc.STATES}
    items = [x for x in items if not state or x["state"] == state]
    return {"total": len(items), "counts": counts, "states": svc.STATES, "items": items[offset:offset + limit], "partial": partial}


@router.get("/{notice_id}", responses={200: {"model": NoticeChangeDetail}})
def compare_change(notice_id: str, version: str | None = Query(None, max_length=60, description="비교할 이전 판. 없으면 가장 최근 판"),
                   user: CurrentUser = Depends(require_reviewer), store: svc.ChangeStore = Depends(get_change_store),
                   service=Depends(get_eligibility_service), raw: dict = Depends(cleaned_raw), queue=Depends(get_review_store)) -> dict:
    row, _ = _queue(lambda: queue.get(notice_id) if queue.available() else None)
    out = svc.compare(getattr(service, "_engine", None), store, notice_id, row, raw.get(notice_id), version)
    if out is None:
        raise api_error(404, "NOT_FOUND", "공고나 이전 판을 찾지 못했습니다.")
    return out
