"""풀린 메모리를 운영체제에 돌려준다(glibc malloc_trim). 리눅스가 아니면 아무것도 하지 않는다.

2026-12-05 운영 측정(t3.small, 2GB): API가 시작 직후 1.28GB를 잡고 그중 실제로 쓰는 것은 340MB 남짓이었다.
공고·청크를 처음 읽을 때 잠깐 쓴 메모리를 파이썬이 풀어도 glibc가 붙들고 있어 스왑까지 밀려 응답이 수십 초 멈췄다.
요청이 끝난 뒤 일정 간격(기본 60초)마다 한 번 malloc_trim(0)을 불러 빈 페이지를 돌려준다. 응답 시간에는 끼어들지 않게 따로 스레드에서 돈다.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time

log = logging.getLogger(__name__)

_libc = None
if sys.platform.startswith("linux"):
    try:
        _libc = ctypes.CDLL("libc.so.6")
        _libc.malloc_trim.argtypes = [ctypes.c_size_t]
        _libc.malloc_trim.restype = ctypes.c_int
    except (OSError, AttributeError):  # musl 등 malloc_trim이 없는 libc
        _libc = None

_lock = threading.Lock()
_last = 0.0


def available() -> bool:
    return _libc is not None


def trim() -> bool:
    """지금 돌려준다. 돌려준 것이 있으면 True."""
    if _libc is None:
        return False
    try:
        return bool(_libc.malloc_trim(0))
    except Exception:  # noqa: BLE001 - 메모리 정리는 실패해도 서비스에 영향을 주지 않는다
        return False


def maybe_trim(interval: float = 60.0, now: float | None = None) -> bool:
    """마지막 정리 뒤 interval초가 지났으면 따로 스레드에서 정리한다. 시작했으면 True."""
    global _last
    if _libc is None:
        return False
    t = time.monotonic() if now is None else now
    with _lock:
        if t - _last < interval:
            return False
        _last = t
    threading.Thread(target=trim, name="malloc-trim", daemon=True).start()
    return True
