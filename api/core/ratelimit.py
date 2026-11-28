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
