from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ..core.config import Settings, get_settings
from ..dependencies import get_graph_repo, get_llm_router
from ..schemas.health import (
    GraphHealthResponse,
    HealthResponse,
    IndexHealthResponse,
    LiveResponse,
    LlmHealthResponse,
    ReadyResponse,
)

router = APIRouter(tags=["health"])


@router.get("/health", responses={200: {"model": HealthResponse}})
def health(settings: Settings = Depends(get_settings)) -> dict:
    """서버 생존 확인. 외부 저장소에는 접속하지 않고 설정이 있는지만 알린다(값은 내보내지 않는다)."""
    return {
        "status": "ok",
        "environment": settings.environment,
        "configured": {
            "neo4j": bool(settings.neo4j_uri),
            "supabase": bool(settings.supabase_url),
            "llm": settings.llm_configured,
        },
    }


@router.get("/health/live", responses={200: {"model": LiveResponse}})
async def health_live() -> dict:
    """이벤트 루프가 도는지만 본다(자동 재시작의 기준). 스레드 풀을 쓰지 않아 외부 저장소가 느려도 영향을 받지 않는다."""
    return {"status": "ok"}


@router.get("/health/ready", responses={200: {"model": ReadyResponse}, 503: {"model": ReadyResponse}})
def health_ready() -> JSONResponse:
    """판정 엔진·데이터로 실제 판정이 되는지 본다(배포·데이터 교체의 기준). 외부 저장소·모델은 보지 않는다(api/core/readiness.py)."""
    from .. import dependencies

    problem = dependencies.readiness.check()
    return JSONResponse({"status": "ready" if problem is None else "not_ready", "reason": problem}, 200 if problem is None else 503)


LLM_HEALTH_TTL_S = 30.0
_llm_health: dict = {"at": 0.0, "router": None, "providers": None}


@router.get("/health/llm", responses={200: {"model": LlmHealthResponse}})
async def health_llm(router_=Depends(get_llm_router)) -> dict:
    """모델 provider 연결 확인(실제로 /v1/models를 부른다). 주소·키는 내보내지 않고 이름과 상태만 알린다.

    로그인 없이 열려 있으므로, 밖에서 이 주소를 계속 불러 모델 서버로 요청을 퍼뜨리지 못하게 결과를 30초 기억한다(보안 점검 2026-12-02).
    """
    import time

    now = time.monotonic()
    if _llm_health["router"] is not router_ or now - _llm_health["at"] > LLM_HEALTH_TTL_S or _llm_health["providers"] is None:
        _llm_health.update(at=now, router=router_, providers=await router_.health())
    return {"providers": _llm_health["providers"], "breakers": router_.status(), "roles": router_.roles}


@router.get("/health/graph", responses={200: {"model": GraphHealthResponse}})
async def health_graph(repo=Depends(get_graph_repo)) -> dict:
    """Neo4j 연결 확인(RETURN 1). 주소는 내보내지 않는다."""
    import asyncio

    if repo is None:
        return {"configured": False, "reachable": False}
    return {"configured": True, "reachable": await asyncio.to_thread(repo.ping)}


@router.get("/health/index", responses={200: {"model": IndexHealthResponse}})
def health_index() -> dict:
    """RAG 검색 색인 상태(벡터 색인 유무·청크 수·임베딩 모델). 실제 엔진이 없으면 dense=false."""
    from ..dependencies import get_retriever

    r = get_retriever()
    if r is None:
        return {"dense": False, "chunks": 0, "indexed": 0, "model": None}
    return r.status()
