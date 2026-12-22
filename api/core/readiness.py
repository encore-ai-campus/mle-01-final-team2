"""준비 상태 점검(`GET /health/ready`). 배포·데이터 교체가 이 결과로 되돌릴지 정한다(2026-12-22 장애 복구 점검).

필수로 보는 것은 이 서버 안의 것뿐이다: 판정 엔진이 올라왔는지, 공고·청크가 있는지, 공고 하나를 실제로 판정할 수 있는지.
Neo4j·Supabase·LLM·임베딩은 보지 않는다. 그쪽 장애는 되돌리거나 다시 띄워도 낫지 않고, 서비스는 예비 경로로 계속 답한다.
데이터가 오래됐는지도 보지 않는다(수집 지연은 jiwongak_data_age_hours 알림이 맡는다).
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

RETRY_S = 60.0  # 엔진 올리기에 실패하면 이만큼 쉰다. 점검을 반복한다고 무거운 적재(약 300MB)를 계속 돌리지 않게
VERDICTS = {"ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"}


def engine_problem(engine: Any) -> str | None:
    """엔진이 판정할 수 있는 상태면 None, 아니면 문제 코드."""
    if engine is None:
        return "ENGINE_MISSING"
    if not engine.notices:
        return "NO_NOTICES"
    if not engine.chunks:
        return "NO_CHUNKS"
    try:
        from tools.graphrag.evaluator import Profile, evaluate_notice

        r = evaluate_notice(engine.notices[0], Profile(), engine.rg, today=engine.reference_date)
        if r.get("verdict") not in VERDICTS:
            return "EVALUATE_FAILED"
        engine.bm25.search("지원", None, top=1)
    except Exception:  # noqa: BLE001 — 어떤 오류든 판정을 못 하는 상태다
        return "EVALUATE_FAILED"
    return None


class Readiness:
    def __init__(self, get_service: Callable[[], Any], loaded: Callable[[], bool], clock: Callable[[], float] = time.monotonic):
        self.get_service, self.loaded, self._clock = get_service, loaded, clock
        self._lock = threading.Lock()
        self._failed_at: float | None = None
        self._passed: Any = None  # 점검을 통과한 엔진. 같은 엔진이면 다시 판정해 보지 않는다

    def _verify(self) -> str | None:
        engine = getattr(self.get_service(), "_engine", None)
        if engine is not None and engine is self._passed:
            return None
        problem = engine_problem(engine)
        self._passed = engine if problem is None else None
        return problem

    def check(self) -> str | None:
        """준비됐으면 None. 엔진이 아직 없으면 올려 본다(동시에 하나만, 실패하면 RETRY_S 동안 다시 올리지 않는다)."""
        if not self._lock.acquire(blocking=False):
            return "LOADING"
        try:
            if not self.loaded() and self._failed_at is not None and self._clock() - self._failed_at < RETRY_S:
                return "ENGINE_LOAD_FAILED"
            try:
                problem = self._verify()
            except Exception:  # noqa: BLE001 — 데이터가 없거나 깨짐. 자세한 오류는 warm-up 로그에 있다
                self._failed_at = self._clock()
                return "ENGINE_LOAD_FAILED"
            self._failed_at = None
            return problem
        finally:
            self._lock.release()

    def peek(self) -> str | None:
        """지표용. 엔진을 새로 올리지 않고 지금 상태만 본다."""
        return self._verify() if self.loaded() else "NOT_LOADED"
