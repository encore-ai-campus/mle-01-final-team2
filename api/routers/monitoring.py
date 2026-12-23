"""관리자 모니터링(화면 /admin/monitoring). 관리자만 쓴다(`require_admin`). `/metrics` 토큰 없이 같은 프로세스 지표를 요약해 준다."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..core.config import Settings, get_settings
from ..dependencies.auth import CurrentUser, require_admin
from ..schemas.admin import MonitoringResponse
from ..services import monitoring

router = APIRouter(prefix="/api/admin", tags=["admin"])


def llm_router_or_none():
    """이미 만든(또는 만들 수 있는) 모델 라우터. 설정 문제로 실패하면 None(요약 화면은 그대로 뜬다)."""
    from ..dependencies import get_llm_router

    try:
        return get_llm_router()
    except Exception:  # noqa: BLE001
        return None


@router.get("/monitoring", responses={200: {"model": MonitoringResponse}})
def admin_monitoring(request: Request, user: CurrentUser = Depends(require_admin), settings: Settings = Depends(get_settings),
                     llm=Depends(llm_router_or_none)) -> dict:
    """요청 수·오류율·라우트별 지연(p50·p95)·판정 수·데이터 신선도·LLM 차단기·Grafana 링크. 값은 프로세스 시작 뒤 누적."""
    metrics = getattr(request.app.state, "metrics", None)
    if metrics is None:
        from ..core.errors import api_error

        raise api_error(503, "METRICS_UNAVAILABLE", "지표 수집기가 켜져 있지 않습니다.")
    return monitoring.summarize(metrics.registry, stale_hours=settings.stale_hours, llm=monitoring.llm_summary(llm),
                                grafana=monitoring.grafana_links())
