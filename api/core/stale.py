"""느린 외부 조회(Supabase·Neo4j)를 요청 안에서 기다리지 않게 하는 작은 캐시.

처음 한 번만 기다린다. TTL이 지나면 옛 값을 바로 주고, 새로 읽기는 뒤 스레드에서 한 번만 한다.
새로 읽기가 실패하면 옛 값을 두고 다음 요청 때 다시 시도한다. 첫 읽기의 예외는 그대로 올린다(캐시하지 않는다).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Generic, TypeVar

T = TypeVar("T")
_EMPTY = object()


class StaleCache(Generic[T]):
    def __init__(self, fetch: Callable[[], T], ttl_s: float, clock: Callable[[], float] = time.monotonic):
        self.fetch, self.ttl_s, self._clock = fetch, ttl_s, clock
        self._lock = threading.Lock()
        self._value: object = _EMPTY
        self._at = 0.0
        self._refreshing = False
        self._spawn: Callable[[Callable[[], None]], object] = lambda fn: threading.Thread(target=fn, name="stale-refresh", daemon=True).start()

    def get(self) -> T:
        with self._lock:
            if self._value is not _EMPTY:
                if self._clock() - self._at > self.ttl_s and not self._refreshing:
                    self._refreshing = True
                    self._spawn(self._refresh)
                return self._value  # type: ignore[return-value]
        value = self.fetch()  # 첫 읽기: 잠금 밖에서(동시 첫 요청은 각자 읽어도 결과가 같다)
        with self._lock:
            if self._value is _EMPTY:
                self._value, self._at = value, self._clock()
            return self._value  # type: ignore[return-value]

    def _refresh(self) -> None:
        try:
            value = self.fetch()
        except Exception:  # noqa: BLE001 — 옛 값을 둔다
            value = _EMPTY
        with self._lock:
            self._refreshing = False
            if value is not _EMPTY:
                self._value, self._at = value, self._clock()

    def clear(self) -> None:
        with self._lock:
            self._value, self._at = _EMPTY, 0.0
