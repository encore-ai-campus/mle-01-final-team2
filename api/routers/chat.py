"""POST /api/chat (SSE): 질문·조건 → 오케스트레이터(자격 판정·공고 질의·용어 정의 에이전트) → 이벤트 스트림.

판정·요건 이벤트가 설명 토큰보다 먼저 나간다. 질문 본문·조건 값은 로그에 남기지 않는다.
"""
from __future__ import annotations

import json
import logging
import uuid
from contextlib import aclosing

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..dependencies import get_orchestrator
from ..dependencies.auth import CurrentUser, get_current_user
from ..schemas.chat import STREAM_DOC, ChatRequest

router = APIRouter(prefix="/api", tags=["chat"])
log = logging.getLogger("jiwongak.chat")


def sse(ev: dict) -> str:
    return f"event: {ev.get('type', 'message')}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"


@router.post("/chat", response_class=StreamingResponse, responses={200: STREAM_DOC})
async def chat(req: ChatRequest, request: Request, graph=Depends(get_orchestrator),
               user: CurrentUser = Depends(get_current_user)) -> StreamingResponse:
    from agent.guards import input_guard
    from agent.orchestrator import run_orchestrated as run_events

    from ..core.ratelimit import get_chat_limiter, get_limiter

    limiter = get_limiter()
    limiter.check(user.user_id)  # 주입을 반복한 사용자는 429(입력 거절 자체는 에이전트 입력 가드가 한다)
    get_chat_limiter().hit(user.user_id)  # 한 계정이 모델 비용을 계속 쓰지 못하게 분·하루 요청 수를 제한한다(429)
    if input_guard(req.question or "") == "INJECTION_BLOCKED":
        limiter.record(user.user_id)

    metrics = getattr(request.app.state, "metrics", None)

    async def stream():
        from collections import Counter

        from agent.observability import get_observer

        kinds: Counter = Counter()
        with get_observer().trace("chat", as_type="agent", input={"question": req.question}) as t:
            try:
                run_id, case_id = uuid.uuid4().hex, uuid.uuid4().hex
                run_request = {**req.model_dump(), "run_id": run_id, "case_id": case_id}
                counted = False
                async with aclosing(run_events(graph, run_request)) as events:
                    async for ev in events:
                        kinds[ev.get("type", "message")] += 1
                        if ev.get("type") == "done" and metrics is not None and not counted:
                            counted = True  # do not retry a possibly partially applied counter update
                            try:
                                metrics.count_chat(ev)
                            except Exception as exc:
                                log.warning("chat metric failed: %s", type(exc).__name__)
                        yield sse(ev)
            except Exception as e:  # 스트림 도중 예외는 error 이벤트로 알리고 끝낸다(내용은 남기지 않음)
                log.error("chat stream failed: %s", type(e).__name__)
                t.update(level="ERROR", status_message=type(e).__name__)
                yield sse({"type": "error", "code": "SERVICE_DEGRADED", "message": "일시적으로 답할 수 없습니다."})
            finally:
                t.update(metadata={"events": dict(kinds)})

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
