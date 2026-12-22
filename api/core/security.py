"""요청 본문 크기 제한(보안 점검 2026-12-02, docs/reviews/SECURITY_점검보고서_v0.1.md).

FastAPI는 본문 크기 상한이 없어, 로그인 확인(의존성)보다 먼저 본문 전체를 메모리에 읽는다. 그래서 로그인하지 않은 사람도
아주 큰 본문으로 서버 메모리를 채울 수 있다. 이 미들웨어는 `Content-Length`가 상한을 넘으면 바로 413을 내고,
길이를 알리지 않는 본문(chunked)은 읽으면서 세다가 넘으면 413으로 끊는다. 앞단 Caddy(`request_body max_size`)도 같은 값으로 막는다.
상한: `APP_MAX_BODY_BYTES`(기본 1MB). 사용자 결정(2026-12-02, 팀 검토 전).
경로별 예외(`path_limits`): 신청 양식 올리기(/api/applications/forms/parse)만 4MB까지 받는다(2026-12-08, 웹이 Vercel에서 받는 상한 4.5MB보다 작게).
"""
from __future__ import annotations

import json

_BODY = json.dumps({"detail": {"error": {"code": "TOO_LARGE", "message": "요청 본문이 너무 큽니다."}}}, ensure_ascii=False).encode()


def _too_large_http():
    """FastAPI는 본문을 읽다 난 예외를 400으로 바꾸지만 HTTPException은 그대로 올린다. 그래서 413을 HTTPException으로 낸다."""
    from fastapi import HTTPException

    return HTTPException(413, detail={"error": {"code": "TOO_LARGE", "message": "요청 본문이 너무 큽니다."}})


class BodyLimitMiddleware:
    """순수 ASGI 미들웨어(스트리밍 응답·SSE를 버퍼링하지 않는다)."""

    def __init__(self, app, max_bytes: int, path_limits: dict[str, int] | None = None):
        self.app, self.max_bytes = app, max_bytes
        self.path_limits = path_limits or {}

    async def _reject(self, send) -> None:
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(_BODY)).encode())]})
        await send({"type": "http.response.body", "body": _BODY})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.max_bytes <= 0:
            return await self.app(scope, receive, send)
        limit = self.path_limits.get(scope.get("path") or "", self.max_bytes)
        for k, v in scope.get("headers") or []:
            if k == b"content-length":
                try:
                    too_big = int(v) > limit
                except ValueError:
                    too_big = True  # 숫자가 아닌 길이는 받지 않는다
                if too_big:
                    return await self._reject(send)
        seen = 0
        started = False

        async def limited_receive():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body") or b"")
                if seen > limit:
                    raise _too_large_http()
            return msg

        async def tracking_send(msg):
            nonlocal started
            if msg["type"] == "http.response.start":
                started = True
            await send(msg)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except Exception as e:  # 라우터 밖(예외 처리기 없음)에서 올라온 413만 여기서 답한다
            if getattr(e, "status_code", None) == 413 and not started:
                await self._reject(send)
                return
            raise
