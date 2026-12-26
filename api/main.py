"""앱 생성. 실행: uvicorn api.main:app --reload (저장소 루트에서)

엔드포인트 현황은 docs/guides/GUIDE_개발시작_v0.1.md "기능별 시작점"에 있다. 뼈대만 있는 엔드포인트는 501 NOT_IMPLEMENTED를 낸다.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .core.config import get_settings
from .routers import account, admin, alerts, applications, chat, chat_threads, eligibility, graph, health, me, meta, monitoring, notices, reports, reviews, unsubscribe


def _log_deploy_problems(settings) -> None:
    """배포 설정 문제를 시작할 때 알린다(값은 남기지 않는다). 점검 내용은 api/core/deploy_check.py."""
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


def _if_built(name: str):
    """이미 만들어진 의존성만 돌려준다(지표를 긁는다고 새로 만들지 않는다)."""
    from . import dependencies as d

    fn = getattr(d, name)
    return fn() if fn.cache_info().currsize else None


# 시작할 때 미리 던져 보는 질문(실제 이용자 정보가 아니다). 순서대로 자격 판정+공고 내용, 공고 검색+모델 답변, 용어 정의 경로를 지난다
WARM_QUESTIONS = (
    {"question": "내 조건으로 신청 가능한 공고 찾아주고 지원 금액도 알려줘",
     "profile": {"region": "REGION:11", "business_age_years": 3}},
    {"question": "창업 지원사업 신청 방법이 보통 어떻게 돼?"},
    {"question": "소상공인이 뭐야?"},
)
WARM_QUESTION_WAIT_S = 60


def _warm_count() -> int:
    """미리 던질 질문 수(APP_WARMUP_QUESTIONS, 기본 전부, 0이면 던지지 않는다)."""
    raw = os.environ.get("APP_WARMUP_QUESTIONS", "").strip()
    return min(int(raw), len(WARM_QUESTIONS)) if raw.isdigit() else len(WARM_QUESTIONS)


async def _ask_once(graph, body: dict) -> str | None:
    from agent.orchestrator import run_orchestrated

    outcome = None
    async for ev in run_orchestrated(graph, body):
        if ev.get("type") == "done":
            outcome = ev.get("outcome")
    return outcome


def warm_questions(loop) -> None:
    """질문을 실제로 던져 첫 질문에서야 올라오는 것(에이전트 모듈·모델 연결·규칙·용어)을 미리 올린다.

    모델 클라이언트의 연결은 처음 쓴 이벤트 루프에 묶인다. 그래서 새 루프를 만들지 않고 서버의 루프(loop)에서 돌린다.
    대화·지표·비용 기록에는 남기지 않는다(이용자 요청이 아니다). 실패하거나 오래 걸리면 그만두고 서비스는 그대로 뜬다."""
    count = _warm_count()
    if not count:
        return
    from . import dependencies as d

    log = logging.getLogger("uvicorn.error")
    try:  # 만드는 일은 이 스레드에서 끝내 서버의 루프를 막지 않는다
        service, router, graph = d.get_eligibility_service(), d.get_llm_router(), d.get_graph_repo()
        app = d.get_orchestrator(d.get_agent_graph(service, router, graph), router, service, graph)
    except Exception as e:  # noqa: BLE001
        log.warning("warm-up orchestrator failed: %s", type(e).__name__)
        return
    for i, body in enumerate(WARM_QUESTIONS[:count], 1):
        t = time.monotonic()
        job = asyncio.run_coroutine_threadsafe(_ask_once(app, body), loop)
        try:
            log.info("warm-up question %d: %s in %.1fs", i, job.result(WARM_QUESTION_WAIT_S), time.monotonic() - t)
        except Exception as e:  # noqa: BLE001 — 모델·그래프가 죽어 있으면 남은 질문도 기다리지 않는다
            job.cancel()
            log.warning("warm-up question %d failed: %s", i, type(e).__name__)
            return


def warm_up(loop=None) -> None:
    """무거운 의존성(판정 엔진·검색기·공고 서비스·원본 공고)을 미리 만들고 질문을 던져 본다. 실패해도 첫 요청 때 다시 만든다.

    재시작 직후 첫 사용자가 엔진 로딩(6~9초)을 기다리지 않게 한다. 동시 요청과 겹쳐도 의존성은 한 번만 만든다(dependencies._once)."""
    from . import dependencies as d

    log = logging.getLogger("uvicorn.error")  # 컨테이너 로그에 보이게(uvicorn이 설정한 로거)
    t = time.monotonic()
    for name in ("get_eligibility_service", "get_retriever", "get_notice_service", "cleaned_raw", "data_snapshot"):
        try:
            getattr(d, name)()
        except Exception as e:  # noqa: BLE001 — 데이터가 없는 환경 등. 요청 때 원래 오류가 난다
            log.warning("warm-up %s failed: %s", name, type(e).__name__)
    if loop is not None:  # 채팅이 먼저다. 검수 대기열(약 17초)은 그 뒤에 읽는다
        warm_questions(loop)
    try:  # 검수 대기열 요약(Supabase 5천여 행). 운영 현황·검수 큐 첫 화면이 이걸 기다리지 않게
        d.get_review_store().available()
    except Exception as e:  # noqa: BLE001
        log.warning("warm-up get_review_store failed: %s", type(e).__name__)
    sync = getattr(d.get_report_store(), "sync", None)  # 서버 파일에만 남은 오류 제보를 표에 올린다(REPORT_STORE=supabase일 때만)
    if sync is not None:
        sync()
    log.info("warm-up done in %.1fs", time.monotonic() - t)


def _should_warm_up(settings) -> bool:
    """배포 환경(APP_ENV가 local이 아님)에서만 미리 올린다. 로컬·시험은 APP_WARMUP=1일 때만. APP_WARMUP=0이면 끈다."""
    flag = os.environ.get("APP_WARMUP", "").strip()
    if flag in ("0", "1"):
        return flag == "1"
    return settings.environment != "local"


def create_app() -> FastAPI:
    from .core.host_metrics import HostCollector
    from .core.metrics import DataCollector, Metrics, StateCollector, install
    from .dependencies import data_snapshot, readiness
    from .services.meta import STATIC_SOURCES, data_as_of

    settings = get_settings()
    _log_deploy_problems(settings)
    # API 문서(/docs·/redoc·/openapi.json)는 로컬에서만 연다. 배포에서는 엔드포인트 목록을 밖에 보이지 않는다(보안 점검 2026-12-02)
    local = settings.environment == "local"
    app = FastAPI(title=settings.app_name, version="0.1.0", docs_url="/docs" if local else None,
                  redoc_url="/redoc" if local else None, openapi_url="/openapi.json" if local else None)
    app.state.metrics = Metrics(
        DataCollector(_loaded_engine, data_snapshot, lambda ns: {s: v for s, v in data_as_of(ns).items() if s not in STATIC_SOURCES}),
        StateCollector(lambda: _if_built("get_llm_router"), lambda: _if_built("get_retriever"), readiness.peek), HostCollector())
    install(app, app.state.metrics, settings.metrics_token, settings.environment)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"])
    from .core.security import BodyLimitMiddleware

    from .routers.applications import EXPORT_MAX_BYTES, EXPORT_PATH, PREVIEW_PATH, UPLOAD_MAX_BYTES, UPLOAD_PATH

    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_body_bytes,
                       path_limits={UPLOAD_PATH: max(UPLOAD_MAX_BYTES, settings.max_body_bytes),
                                    EXPORT_PATH: max(EXPORT_MAX_BYTES, settings.max_body_bytes),
                                    PREVIEW_PATH: max(EXPORT_MAX_BYTES, settings.max_body_bytes)})  # 본문 상한(로그인 확인 전에 큰 본문을 읽지 않게)

    from .core.errors import install_handlers
    from .core.memory import maybe_trim

    install_handlers(app)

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
    app.include_router(applications.router)
    app.include_router(meta.router)
    app.include_router(admin.router)
    app.include_router(monitoring.router)
    app.include_router(reviews.router)
    app.include_router(reports.router)
    app.include_router(alerts.router)
    app.include_router(chat_threads.router)
    app.include_router(unsubscribe.router)

    @app.on_event("startup")
    async def _warm_up() -> None:  # 요청을 막지 않게 뒤에서 올린다(/health는 바로 응답)
        if _should_warm_up(settings):
            import threading

            threading.Thread(target=warm_up, args=(asyncio.get_running_loop(),), name="warm-up", daemon=True).start()

    @app.on_event("shutdown")
    def _flush_langfuse() -> None:  # 남은 관측을 보내고 닫는다(키가 없으면 아무것도 안 함)
        from agent.observability import get_observer

        get_observer().shutdown()

    return app


app = create_app()
