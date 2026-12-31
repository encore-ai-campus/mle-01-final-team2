"""역할별(answer·extract) primary + fallbacks, 서킷브레이커, 데이터 정책 게이트(기초 설계서 §3).

- 스트리밍은 **첫 조각이 오기 전까지만** 다음 provider로 넘긴다. 이미 화면에 나간 문장을 다른 모델로 이어 쓰지 않는다.
- 사용자 결정(2026-12-02, 팀 검토 전): 기본은 OpenAI(gpt-6-luna), vLLM이 연결돼 있으면 vLLM 먼저(config/models.yaml).
- 외부 모델 허용(answer 역할은 질문 문장·판정 결과를 담으므로 기본으로는 external provider를 쓰지 않는다):
  1) 설정 파일 allow_external_roles: 배포에서 실제로 정하는 곳. 지금 [answer](2026-12-02 결정, 처리방침에 OpenAI 기재).
  2) LLM_ALLOW_EXTERNAL_ANSWER=1: 설정 파일이 막아 둔 경우에도 로컬 시험·평가에서만 켠다(2026-11-28). 끄는 값(0)은 아무것도 막지 않는다.
  3) LLM_DENY_EXTERNAL_ANSWER=1: 긴급 차단. 위 두 가지보다 우선해 answer를 외부로 보내지 않는다(설명은 vLLM 또는 규칙 템플릿).
- 구조화 출력이 한 요청 안에서 연속 N회 형식 오류면 그 요청에서는 그 provider를 건너뛴다(2026-12-22). 요청 밖으로는 이어지지 않는다:
  일부러 점검 모델의 출력을 깨뜨려 다른 사용자의 점검까지 끄지 못하게 한다.
- 연속 N회 실패하면 cooldown_s 동안 그 provider를 건너뛰고, 시간이 지나면 한 건씩 다시 시도한다.
- 장애 전환(2026-12-22, fix/llm-failover): 기타 4xx(요청 형식·길이 초과, LLMError)도 생성·스트림 열기 모두 다음 provider로 넘긴다.
  요청 탓일 수 있어 차단기에는 세지 않는다. 넘길 곳은 늘 chain(role) 안이라, 외부 모델을 막은 역할은 장애 전환으로도 외부로 가지 않는다.
- 호스트 단위 차단: 호스트 장애(HostUnavailable: 연결 실패·서버 시간 초과·502~504)는 이름별 차단기와 함께 호스트 차단기에도 센다.
  같은 Pod의 vllm_primary·vllm_notice는 호스트 차단기를 함께 쓰고, 쿨다운 뒤 회복 시도는 호스트 전체에서 한 건이다.
  요청 범위(llm_request_scope) 안에서는 한 번 죽은 호스트를 그 요청이 끝날 때까지 다시 기다리지 않는다.
  모델 하나만의 오류(404·429·500)는 이름별 차단기에만 센다.
- 요청 시간 상한(request_budget_s, 기본 120초, LLM_REQUEST_BUDGET_S, 0이면 끔): 요청 범위 시작 뒤 이 시간이 지나면 모델을 새로
  부르지 않는다. 진행 중인 호출도 남은 시간까지만 기다린다(generate는 응답 전체, 스트림은 첫 토큰까지). 상한 때문에 끊은 호출은
  서버 장애가 아니므로 provider·호스트 실패로 세지 않는다. 다 쓰면 규칙 템플릿(그 역할에 있으면)으로 끝낸다.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import math
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import contextmanager, suppress
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .providers import (
    STRUCTURED_MODES,
    Completion,
    HostUnavailable,
    LLMError,
    LLMOutputError,
    Message,
    OpenAICompatProvider,
    Provider,
    ProviderUnavailable,
    TemplateProvider,
)

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO / "config" / "models.yaml"
# answer_notice: 공고 질의 답변(2026-12-18 팀장 결정, 선택지 A). 외부 모델 허용 범위는 answer와 같다
EXTERNAL_FORBIDDEN_ROLES = {"answer", "answer_notice"}

DEFAULT_REQUEST_BUDGET_S = 120.0
BUDGET_MARGIN_S = 0.05
# 멈춘 서버 확인(_watched). 부하가 몰린 순간의 헛판정을 줄이려고 두 번 연달아 실패해야 멈춘 것으로 본다
STALL_PROBES = 2
STALL_PROBE_TIMEOUT_S = 2.5
_CALL_TRACE_LOG = logging.getLogger("jiwongak.llm.call_trace")
_CALL_TRACE: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar(
    "jiwongak_llm_call_trace", default=None
)


def llm_call_trace_enabled() -> bool:
    """Return whether metadata-only call tracing is explicitly enabled."""
    on = (os.getenv("LLM_CALL_TRACE_ENABLED") or "0").strip() == "1"
    if on and not _CALL_TRACE_LOG.isEnabledFor(logging.INFO):  # uvicorn은 자기 로거만 열어 둔다. 켰으면 이 로거도 INFO를 낸다(2026-12-31)
        _CALL_TRACE_LOG.setLevel(logging.INFO)
        if not _CALL_TRACE_LOG.hasHandlers():
            _CALL_TRACE_LOG.addHandler(logging.StreamHandler())
    return on


@contextmanager
def llm_call_context(*, purpose: str, agent: str, call_site: str):
    """Attach fixed, non-content labels to one LLM call."""
    if not llm_call_trace_enabled():
        yield
        return
    token = _CALL_TRACE.set({"purpose": purpose, "agent": agent, "call_site": call_site})
    try:
        yield
    finally:
        _CALL_TRACE.reset(token)


def log_chat_timing(*, run_id: str | None, first_sse_event_ms: float | None,
                    handoff_wait_ms: float | None, event_count: int) -> None:
    """Emit an allowlisted request timing record without request content."""
    if not llm_call_trace_enabled():
        return
    record = {"event": "chat_timing", "run_id": run_id,
              "first_sse_event_ms": first_sse_event_ms,
              "handoff_wait_ms": handoff_wait_ms, "event_count": event_count}
    _CALL_TRACE_LOG.info("llm_call_trace %s", json.dumps(record, separators=(",", ":"), sort_keys=True))


class BudgetExhausted(Exception):
    """요청 시간 상한(request_budget_s) 때문에 라우터가 끊은 호출. 서버 장애가 아니다(차단기에 세지 않는다)."""


@dataclass
class _RequestScope:
    started: float
    hosts_down: set[str] = field(default_factory=set)


_SCOPE: contextvars.ContextVar[_RequestScope | None] = contextvars.ContextVar("jiwongak_llm_scope", default=None)


@contextmanager
def llm_request_scope():
    """사용자 요청 하나의 범위. 안에서는 죽은 호스트를 다시 기다리지 않고, 범위 시작부터의 경과 시간에 상한(request_budget_s)을 건다.
    이미 범위 안이면 바깥 범위를 그대로 쓴다. 범위 밖(평가 도구·배치)에서는 상한을 걸지 않는다."""
    if _SCOPE.get() is not None:
        yield _SCOPE.get()
        return
    token = _SCOPE.set(_RequestScope(started=time.monotonic()))
    try:
        yield _SCOPE.get()
    finally:
        _SCOPE.reset(token)


_OWN_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar("jiwongak_own_models_only", default=False)


@contextmanager
def own_models_only(on: bool = True):
    """'우리 모델만 쓰기'(2026-12-28 팀장 결정): 켠 요청 안에서는 어떤 역할도 외부 모델(data_policy=external)을 부르지 않는다.
    끈 값을 넣어도 바깥에서 켠 것을 풀지 않는다. 라우터는 요청끼리 같이 쓰므로 라우터가 아니라 요청(컨텍스트)에 둔다."""
    token = _OWN_ONLY.set(bool(on) or _OWN_ONLY.get())
    try:
        yield
    finally:
        _OWN_ONLY.reset(token)


_LLM_METRICS: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("jiwongak_llm_metrics", default=None)


@contextmanager
def capture_llm_metrics(run_id: str | None = None, case_id: str | None = None, *, share_bad_output: bool = True):
    """Capture router calls for one service run; ContextVar isolates concurrent requests.

    share_bad_output=False: 재기만 한다(형식 오류를 요청 안에서 이어 세지 않아 모델 고르는 방식이 그대로다)."""
    trace_enabled = llm_call_trace_enabled()
    metrics: dict[str, Any] = {"run_id": run_id, "case_id": case_id, "logical_calls": [],
                              "_call_trace_enabled": trace_enabled}
    if trace_enabled:
        try:
            trace_run_id = uuid.UUID(str(run_id)).hex if run_id else uuid.uuid4().hex
        except (ValueError, TypeError):
            trace_run_id = uuid.uuid4().hex
        metrics.update({"_trace_started": time.perf_counter(), "_call_seq": 0,
                        "_trace_run_id": trace_run_id})
    if share_bad_output:
        metrics |= {"_bad_output": {}, "_good_output": set(), "_bad_lock": asyncio.Lock()}
    token = _LLM_METRICS.set(metrics)
    try:
        yield metrics
    finally:
        _LLM_METRICS.reset(token)


def _metric_call(role: str, kind: str, started: float) -> dict[str, Any] | None:
    metrics = _LLM_METRICS.get()
    if metrics is None:
        return None
    call = {"call_id": uuid.uuid4().hex, "role": role, "kind": kind, "provider_attempts": [],
            "provider": None, "fallback_count": 0, "retry_count": 0, "elapsed_ms": None,
            "prompt_tokens": None, "completion_tokens": None, "total_tokens": None}
    if metrics.get("_call_trace_enabled"):
        metrics["_call_seq"] += 1
        call.update({"_call_seq": metrics["_call_seq"], "_purpose": None, "_agent": None,
                     "_call_site": None, "_model": None, "_status": "running",
                     "_first_output_ms": None})
        labels = _CALL_TRACE.get()
        if labels is not None:
            call.update({"_purpose": labels["purpose"], "_agent": labels["agent"],
                         "_call_site": labels["call_site"]})
    call["_started"] = call["_t0"] = started
    metrics["logical_calls"].append(call)
    return call


def _finish_metric(call: dict[str, Any] | None, *, provider: str | None = None,
                   tried: list[str] | None = None, usage: Mapping[str, Any] | None = None,
                   started: float | None = None, status: str | None = None,
                   error_type: str | None = None,
                   model: str | None = None,
                   attempt_details: list[dict[str, Any]] | None = None) -> None:
    if call is None:
        return
    call["_t1"] = time.perf_counter()
    elapsed_start = started if started is not None else call.pop("_started", None)
    if elapsed_start is not None:
        call["elapsed_ms"] = round((time.perf_counter() - elapsed_start) * 1000, 2)
    call["provider"] = provider
    attempts = tried or []
    call["provider_attempts"] = [{"provider": item, "attempt": i + 1} for i, item in enumerate(attempts)]
    call["fallback_count"] = sum(previous != current for previous, current in zip(attempts, attempts[1:]))
    call["retry_count"] = sum(previous == current for previous, current in zip(attempts, attempts[1:]))
    if usage is not None:
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(key)
            if type(value) is int and value >= 0:
                call[key] = value
            elif type(value) is float and math.isfinite(value) and value >= 0:
                call[key] = int(value)
    call.pop("_started", None)
    if "_status" in call:
        call["_status"] = status or ("success" if provider else "failed")
        call["_model"] = model
        call["_error_type"] = error_type
        if attempt_details is not None:
            call["_attempt_details"] = attempt_details
        metrics = _LLM_METRICS.get()
        run_id = metrics.get("_trace_run_id") if metrics else None
        record = {"event": "llm_call", "run_id": run_id,
                  "call_seq": call.get("_call_seq"), "call_id": call["call_id"],
                  "purpose": call.get("_purpose"), "agent": call.get("_agent"),
                  "call_site": call.get("_call_site"), "role": call["role"],
                  "kind": call["kind"], "model": call.get("_model"),
                  "provider": provider, "status": call["_status"],
                  "error_type": call.get("_error_type"), "elapsed_ms": call["elapsed_ms"],
                  "first_output_ms": call.get("_first_output_ms"),
                  "fallback_count": call["fallback_count"], "retry_count": call["retry_count"],
                  "provider_attempts": call.get("_attempt_details", []),
                  "token_usage": {key: call.get(key) for key in
                                  ("prompt_tokens", "completion_tokens", "total_tokens")}}
        _CALL_TRACE_LOG.info("llm_call_trace %s", json.dumps(record, separators=(",", ":"), sort_keys=True))


def _mark_first_output(call: dict[str, Any] | None) -> None:
    if call is None or "_first_output_ms" not in call or call["_first_output_ms"] is not None:
        return
    started = call.get("_t0")
    if started is not None:
        call["_first_output_ms"] = round((time.perf_counter() - started) * 1000, 2)


def _trace_status(provider: str | None, attempts: list[dict[str, Any]]) -> tuple[str, str | None]:
    if provider is not None:
        return "success", None
    last = str(attempts[-1].get("status", "")) if attempts else ""
    lowered = last.lower()
    if "cancel" in lowered:
        return "cancelled", last or None
    if "timeout" in lowered:
        return "timeout", last
    return ("failed", last) if attempts else ("degraded", None)


def _busy_ms(calls: list[dict[str, Any]]) -> dict[str, float]:
    """provider마다 호출이 하나라도 돌던 시간(ms). 겹쳐 돈 호출은 한 번만 센다(GPU 시간 계산용)."""
    spans: dict[str, list[tuple[float, float]]] = {}
    for c in calls:
        if c.get("provider") and "_t0" in c and "_t1" in c:
            spans.setdefault(c["provider"], []).append((c["_t0"], c["_t1"]))
    out = {}
    for name, items in spans.items():
        total, end = 0.0, -math.inf
        for a, b in sorted(items):
            total += max(0.0, b - max(a, end))
            end = max(end, b)
        out[name] = round(total * 1000, 2)
    return out


def summarize_llm_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    calls = deepcopy([{k: v for k, v in item.items() if not k.startswith("_")} for item in metrics["logical_calls"]])
    attempt_count = sum(len(call.get("provider_attempts", [])) for call in calls)
    token_keys = ("prompt_tokens", "completion_tokens", "total_tokens")
    return {"run_id": metrics.get("run_id"), "case_id": metrics.get("case_id"),
            "logical_call_count": len(calls), "provider_attempt_count": attempt_count,
            "fallback_count": sum(call.get("fallback_count", 0) for call in calls),
            "retry_count": sum(call.get("retry_count", 0) for call in calls),
            "token_usage": {key: (sum(call[key] for call in calls if call.get(key) is not None)
                                   if any(call.get(key) is not None for call in calls) else None)
                            for key in token_keys},
            "busy_ms": _busy_ms(metrics["logical_calls"]),
            "calls": calls}


class AllProvidersFailed(LLMError):
    """역할의 모든 provider가 실패(템플릿 단계도 없음)."""


@dataclass
class _Breaker:
    failures: int = 0
    opened_at: float | None = None
    probing: bool = False
    probe_at: float | None = None        # 시험 호출을 시작한 시각. 오래되면 막힌 것으로 보지 않는다


@dataclass
class StreamHandle:
    """열린 스트림. provider·fallback_depth는 관측(Langfuse)과 화면 배너에 쓴다."""
    provider: str
    fallback_depth: int
    degraded: bool                       # 템플릿 단계까지 내려옴 = 설명 없음
    tried: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    _first: str | None = None
    _rest: AsyncIterator[str] | None = None
    _obs: Any = None                     # Langfuse 하위 관측(없으면 None). 스트림이 끝날 때 토큰 수를 적고 닫는다

    _on_ok: Callable[[], None] | None = None
    _on_fail: Callable[[BaseException], None] | None = None
    _on_release: Callable[[], None] | None = None
    _closed: bool = field(default=False, init=False)
    _started: bool = field(default=False, init=False)
    _chunks: int = field(default=0, init=False)
    _metric_call: dict[str, Any] | None = field(default=None, repr=False)
    _metric_started: float | None = field(default=None, repr=False)

    async def aclose(self, *, failed: str | None = None) -> None:
        """소비 중단 시에도 호출자가 명시적으로 닫을 수 있다."""
        if self._closed:
            return
        self._closed = True
        rest, self._rest = self._rest, None
        self._first = None
        try:
            if rest is not None and (close := getattr(rest, "aclose", None)) is not None:
                # 정리 오류가 원래 호출 오류를 가리지 않도록 한다.
                with suppress(Exception):
                    await close()
        finally:
            try:
                if self._on_release is not None:
                    self._on_release()
                if self._obs is not None:
                    from agent.observability import usage_details

                    obs, self._obs = self._obs, None
                    try:
                        obs.update(usage_details=usage_details(self.usage), metadata={"chunks": self._chunks},
                                   **({"level": "ERROR", "status_message": failed} if failed else {}))
                    finally:
                        obs.end()
            finally:
                trace_status = ("degraded" if self.degraded else "success") if failed is None else (
                    "cancelled" if failed in {"CancelledError", "Cancelled"} else
                    "timeout" if "Timeout" in failed or "timeout" in failed.lower() else "failed")
                details = self._metric_call.get("_attempt_details") if self._metric_call is not None else None
                if details:
                    details[-1]["status"] = trace_status
                _finish_metric(self._metric_call, provider=None if self.degraded else self.provider,
                               tried=self.tried, usage=self.usage, started=self._metric_started,
                               status=trace_status, error_type=failed,
                               model=self._metric_call.get("_model") if self._metric_call else None,
                               attempt_details=details)

    async def tokens(self) -> AsyncIterator[str]:
        if self._closed or self._started:
            return
        self._started = True
        failed = None
        try:
            if self._first is not None:
                self._chunks += 1
                _mark_first_output(self._metric_call)
                yield self._first
            if self._rest is not None:
                async for t in self._rest:
                    self._chunks += 1
                    _mark_first_output(self._metric_call)
                    yield t
                    if self._closed:
                        return
            if not self._closed and self._on_ok is not None:
                self._on_ok()
        except ProviderUnavailable as e:
            failed = type(e).__name__
            if self._on_fail is not None:
                self._on_fail(e)
            raise
        except BaseException as e:
            failed = type(e).__name__
            raise
        finally:
            await self.aclose(failed=failed)


class LLMRouter:
    def __init__(self, providers: Mapping[str, Provider], roles: Mapping[str, list[str]], fail_threshold: int = 3,
                 cooldown_s: float = 30.0, clock=time.monotonic, allow_external_roles: frozenset[str] | set[str] = frozenset(),
                 request_budget_s: float | None = DEFAULT_REQUEST_BUDGET_S, stall_after_s: float = 0):
        self.providers, self.roles = dict(providers), {k: list(v) for k, v in roles.items()}
        self.allow_external_roles = frozenset(allow_external_roles)
        self.fail_threshold, self.cooldown_s, self._clock = fail_threshold, cooldown_s, clock
        self.request_budget_s = request_budget_s if request_budget_s and request_budget_s > 0 else None
        self.stall_after_s = max(0.0, stall_after_s)  # 0이면 서버 확인 없이 provider 시간 초과까지 기다린다
        self._breakers: dict[str, _Breaker] = {n: _Breaker() for n in self.providers}
        self._host_breakers: dict[str, _Breaker] = {}

    # ---------- 선택 ----------
    def chain(self, role: str) -> list[Provider]:
        out = []
        own_only = _OWN_ONLY.get()
        for name in self.roles.get(role, []):
            p = self.providers.get(name)
            if p is None:
                continue  # 설정에서 꺼진 provider(환경변수 없음)
            if own_only and p.data_policy == "external":
                continue  # 사용자가 '우리 모델만 쓰기'를 켰다
            if p.data_policy == "external" and role in EXTERNAL_FORBIDDEN_ROLES and role not in self.allow_external_roles:
                continue  # 사용자 조건·판정 결과는 외부로 보내지 않는다
            out.append(p)
        return out

    def _open(self, name: str) -> bool:
        b = self._breakers[name]
        if b.opened_at is None:
            return False
        now = self._clock()
        # 시험 호출이 반환되지 않고 버려져도(스트림을 안 읽고 닫지도 않음) 쿨다운 한 번 뒤에는 다시 시도한다
        probing = b.probing and b.probe_at is not None and now - b.probe_at < self.cooldown_s
        return probing or now - b.opened_at < self.cooldown_s

    def _acquire(self, name: str) -> _Breaker | None:
        # await 없는 검사·예약: 동일 이벤트 루프 내 동시 요청을 제한한다.
        if self._open(name):
            return None
        b = self._breakers[name]
        if b.opened_at is not None:
            b = _Breaker(failures=b.failures, opened_at=b.opened_at,
                         probing=True, probe_at=self._clock())
            self._breakers[name] = b
        return b

    @staticmethod
    def _release(lease: _Breaker) -> None:
        lease.probing, lease.probe_at = False, None

    def _ok(self, name: str, lease: _Breaker | None = None) -> None:
        b = self._breakers[name]
        if lease is not None and b is not lease:
            return  # 이전 세대의 늦은 완료가 복구 상태를 덮지 않는다
        if b.opened_at is not None:
            self._breakers[name] = _Breaker()
        else:
            b.failures = 0

    def _fail(self, name: str, lease: _Breaker | None = None) -> None:
        b = self._breakers[name]
        if lease is not None and b is not lease:
            return
        b.failures += 1
        if b.failures >= self.fail_threshold:
            self._breakers[name] = _Breaker(failures=b.failures, opened_at=self._clock())

    def status(self) -> dict[str, str]:
        return {n: ("open" if self._open(n) or self._host_blocked(self.providers[n]) else "closed") for n in self.providers}

    # ---------- 호스트·요청 상한 ----------
    @staticmethod
    def _host(p: Provider) -> str | None:
        return getattr(p, "host", None)

    def _host_open(self, host: str) -> bool:
        """호스트 차단기가 막고 있는가(_open과 같은 규칙: 쿨다운 중이거나, 회복 시도 한 건이 진행 중)."""
        b = self._host_breakers.get(host)
        if b is None or b.opened_at is None:
            return False
        now = self._clock()
        probing = b.probing and b.probe_at is not None and now - b.probe_at < self.cooldown_s
        return probing or now - b.opened_at < self.cooldown_s

    def _host_blocked(self, p: Provider) -> bool:
        host = self._host(p)
        if host is None:
            return False
        scope = _SCOPE.get()
        return (scope is not None and host in scope.hosts_down) or self._host_open(host)

    def _host_acquire(self, p: Provider) -> tuple[bool, _Breaker | None]:
        """(시도해도 되는가, 회복 시도 표식). 쿨다운이 끝난 호스트는 같은 호스트의 모든 provider를 통틀어 한 건만 보낸다."""
        if self._host_blocked(p):
            return False, None
        host = self._host(p)
        b = self._host_breakers.get(host) if host is not None else None
        if b is None or b.opened_at is None:
            return True, None
        probe = _Breaker(failures=b.failures, opened_at=b.opened_at, probing=True, probe_at=self._clock())
        self._host_breakers[host] = probe
        return True, probe

    def _host_fail(self, p: Provider) -> None:
        host = self._host(p)
        if host is None:
            return
        scope = _SCOPE.get()
        if scope is not None:
            scope.hosts_down.add(host)
        b = self._host_breakers.setdefault(host, _Breaker())
        b.failures += 1
        if b.failures >= self.fail_threshold:  # 회복 시도가 실패하면 failures가 남아 있어 바로 다시 열린다
            self._host_breakers[host] = _Breaker(failures=b.failures, opened_at=self._clock())

    def _host_ok(self, p: Provider) -> None:
        host = self._host(p)
        if host is not None and host in self._host_breakers:
            self._host_breakers[host] = _Breaker()

    def _remaining(self) -> float | None:
        """요청 범위 시작부터 상한까지 남은 시간(초). 범위 밖이거나 상한이 없으면 None."""
        scope = _SCOPE.get()
        if scope is None or self.request_budget_s is None:
            return None
        return self.request_budget_s - (time.monotonic() - scope.started)

    def _budget_left(self, p: Provider) -> bool:
        """규칙 템플릿은 늘 쓴다. 타이머가 몇 ms 일찍 깨도 끝난 것으로 본다(Windows 시계 15ms 단위)."""
        remaining = self._remaining()
        return p.kind == "template" or remaining is None or remaining > BUDGET_MARGIN_S

    async def _bounded(self, aw):
        """남은 시간까지만 기다린다. 상한 때문에 끊으면 BudgetExhausted(서버 장애 아님), 호출 자체의 시간 초과는 그대로 올린다."""
        remaining = self._remaining()
        if remaining is None:
            return await aw
        try:
            async with asyncio.timeout(max(remaining, 0.001)) as cm:
                return await aw
        except TimeoutError:
            if cm.expired():
                raise BudgetExhausted() from None
            raise

    async def _watched(self, p: Provider, aw):
        """답이 늦으면 서버가 살아 있는지 짧게 확인하며 기다린다. 확인이 연달아 실패할 때만 끊고 HostUnavailable로 올린다.

        시간 상한을 줄이면 느리지만 정상인 답까지 끊긴다. 그래서 시간이 아니라 서버가 응답하는지로 가른다.
        서버는 답하는데 생성만 멈춘 경우는 가리지 못하고 provider 시간 초과까지 기다린다."""
        responds = getattr(p, "responds", None)
        if not self.stall_after_s or responds is None or p.data_policy != "self_hosted":
            return await aw
        task = asyncio.ensure_future(aw)
        try:
            while not (await asyncio.wait({task}, timeout=self.stall_after_s))[0]:
                for _ in range(STALL_PROBES):
                    probe = asyncio.ensure_future(responds(STALL_PROBE_TIMEOUT_S))
                    try:
                        await asyncio.wait({task, probe}, return_when=asyncio.FIRST_COMPLETED)
                        if task.done() or probe.result():
                            break
                    finally:
                        probe.cancel()
                else:
                    raise HostUnavailable(f"{p.name}: 응답 없음(서버 확인 {STALL_PROBES}번 실패)")
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task  # 연결 정리까지 기다린다

    def _unavailable(self, p: Provider, lease: _Breaker | None, e: BaseException) -> str:
        """서버 쪽 장애만 센다. 상한으로 끊은 호출(BudgetExhausted)은 여기로 오지 않는다."""
        self._fail(p.name, lease)
        if isinstance(e, (HostUnavailable, TimeoutError)):
            self._host_fail(p)
            return "host_unavailable"
        return "unavailable"

    @staticmethod
    def _host_release(probe: _Breaker | None) -> None:
        if probe is not None:
            probe.probing, probe.probe_at = False, None

    # ---------- 호출 ----------
    async def generate(self, role: str, messages: list[Message], schema: type[BaseModel] | None = None) -> Completion:
        from agent.observability import get_observer, usage_details

        metric_started = time.perf_counter()
        metric = _metric_call(role, "generate", metric_started)
        tried: list[str] = []
        attempts: list[dict[str, Any]] = []
        trace_attempts: list[dict[str, Any]] = []
        provider = None
        model = None
        request = _LLM_METRICS.get() if schema is not None else None
        if request is not None and "_bad_output" not in request:
            request = None  # 재기만 하는 묶음
        bad: dict[str, int] = request["_bad_output"] if request is not None else {}  # 이 요청에서 연속 형식 오류 수
        good: set[str] = request["_good_output"] if request is not None else set()  # 마지막 구조화 출력이 맞았던 provider
        bad_error: LLMOutputError | None = None
        usage = None
        try:
            with get_observer().child(f"llm.{role}", as_type="generation", input=messages,
                                      metadata={"role": role, "schema": schema.__name__ if schema else None}) as g:
                last_err: LLMError | None = None
                for depth, p in enumerate(self.chain(role)):
                    if not self._budget_left(p) or self._host_blocked(p):
                        continue
                    # 이 요청에서 형식 오류가 났으면, 맞는 답을 낸 적 없는 provider는 한 번에 하나씩만 부른다
                    # (문장 점검 여러 개가 한꺼번에 실패를 되풀이하지 않게). 맞는 답이 나오면 다시 함께 부른다.
                    if locked := bool(bad) and p.name not in good:
                        try:  # 차례를 기다리는 시간도 요청 상한 안이다(Lock은 취소돼도 잠긴 채 남지 않는다)
                            await self._bounded(request["_bad_lock"].acquire())
                        except BudgetExhausted:
                            continue
                        if p.name in good:
                            request["_bad_lock"].release()
                            locked = False
                    host_ok, host_probe = (False, None) if bad.get(p.name, 0) >= self.fail_threshold else self._host_acquire(p)
                    if not host_ok or (lease := self._acquire(p.name)) is None:
                        self._host_release(host_probe)
                        if locked:
                            request["_bad_lock"].release()
                        continue
                    tried.append(p.name)
                    attempt_started = time.perf_counter() if metric is not None else 0.0
                    status = "success"
                    trace_status = "success"
                    try:
                        c = await self._bounded(self._watched(p, p.generate(messages, schema)))
                    except BudgetExhausted:  # 상한으로 끊음: 서버 실패로 세지 않는다
                        status = "budget_exhausted"
                        trace_status = "budget_exhausted"
                        continue
                    except (ProviderUnavailable, TimeoutError) as e:
                        status = self._unavailable(p, lease, e)
                        trace_status = type(e).__name__
                        last_err = e if isinstance(e, LLMError) else None
                        continue
                    except LLMOutputError as e:
                        status = "output_error"
                        trace_status = "output_error"
                        self._ok(p.name, lease)
                        bad[p.name] = bad.get(p.name, 0) + 1
                        good.discard(p.name)
                        if bad[p.name] >= self.fail_threshold and request is not None:
                            bad_error = e
                            continue  # 이 요청에서는 그만 부르고 다음 provider에 맡긴다
                        g.update(level="WARNING", status_message="LLMOutputError", metadata={"provider": p.name, "tried": tried})
                        raise
                    except LLMError as e:  # 기타 4xx(요청 형식·길이 초과): 요청 탓일 수 있어 차단기에는 세지 않고 다음 provider로
                        status = "request_error"
                        trace_status = type(e).__name__
                        last_err = e
                        continue
                    except BaseException as e:
                        status = type(e).__name__
                        trace_status = type(e).__name__
                        raise
                    else:
                        provider, model, usage = p.name, c.model, c.usage
                        _mark_first_output(metric)
                        self._ok(p.name, lease)
                        self._host_ok(p)
                        if schema is not None:
                            bad.pop(p.name, None)
                            good.add(p.name)
                        g.update(model=c.model, output=c.text, usage_details=usage_details(c.usage),
                                 metadata={"provider": p.name, "fallback_depth": depth, "tried": tried, "parsed": c.parsed is not None})
                        return c
                    finally:
                        self._release(lease)
                        self._host_release(host_probe)
                        if locked:
                            request["_bad_lock"].release()
                        if metric is not None:
                            elapsed = round((time.perf_counter() - attempt_started) * 1000, 2)
                            attempts.append({"provider": p.name, "attempt": len(attempts) + 1,
                                             "elapsed_ms": elapsed, "status": status})
                            trace_attempts.append({"provider": p.name, "attempt": len(trace_attempts) + 1,
                                                   "elapsed_ms": elapsed, "status": trace_status})
                g.update(level="ERROR", status_message="AllProvidersFailed", metadata={"tried": tried})
                if bad_error is not None:
                    raise bad_error
                raise AllProvidersFailed(f"{role}: 시도 {tried or '없음'}") from last_err
        finally:
            status, error_type = _trace_status(provider, trace_attempts)
            _finish_metric(metric, provider=provider, tried=tried, usage=usage, started=metric_started,
                           status=status, error_type=error_type, model=model, attempt_details=trace_attempts)
            if metric is not None:
                metric["provider_attempts"] = attempts

    async def open_stream(self, role: str, messages: list[Message], *, skip: set[str] | frozenset[str] = frozenset()) -> StreamHandle:
        """skip: 이번 호출에서 건너뛸 provider(방금 깨진 글을 낸 모델)."""
        metric_started = time.perf_counter()
        metric = _metric_call(role, "stream", metric_started)
        tried: list[str] = []
        attempt_details: list[dict[str, Any]] = []
        try:
            h = await self._open_stream(role, messages, tried=tried, skip=skip,
                                        attempt_details=attempt_details)
        except BaseException as e:
            status, error_type = _trace_status(None, attempt_details)
            if isinstance(e, asyncio.CancelledError):
                status, error_type = "cancelled", type(e).__name__
            _finish_metric(metric, tried=tried, started=metric_started, status=status,
                           error_type=error_type or type(e).__name__, attempt_details=attempt_details)
            raise
        h._metric_call, h._metric_started = metric, metric_started
        model = getattr(self.providers.get(h.provider), "model", None)
        if metric is not None:
            metric["_model"] = model
            metric["_attempt_details"] = attempt_details
            metric["provider_attempts"] = attempt_details
        from agent.observability import get_observer

        try:
            obs = get_observer().start_child(f"llm.{role}.stream", as_type="generation",
                                             metadata={"role": role, "provider": h.provider, "fallback_depth": h.fallback_depth,
                                                       "degraded": h.degraded, "tried": h.tried})
            if h.degraded:
                obs.end()
            else:
                h._obs = obs
        except BaseException:
            await h.aclose()
            raise
        if h.degraded:
            await h.aclose()
        return h

    async def _open_stream(self, role: str, messages: list[Message], *,
                           tried: list[str] | None = None, skip: set[str] | frozenset[str] = frozenset(),
                           attempt_details: list[dict[str, Any]] | None = None) -> StreamHandle:
        if tried is None:
            tried = []
        if attempt_details is None:
            attempt_details = []
        for depth, p in enumerate(self.chain(role)):
            if p.name in skip or not self._budget_left(p):
                continue
            host_ok, host_probe = self._host_acquire(p)
            if not host_ok or (lease := self._acquire(p.name)) is None:
                self._host_release(host_probe)
                continue
            tried.append(p.name)
            attempt = {"provider": p.name, "attempt": len(attempt_details) + 1,
                       "status": "starting", "elapsed_ms": None}
            attempt_details.append(attempt)
            attempt_started = time.perf_counter()
            if p.kind == "template":
                attempt.update(status="degraded", elapsed_ms=round((time.perf_counter() - attempt_started) * 1000, 2))
                self._release(lease)
                return StreamHandle(provider=p.name, fallback_depth=depth, degraded=True, tried=tried)
            usage: dict[str, int] = {}
            it = None
            transferred = False
            try:
                it = p.stream(messages, usage).__aiter__()
                first = await self._bounded(self._watched(p, _first_token(it)))  # 상한은 첫 토큰까지만. 그 뒤의 생성은 끊지 않는다
                if first is None:
                    attempt["status"] = "empty_stream"
                    self._fail(p.name, lease)
                    continue
                self._host_ok(p)  # 첫 토큰이 왔으면 호스트는 살아 있다(회복 시도 성공)
                name = p.name
                attempt.update(status="opened", elapsed_ms=round((time.perf_counter() - attempt_started) * 1000, 2))
                handle = StreamHandle(provider=name, fallback_depth=depth, degraded=False, tried=tried,
                                      usage=usage, _first=first, _rest=it,
                                      _on_ok=lambda n=name, b=lease: self._ok(n, b),
                                      _on_fail=lambda e, b=lease, pp=p: self._unavailable(pp, b, e),
                                      _on_release=lambda b=lease: self._release(b))
                transferred = True
                return handle
            except BudgetExhausted:  # 상한으로 끊음: 서버 실패로 세지 않는다
                attempt["status"] = "budget_exhausted"
            except (ProviderUnavailable, TimeoutError) as e:
                attempt["status"] = type(e).__name__
                self._unavailable(p, lease, e)
            except LLMError:  # 기타 4xx: 첫 토큰 전이므로 다음 provider로 넘긴다(차단기에는 세지 않음)
                attempt["status"] = "LLMError"
            finally:
                if attempt["elapsed_ms"] is None:
                    attempt["elapsed_ms"] = round((time.perf_counter() - attempt_started) * 1000, 2)
                self._host_release(host_probe)
                if not transferred:
                    try:
                        if it is not None and (close := getattr(it, "aclose", None)) is not None:
                            with suppress(Exception):
                                await close()
                    finally:
                        self._release(lease)
        raise AllProvidersFailed(f"{role}: 시도 {tried or '없음'}")

    async def health(self) -> dict[str, bool]:
        return {n: await p.health() for n, p in self.providers.items()}


async def _first_token(it: AsyncIterator[str]) -> str | None:
    """첫 의미 있는 조각(앞의 빈 조각은 붙여서). 내용 없이 끝나면 None."""
    prefix: list[str] = []
    async for piece in it:
        if piece and piece.strip():
            return "".join(prefix) + piece
        prefix.append(piece or "")
    return None


def _env_map(env_file: Path | None) -> dict[str, str]:
    env: dict[str, str] = {}
    if env_file and env_file.exists():
        from dotenv import dotenv_values

        env.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    env.update(os.environ)  # 실제 환경변수가 .env보다 우선(Docker·서버 배포)
    return env


def _structured_output(p: Mapping, env: Mapping[str, str], data_policy: str) -> bool | str:
    """구조화 출력 방식. 설정 capabilities.json_schema가 기본이고, structured_output_env(json_schema|guided_json|off)로 덮어쓴다.
    환경변수는 vLLM 경로(data_policy=self_hosted)에서만 받는다. 게이트웨이(OpenAI 경로, external)는 guided_json을 빼므로 켜지 않는다."""
    base = bool((p.get("capabilities") or {}).get("json_schema"))
    raw = env.get(p.get("structured_output_env", ""), "").strip().lower()
    if not raw or data_policy != "self_hosted":
        return base
    if raw not in STRUCTURED_MODES:
        raise ValueError(f"{p['structured_output_env']}는 {'|'.join(STRUCTURED_MODES)} 중 하나여야 한다: {raw}")
    return False if raw == "off" else raw


_TRUE = ("1", "true", "yes", "on")


def external_answer_roles(cfg: Mapping[str, Any], env: Mapping[str, str]) -> set[str]:
    """외부 provider를 쓸 수 있는 역할(모듈 설명 참고). 차단 스위치가 허용보다 우선한다."""
    allow = set(cfg.get("allow_external_roles") or [])
    if env.get("LLM_ALLOW_EXTERNAL_ANSWER", "").strip().lower() in _TRUE:
        allow.add("answer")
    if env.get("LLM_DENY_EXTERNAL_ANSWER", "").strip().lower() in _TRUE:
        allow.discard("answer")
    if "answer" in allow:  # 공고 질의 답변(answer_notice)은 답변(answer)과 같은 허용 범위
        allow.add("answer_notice")
    else:
        allow.discard("answer_notice")
    return allow


def load_router(config_path: str | Path | None = None, env: Mapping[str, str] | None = None,
                env_file: Path | None = REPO / ".env", http_client=None) -> LLMRouter:
    """config/models.yaml을 읽어 라우터를 만든다. base_url·model 환경변수가 비어 있는 provider는 등록하지 않는다."""
    import yaml

    path = Path(config_path or os.environ.get("MODELS_CONFIG") or DEFAULT_CONFIG)
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    env = dict(env) if env is not None else _env_map(env_file)
    providers: dict[str, Provider] = {}
    for name, p in (cfg.get("providers") or {}).items():
        if p.get("enabled") is False:
            continue
        if p["type"] == "template":
            providers[name] = TemplateProvider(name)
        elif p["type"] == "openai_compat":
            # base_url·model: 환경변수가 우선이고, 없으면 설정 파일의 기본값(base_url·model)을 쓴다(평가 전용 설정용)
            base_url = env.get(p.get("base_url_env", "")) or p.get("base_url")
            model = env.get(p.get("model_env", "")) or p.get("model")
            if not base_url or not model:
                continue
            timeout = float(env.get(p.get("timeout_s_env", ""), "") or p.get("timeout_s", 60))
            extra = {}
            # 추론 모델 옵션: 설정값(reasoning)을 환경변수(reasoning_env, 1/0)로 덮어쓸 수 있다. 로컬 vLLM으로 바꿀 때 0으로 끈다
            reasoning = p.get("reasoning", False)
            if env.get(p.get("reasoning_env", ""), "").strip() != "":
                reasoning = env[p["reasoning_env"]].strip().lower() in ("1", "true", "yes", "on")
            if reasoning:  # OpenAI 추론 모델 직접 호출(max_completion_tokens·reasoning_effort)
                extra = {"reasoning": True, "max_tokens": int(p.get("max_tokens", 8000)),
                         "reasoning_effort": env.get(p.get("reasoning_effort_env", "")) or p.get("reasoning_effort")}
            # 키: api_key_env가 비어 있으면 api_key_fallback_env(예: OPENAI_API_KEY)를 쓴다
            api_key = env.get(p.get("api_key_env", "")) or env.get(p.get("api_key_fallback_env", "")) or None
            if p.get("require_api_key") and not api_key:
                continue  # 기본 주소·모델이 설정 파일에 있어도 키가 없으면 꺼진 것으로 본다(OpenAI 기본 경로)
            data_policy = env.get(p.get("data_policy_env", "")) or p.get("data_policy", "self_hosted")
            if p.get("chat_template_kwargs") and data_policy == "self_hosted":  # 외부 API(게이트웨이·OpenAI)는 모르는 인자를 거절한다
                extra["chat_template_kwargs"] = p["chat_template_kwargs"]
            if data_policy == "self_hosted":  # 자체 호스팅(vLLM) 동시 요청 상한. 비우면 제한 없음(운영 기본)
                if p.get("frequency_penalty") is not None:
                    extra["frequency_penalty"] = float(p["frequency_penalty"])
                extra["max_concurrency"] = int(env.get("VLLM_MAX_CONCURRENCY", "") or 0)
            providers[name] = OpenAICompatProvider(
                name, base_url=base_url, model=model, api_key=api_key, timeout_s=timeout,
                data_policy=data_policy, json_schema=_structured_output(p, env, data_policy),
                http_client=http_client, **extra)
        else:
            raise ValueError(f"알 수 없는 provider type: {p['type']} ({name})")
    roles = {r: [v["primary"], *v.get("fallbacks", [])] for r, v in (cfg.get("roles") or {}).items()}
    cb = cfg.get("circuit_breaker") or {}
    allow = external_answer_roles(cfg, env)
    # 요청 시간 상한(초). 0이면 끈다. 근거는 config/models.yaml 주석
    budget = float(env.get("LLM_REQUEST_BUDGET_S", "") or cfg.get("request_budget_s", DEFAULT_REQUEST_BUDGET_S))
    return LLMRouter(providers, roles, fail_threshold=int(cb.get("failures", 3)), cooldown_s=float(cb.get("cooldown_s", 30)),
                     allow_external_roles=allow, request_budget_s=budget,
                     stall_after_s=float(env.get("LLM_STALL_CHECK_S", "") or cfg.get("stall_check_s", 0)))
