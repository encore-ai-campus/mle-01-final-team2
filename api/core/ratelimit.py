"""지시 주입 반복 제한(기초 설계 §7.3 #8, 명세 §2.2 `429 RATE_LIMITED`).

같은 사용자(로그인 ID)가 `window_min`분 안에 지시 주입으로 `limit`번 막히면, 마지막 막힘에서 `window_min`분이 지날 때까지
판정·목록·챗봇 요청을 429로 거절한다. 메모리에만 두고(서버를 다시 켜면 비워짐) 입력 내용은 남기지 않는다.
한도 값은 임시 기본값(2026-11-29, 팀 검토 전): 10분에 3번. `APP_INJECTION_LIMIT`·`APP_INJECTION_WINDOW_MIN`으로 바꾼다.
"""
from __future__ import annotations

import threading
import time
from collections import deque

from .errors import api_error


class InjectionLimiter:
    def __init__(self, limit: int = 3, window_min: float = 10, now=time.monotonic):
        self.limit, self.window, self.now = limit, window_min * 60, now
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str) -> deque[float]:
        q = self._hits.setdefault(key, deque())
        cut = self.now() - self.window
        while q and q[0] < cut:
            q.popleft()
        if not q:
            self._hits.pop(key, None)
        return q

    def blocked(self, key: str) -> bool:
        if self.limit <= 0:
            return False
        with self._lock:
            return len(self._recent(key)) >= self.limit

    def record(self, key: str) -> None:
        with self._lock:
            self._recent(key)
            self._hits.setdefault(key, deque()).append(self.now())

    def check(self, key: str) -> None:
        if self.blocked(key):
            raise api_error(429, "RATE_LIMITED", "같은 요청이 반복되어 잠시 처리를 멈췄습니다. 몇 분 뒤 다시 시도해 주세요.",
                            retry_after_min=round(self.window / 60))


_limiter: InjectionLimiter | None = None


def get_limiter() -> InjectionLimiter:
    global _limiter
    if _limiter is None:
        from .config import get_settings

        s = get_settings()
        _limiter = InjectionLimiter(s.injection_limit, s.injection_window_min)
    return _limiter


class RequestLimiter:
    """사용자별 요청 수 제한(분·하루 창). 챗봇처럼 외부 모델 비용이 드는 요청에 쓴다.

    가입만 하면 누구나 로그인할 수 있으므로, 한 계정이 챗봇을 계속 불러 모델 비용·서버를 쓰지 못하게 막는다.
    메모리에만 두고(서버를 다시 켜면 비워짐) 요청 내용은 남기지 않는다. 한도가 0이면 그 창은 끈다.
    """

    def __init__(self, per_min: int = 10, per_day: int = 200, now=time.monotonic):
        self.per_min, self.per_day, self.now = per_min, per_day, now
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> None:
        """한도 안이면 한 번 센다. 넘으면 429(세지 않는다)."""
        if self.per_min <= 0 and self.per_day <= 0:
            return
        with self._lock:
            t = self.now()
            q = self._hits.setdefault(key, deque())
            while q and q[0] < t - 86400:
                q.popleft()
            last_min = sum(1 for x in q if x >= t - 60)
            if (self.per_min > 0 and last_min >= self.per_min) or (self.per_day > 0 and len(q) >= self.per_day):
                daily = self.per_day > 0 and len(q) >= self.per_day
                raise api_error(429, "RATE_LIMITED", "요청이 너무 잦습니다. 잠시 뒤 다시 시도해 주세요." if not daily
                                else "오늘 쓸 수 있는 질문 수를 넘었습니다. 내일 다시 시도해 주세요.",
                                retry_after_min=(24 * 60) if daily else 1)
            q.append(t)


_chat_limiter: RequestLimiter | None = None


def get_chat_limiter() -> RequestLimiter:
    global _chat_limiter
    if _chat_limiter is None:
        from .config import get_settings

        s = get_settings()
        _chat_limiter = RequestLimiter(s.chat_limit_per_min, s.chat_limit_per_day)
    return _chat_limiter
