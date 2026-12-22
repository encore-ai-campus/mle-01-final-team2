"""오류 응답 모양. 기존 라우터와 같이 `HTTPException(detail={"error": {"code", "message"}})`를 쓴다(응답은 `{"detail": {"error": ...}}`).

명세(docs/design/API_명세서_v0.1.md §2.2)의 공통 응답 틀(`data`·`outcome`·`reason_codes`·`meta`)로 바꾸는 일은 아직 하지 않았다.
바꿀 때는 이 파일과 web/lib/upstream.ts를 함께 고친다.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from ..repositories.supabase_rest import SupabaseError

log = logging.getLogger("jiwongak.error")

def api_error(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status, detail={"error": {"code": code, "message": message, **extra}})


def storage_error(e: Exception, code: str = "STORAGE_UNAVAILABLE") -> HTTPException:
    """저장소(Supabase) 실패 → 503. 쓰기 결과를 모르면 그렇다고 알린다(성공으로도, 확실한 실패로도 답하지 않는다)."""
    if getattr(e, "uncertain", False):
        return api_error(503, code, "서버 저장소의 답을 받지 못해 저장됐는지 확인하지 못했습니다. 새로 고쳐 확인한 뒤 다시 시도하세요.",
                         write_uncertain=True)
    return api_error(503, code, "서버 저장소에 닿지 않습니다. 잠시 뒤 다시 시도하세요.")


def _route(request: Request) -> str:
    """라우트 템플릿(실제 ID는 로그에 남기지 않는다)."""
    return getattr(request.scope.get("route"), "path", None) or "unmatched"


def install_handlers(app: FastAPI) -> None:
    """라우터가 잡지 않은 예외를 공통 오류 형식으로 바꾼다. HTTPException·검증 오류(422)는 FastAPI 기본 처리 그대로다.

    응답에는 예외 내용을 넣지 않고 로그에는 종류만 남긴다. 예상 못 한 예외는 응답 뒤 Starlette가 다시 올려 서버 로그에 추적이 남는다(전과 같다).
    이미 보내기 시작한 응답(SSE)은 바꾸지 못하며, 챗봇 스트림은 라우터가 error 이벤트로 끝낸다."""

    @app.exception_handler(SupabaseError)
    async def _storage(request: Request, e: SupabaseError) -> JSONResponse:
        log.warning("storage failure %s %s: %s", request.method, _route(request), e)
        err = storage_error(e)
        return JSONResponse({"detail": err.detail}, err.status_code)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, e: Exception) -> JSONResponse:
        log.error("unhandled %s %s: %s", request.method, _route(request), type(e).__name__)
        err = api_error(500, "INTERNAL_ERROR", "서버에서 오류가 났습니다. 잠시 뒤 다시 시도하세요.")
        return JSONResponse({"detail": err.detail}, err.status_code)


def not_implemented(spec_id: str, todo: str) -> HTTPException:
    """뼈대만 있는 엔드포인트. 명세 ID(N-01 등)와 할 일을 알려 준다. 구현하면 이 호출을 지운다."""
    return api_error(501, "NOT_IMPLEMENTED", f"{spec_id}는 아직 구현 전입니다.", spec=spec_id, todo=todo)


# 판정·목록 API의 자유 입력(검색어)도 챗봇과 같은 입력 가드를 거친다(명세 §2.2·§2.6, 기초 설계 §7.3 #7).
# 식별 정보·지시 주입만 막는다. 범위 밖·법률 자문 규칙은 검색어에 맞지 않아 쓰지 않는다. 걸린 입력 값은 기록하지 않는다.
BLOCK_CODES = ("PII_BLOCKED", "INJECTION_BLOCKED")


def guard_text(text: str | None, who: str | None = None) -> None:
    """who: 반복 제한 키(로그인 ID). 주입으로 여러 번 막힌 사용자는 내용과 관계없이 429(api/core/ratelimit.py)."""
    from agent.guards import input_guard
    from agent.templates import TEXT

    from .ratelimit import get_limiter

    if who:
        get_limiter().check(who)
    if not text:
        return
    code = input_guard(text)
    if code == "INJECTION_BLOCKED" and who:
        get_limiter().record(who)
    if code in BLOCK_CODES:
        raise api_error(422, code, TEXT[code])
