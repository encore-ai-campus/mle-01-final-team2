"""S-01 `GET /api/meta`(공개): 데이터 기준 시각·버전·면책 문구·출처 이용 조건·구간 코드표."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..core.config import Settings, get_settings
from ..dependencies import data_snapshot, get_eligibility_service, get_notice_service
from ..services.meta import build_meta

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/meta")
def meta(settings: Settings = Depends(get_settings), service=Depends(get_eligibility_service)) -> dict:
    """명세 §2.1 meta와 §3.1 구간 코드표. 로그인 없이 연다. 구간 경계는 API-9 확정 전 임시 기본값."""
    engine = getattr(service, "_engine", None)
    notices = engine.notices if engine is not None else []
    return build_meta(notices, stale_hours=settings.stale_hours, model=settings.llm_model, data_snapshot=data_snapshot())


@router.get("/meta/notice-counts")
def notice_counts(soon_days: int = Query(default=7, ge=0, le=90), service=Depends(get_notice_service)) -> dict:
    """홈 공고 숫자(공개, 2026-12-17 디자인 피드백: 비회원도 공고 수를 본다). 건수만 내고 공고 내용은 내지 않는다.
    open 모집 중 · soon 모집 중이면서 soon_days일 안에 마감 · bizinfo/kstartup 출처별 모집 중 · all 마감 포함 전체."""
    return {"soon_days": soon_days, "counts": service.counts(soon_days)}
