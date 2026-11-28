"""공고 API(명세 §4, 화면 SCR-01·SCR-02). N-01·N-02·N-03 구현(api/services/notices.py, N-03은 evaluation_id 캐시).

데이터: 정리층 `data/cleaned/`(공고 5,116건)·공통 v1. 엔진은 `tools/graphrag/engine.py`의 `Engine().notices`를 그대로 쓸 수 있다.
나중에는 Supabase(원문·검색)로 옮긴다(명세 §11, API-4).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..core.errors import api_error, guard_text
from ..dependencies import get_eligibility_service, get_notice_service, get_response_meta
from ..dependencies.auth import CurrentUser, get_current_user
from ..schemas.common import ResponseMeta
from ..schemas.notices import NoticeDetail, NoticeListResponse
from ..services.eligibility import EligibilityService
from ..services.notices import NoticeService

router = APIRouter(prefix="/api", tags=["notices"])


@router.get("/notices", response_model=NoticeListResponse)
def list_notices(q: str | None = Query(default=None, max_length=100), source: str | None = Query(default=None, max_length=20),
                 include_closed: bool = False, page: int = Query(default=1, ge=1), size: int = Query(default=20, ge=1, le=100),
                 user: CurrentUser = Depends(get_current_user),
                 service: NoticeService = Depends(get_notice_service), meta: ResponseMeta = Depends(get_response_meta)) -> NoticeListResponse:
    """N-01 공고 목록·검색. 판정은 하지 않는다(판정은 E-01). 페이지는 page/size."""
    guard_text(q, user.user_id)
    return service.list(q, source, include_closed, page, size).model_copy(update={"meta": meta})


@router.get("/notices/{notice_id}", response_model=NoticeDetail)
def get_notice(notice_id: str, user: CurrentUser = Depends(get_current_user),
               service: NoticeService = Depends(get_notice_service), meta: ResponseMeta = Depends(get_response_meta)) -> NoticeDetail:
    """N-02 공고 상세·원문 구역·첨부 상태. 없으면 404 NOT_FOUND."""
    detail = service.get(notice_id)
    if detail is None:
        raise api_error(404, "NOT_FOUND", "공고를 찾을 수 없습니다.", notice_id=notice_id)
    return detail.model_copy(update={"meta": meta})


@router.get("/notices/{notice_id}/spans")
def get_notice_spans(notice_id: str, evaluation_id: str = Query(max_length=80), user: CurrentUser = Depends(get_current_user),
                     service: NoticeService = Depends(get_notice_service),
                     elig: EligibilityService = Depends(get_eligibility_service)) -> dict:
    """N-03 판정에 쓴 원문 위치. evaluation_id의 조건 근거 문구가 원문 구역에 글자 그대로 있을 때만 위치를 준다.
    구조화 필드 값(예: supt_regin=경기)처럼 원문에 없는 근거는 found=false로 돌려준다."""
    from ..schemas.eligibility import ApplicantProfile
    from ..services.evaluations import get_cache

    ev = get_cache().get(evaluation_id)
    if ev is None:
        raise api_error(410, "EVALUATION_EXPIRED", "판정 기록이 만료되었습니다. 조건과 함께 다시 판정해 주세요.", evaluation_id=evaluation_id)
    detail = service.get(notice_id)
    if detail is None:
        raise api_error(404, "NOT_FOUND", "공고를 찾을 수 없습니다.", notice_id=notice_id)
    result = elig.judge_notice(notice_id, ApplicantProfile(**ev.profile)).results[0]
    spans = []
    for c in result.conditions:
        text = (c.evidence or "").strip()
        hit = next(((s, s.text.find(text)) for s in detail.sections if len(text) >= 4 and s.text.find(text) >= 0), None)
        spans.append({"cond_id": c.cond_id, "text": text, "found": hit is not None,
                      **({"chunk_id": hit[0].chunk_id, "section": hit[0].section, "start": hit[1], "end": hit[1] + len(text)}
                         if hit else {})})
    return {"notice_id": notice_id, "evaluation_id": evaluation_id, "spans": spans}
