"""앱 생성. 실행: uvicorn api.main:app --reload (저장소 루트에서)

엔드포인트 현황은 docs/GUIDE_개발시작_v0.1.md "기능별 시작점"에 있다. 뼈대만 있는 엔드포인트는 501 NOT_IMPLEMENTED를 낸다.
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .core.config import get_settings
from .routers import account, admin, alerts, chat, chat_threads, eligibility, graph, health, me, meta, monitoring, notices, reports, reviews, unsubscribe


def _log_deploy_problems(settings) -> None:
    """배포 설정 문제를 시작할 때 알린다(값은 남기지 않는다). 점검 내용은 api/core/deploy_check.py."""
    import logging

    from .core.deploy_check import problems

    log = logging.getLogger("jiwongak.deploy")
    for level, msg in problems(settings):
        (log.error if level == "ERROR" else log.warning)("deploy check: %s", msg)


def _loaded_engine():
    """이미 올라온 엔진만 돌려준다(지표를 긁는다고 엔진을 새로 올리지 않는다)."""
    from .dependencies import get_eligibility_service

    if not get_eligibility_service.cache_info().currsize:
        return None
    return getattr(get_eligibility_service(), "_engine", None)


def create_app() -> FastAPI:
    from .core.metrics import DataCollector, Metrics, install
    from .dependencies import data_snapshot
    from .services.meta import data_as_of

    settings = get_settings()
    _log_deploy_problems(settings)
    # API 문서(/docs·/redoc·/openapi.json)는 로컬에서만 연다. 배포에서는 엔드포인트 목록을 밖에 보이지 않는다(보안 점검 2026-12-02)
    local = settings.environment == "local"
    app = FastAPI(title=settings.app_name, version="0.1.0", docs_url="/docs" if local else None,
                  redoc_url="/redoc" if local else None, openapi_url="/openapi.json" if local else None)
    app.state.metrics = Metrics(DataCollector(_loaded_engine, data_snapshot, data_as_of))
    install(app, app.state.metrics, settings.metrics_token, settings.environment)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"])
    from .core.security import BodyLimitMiddleware

    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes)  # 본문 상한(로그인 확인 전에 큰 본문을 읽지 않게)

    from .core.memory import maybe_trim

    @app.middleware("http")
    async def _return_freed_memory(request, call_next):  # 응답을 돌려준 뒤 1분에 한 번 glibc가 붙든 빈 메모리를 돌려준다(core/memory.py)
        response = await call_next(request)
        maybe_trim()
        return response
    app.include_router(health.router)
    app.include_router(eligibility.router)
    app.include_router(chat.router)
    app.include_router(graph.router)
    app.include_router(me.router)
    app.include_router(account.router)
    app.include_router(notices.router)
    app.include_router(meta.router)
    app.include_router(admin.router)
    app.include_router(monitoring.router)
    app.include_router(reviews.router)
    app.include_router(reports.router)
    app.include_router(alerts.router)
    app.include_router(chat_threads.router)
    app.include_router(unsubscribe.router)

    @app.on_event("shutdown")
    def _flush_langfuse() -> None:  # 남은 관측을 보내고 닫는다(키가 없으면 아무것도 안 함)
        from agent.observability import get_observer

        get_observer().shutdown()

    return app


app = create_app()
