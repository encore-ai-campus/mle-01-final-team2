"""POST /api/chat (SSE): 질문·조건 → 오케스트레이터(자격 판정·공고 질의·용어 정의 에이전트) → 이벤트 스트림.

판정·요건 이벤트가 설명 토큰보다 먼저 나간다. 질문 본문·조건 값은 로그에 남기지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import aclosing

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..core import cost
from ..dependencies import get_notice_service, get_orchestrator, get_report_store
from ..dependencies.auth import CurrentUser, get_current_user
from ..schemas.chat import STREAM_DOC, ChatRequest
from ..services import handoff

router = APIRouter(prefix="/api", tags=["chat"])
log = logging.getLogger("jiwongak.chat")
HANDOFF_WAIT_S = 3  # 검수 목록에 남기느라 답의 끝을 늦추는 한도


async def _hand_off(watch: handoff.Watcher, done: dict, request: Request) -> bool:
    """유보·복구 실패를 사람 검수 목록에 남긴다. 실패해도 채팅은 그대로 끝난다."""
    if not handoff.enabled():
        return False
    try:
        reasons = watch.reasons(done)
        if not reasons:
            return False
        use = request.app.dependency_overrides  # 시험에서 바꿔 끼운 저장소를 여기서도 쓴다
        store = use.get(get_report_store, get_report_store)()
        notices = use.get(get_notice_service, get_notice_service)
        job = asyncio.to_thread(handoff.hand_off, store, watch.notice_id, reasons, lambda nid: notices().get(nid) is not None)
        return await asyncio.wait_for(job, HANDOFF_WAIT_S)
    except Exception as e:  # noqa: BLE001 — 기록 문제로 답을 막지 않는다
        log.warning("handoff failed: %s", type(e).__name__)
        return False


def sse(ev: dict) -> str:
    return f"event: {ev.get('type', 'message')}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"


@router.post("/chat", response_class=StreamingResponse, responses={200: STREAM_DOC})
async def chat(req: ChatRequest, request: Request, graph=Depends(get_orchestrator),
               user: CurrentUser = Depends(get_current_user)) -> StreamingResponse:
    from agent.guards import input_guard
    from agent.orchestrator import run_orchestrated as run_events
    from agent.templates import mask_email

    from ..core.ratelimit import get_chat_limiter, get_limiter

    limiter = get_limiter()
    limiter.check(user.user_id)  # 주입을 반복한 사용자는 429(입력 거절 자체는 에이전트 입력 가드가 한다)
    get_chat_limiter().hit(user.user_id)  # 한 계정이 모델 비용을 계속 쓰지 못하게 분·하루 요청 수를 제한한다(429)
    if input_guard(req.question or "") == "INJECTION_BLOCKED":
        limiter.record(user.user_id)

    metrics = getattr(request.app.state, "metrics", None)

    async def stream():
        from collections import Counter

        from agent.llm.router import llm_call_trace_enabled, log_chat_timing
        from agent.observability import get_observer

        kinds: Counter = Counter()
        trace_enabled = llm_call_trace_enabled()
        request_started = time.perf_counter() if trace_enabled else None
        first_sse_event_ms: float | None = None
        handoff_wait_ms: float | None = None
        run_id: str | None = None

        async def timed_handoff(watch: handoff.Watcher, done: dict) -> bool:
            nonlocal handoff_wait_ms
            if not trace_enabled:
                return await _hand_off(watch, done, request)
            started = time.perf_counter()
            try:
                return await _hand_off(watch, done, request)
            finally:
                elapsed = round((time.perf_counter() - started) * 1000, 2)
                handoff_wait_ms = elapsed + (handoff_wait_ms or 0.0)

        with get_observer().trace("chat", as_type="agent", input={"question": req.question}) as t:
            try:
                run_id, case_id = uuid.uuid4().hex, uuid.uuid4().hex
                run_request = {**req.model_dump(), "run_id": run_id, "case_id": case_id,
                               "account": {"email_masked": mask_email(user.email)}}  # 원래 이메일은 에이전트에 넘기지 않는다
                counted = False
                watch = handoff.Watcher(req.notice_id)
                async with aclosing(run_events(graph, run_request)) as events:
                    async for ev in events:
                        if trace_enabled and first_sse_event_ms is None:
                            assert request_started is not None
                            first_sse_event_ms = round((time.perf_counter() - request_started) * 1000, 2)
                        kinds[ev.get("type", "message")] += 1
                        if ev.get("type") == "done" and metrics is not None and not counted:
                            counted = True  # do not retry a possibly partially applied counter update
                            try:
                                metrics.count_chat(ev)
                            except Exception as exc:
                                log.warning("chat metric failed: %s", type(exc).__name__)
                        if ev.get("type") == "done":
                            cost.record(request.app, "chat", ev.get("llm_metrics"), done=ev)
                        watch.see(ev)
                        if ev.get("type") == "done":
                            ev = {**ev, "handoff": await timed_handoff(watch, ev)}
                        yield sse(ev)
            except Exception as e:  # 스트림 도중 예외는 error 이벤트로 알리고 끝낸다(내용은 남기지 않음)
                log.error("chat stream failed: %s", type(e).__name__)
                t.update(level="ERROR", status_message=type(e).__name__)
                await timed_handoff(handoff.Watcher(req.notice_id), {"outcome": "failed"})
                yield sse({"type": "error", "code": "SERVICE_DEGRADED", "message": "일시적으로 답할 수 없습니다."})
            finally:
                t.update(metadata={"events": dict(kinds)})
                if trace_enabled:
                    log_chat_timing(run_id=run_id, first_sse_event_ms=first_sse_event_ms,
                                    handoff_wait_ms=handoff_wait_ms, event_count=sum(kinds.values()))

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
