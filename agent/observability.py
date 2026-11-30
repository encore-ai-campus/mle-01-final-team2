"""Langfuse 관측(OBS-1, 2026-11-30 사용자 결정·팀 검토 전). Langfuse Cloud 무료(Hobby: 월 50,000 단위)를 넘지 않게 쓴다.

무엇을 남기나
- 트레이스는 API의 판정(`/api/eligibility`)·대화(`/api/chat`) 요청에서만 시작한다(`trace()`). 헬스 체크·메트릭·목록 조회는 남기지 않는다
- 검색(`rag.search`)·LLM 호출(`llm.<역할>`)은 **그 트레이스 안에서만** 하위 관측으로 남긴다(`child()`).
  평가·수집 스크립트가 같은 코드를 불러도 트레이스가 없으면 아무것도 보내지 않는다(단위를 쓰지 않음)
- 기본은 메타데이터만 보낸다: 단계 이름·시간·모델·제공자·대체 단계·토큰 수·건수·판정 분포·오류 종류.
  질문 원문·조건 값·답변 문장은 보내지 않는다(answer 역할 데이터 정책과 같은 이유). `LANGFUSE_CAPTURE_CONTENT=1`이면
  2,000자까지 보낸다(로컬 시험용)

무료 한도 지키기(단위 = 트레이스 + 관측 + 점수)
- 월 상한 `LANGFUSE_MONTHLY_UNIT_CAP`(기본 40,000 = 무료의 80%), 하루 상한 `LANGFUSE_DAILY_UNIT_CAP`(기본 1,500)
- 이번 달·오늘 쓴 양은 Langfuse 메트릭 API(`/api/public/v2/metrics`)에서 30분마다 읽고, 그 사이에 보낸 것은 프로세스가 센다.
  상한에 닿으면 새 트레이스·관측을 만들지 않는다(dropped로 셈). 달·날이 바뀌면(UTC) 다시 보낸다
- 표본 비율 `LANGFUSE_SAMPLE_RATE`(기본 1.0). 트래픽이 늘면 낮춘다
- 키가 없거나 `LANGFUSE_ENABLED=0`이면 아무것도 하지 않는다. Langfuse가 죽어도 요청은 실패하지 않는다(모든 호출을 감싼다)
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger("jiwongak.obs")
ROOT_PREFIX = "api."           # 트레이스 시작 이름. 메트릭 API에서 트레이스 수를 이 이름으로 센다
MAX_CONTENT = 2000
_ACTIVE: contextvars.ContextVar[bool] = contextvars.ContextVar("jiwongak_lf_active", default=False)


class _Noop:
    """관측을 보내지 않을 때 돌려주는 빈 객체."""

    def update(self, **_: Any) -> _Noop:
        return self

    def end(self, **_: Any) -> None:
        return None


NOOP = _Noop()


class Budget:
    """월·일 단위 상한. fetch()는 (이번 달 단위, 오늘 단위)를 돌려준다(실패하면 None)."""

    def __init__(self, monthly_cap: int, daily_cap: int, fetch: Callable[[], tuple[int, int] | None] | None = None,
                 refresh_s: float = 1800, clock: Callable[[], float] = time.time, background: bool = True):
        self.monthly_cap, self.daily_cap = monthly_cap, daily_cap
        self.fetch, self.refresh_s, self.clock, self.background = fetch, refresh_s, clock, background
        self.remote_month = self.remote_day = 0     # 마지막으로 읽은 Langfuse 집계
        self.local_month = self.local_day = 0       # 그 뒤로 이 프로세스가 보낸 단위
        self.dropped = 0
        self.last_refresh = 0.0
        self.refresh_error: str | None = None
        self._keys = self._period()
        self._lock = threading.Lock()
        self._refreshing = False

    def _period(self) -> tuple[str, str]:
        d = datetime.fromtimestamp(self.clock(), tz=timezone.utc)
        return d.strftime("%Y-%m"), d.strftime("%Y-%m-%d")

    def _roll(self) -> None:
        month, day = self._period()
        if month != self._keys[0]:
            self.remote_month = self.local_month = 0
        if day != self._keys[1]:
            self.remote_day = self.local_day = 0
        self._keys = (month, day)

    def used(self) -> tuple[int, int]:
        return self.remote_month + self.local_month, self.remote_day + self.local_day

    def allow(self, units: int) -> bool:
        with self._lock:
            self._roll()
            due = self.fetch is not None and self.clock() - self.last_refresh >= self.refresh_s and not self._refreshing
            if due:
                self._refreshing = True
        if due:
            if self.background:
                threading.Thread(target=self.refresh, daemon=True).start()
            else:
                self.refresh()
        with self._lock:
            m, d = self.used()
            if m + units > self.monthly_cap or d + units > self.daily_cap:
                self.dropped += 1
                return False
            self.local_month += units
            self.local_day += units
            return True

    def refresh(self) -> None:
        try:
            got = self.fetch() if self.fetch else None
        except Exception as e:  # noqa: BLE001 — 집계를 못 읽어도 프로세스 셈으로 계속 막는다
            got, self.refresh_error = None, type(e).__name__
        with self._lock:
            self.last_refresh = self.clock()
            self._refreshing = False
            if got is not None:
                self._roll()
                self.remote_month, self.remote_day = got
                self.local_month = self.local_day = 0
                self.refresh_error = None


def _int(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def usage_fetcher(base_url: str, public_key: str, secret_key: str, clock: Callable[[], float] = time.time,
                  timeout: float = 10.0) -> Callable[[], tuple[int, int] | None]:
    """Langfuse 메트릭 API v2로 이번 달·오늘(UTC) 단위를 센다: 관측 수 + 트레이스 수(api.* 관측) + 점수 수."""
    import httpx

    def count(view: str, since: str, until: str, by_name: bool = False) -> list[dict]:
        q = {"view": view, "metrics": [{"measure": "count", "aggregation": "count"}], "dimensions": [{"field": "name"}] if by_name else [],
             "filters": [], "fromTimestamp": since, "toTimestamp": until}
        r = httpx.get(base_url.rstrip("/") + "/api/public/v2/metrics", params={"query": json.dumps(q)},
                      auth=(public_key, secret_key), timeout=timeout)
        r.raise_for_status()
        return r.json().get("data") or []

    def units(since: str, until: str) -> int:
        obs = count("observations", since, until, by_name=True)
        n = sum(_int(r.get("count_count")) for r in obs) + sum(_int(r.get("count_count")) for r in obs if str(r.get("name") or "").startswith(ROOT_PREFIX))
        for v in ("scores-numeric", "scores-categorical"):
            try:
                n += sum(_int(r.get("count_count")) for r in count(v, since, until))
            except Exception:  # noqa: BLE001 — 점수를 안 쓰면 0
                pass
        return n

    def fetch() -> tuple[int, int]:
        now = datetime.fromtimestamp(clock(), tz=timezone.utc)
        until = now.isoformat()
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
        day = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        return units(month, until), units(day, until)

    return fetch


class Observer:
    def __init__(self, env: Mapping[str, str] | None = None, client: Any = None, budget: Budget | None = None):
        env = dict(env) if env is not None else dict(os.environ)
        self.public_key = (env.get("LANGFUSE_PUBLIC_KEY") or "").strip()
        secret = (env.get("LANGFUSE_SECRET_KEY") or "").strip()
        self.base_url = (env.get("LANGFUSE_BASE_URL") or env.get("LANGFUSE_HOST") or "https://cloud.langfuse.com").strip().rstrip("/")
        self.sample_rate = min(1.0, max(0.0, float(env.get("LANGFUSE_SAMPLE_RATE") or 1.0)))
        self.capture = (env.get("LANGFUSE_CAPTURE_CONTENT") or "0").strip() == "1"
        self.enabled = bool(self.public_key and secret) and (env.get("LANGFUSE_ENABLED") or "1").strip() != "0"
        self.budget = budget or Budget(_int(env.get("LANGFUSE_MONTHLY_UNIT_CAP") or 40000), _int(env.get("LANGFUSE_DAILY_UNIT_CAP") or 1500),
                                       usage_fetcher(self.base_url, self.public_key, secret) if self.enabled else None)
        self._client = client
        self._env = env
        self._secret = secret
        self._lock = threading.Lock()
        self.errors = 0

    def __repr__(self) -> str:  # 키를 남기지 않는다
        return f"Observer(enabled={self.enabled}, base_url={self.base_url!r})"

    # ---------- 클라이언트 ----------
    def client(self) -> Any:
        if not self.enabled:
            return None
        with self._lock:
            if self._client is None:
                try:
                    from langfuse import Langfuse
                    from opentelemetry.sdk.trace import TracerProvider

                    self._client = Langfuse(public_key=self.public_key, secret_key=self._secret, base_url=self.base_url,
                                            sample_rate=self.sample_rate, environment=(self._env.get("APP_ENV") or "local").lower(),
                                            release=self._env.get("APP_RELEASE") or None, flush_at=20, flush_interval=10,
                                            tracer_provider=TracerProvider(),  # 전역 OTel을 건드리지 않는다
                                            mask=lambda *, data, **_: _clip(data))
                except Exception as e:  # noqa: BLE001
                    log.warning("langfuse disabled: %s", type(e).__name__)
                    self.enabled = False
                    return None
            return self._client

    def content(self, value: Any) -> Any:
        return _clip(value) if self.capture and value is not None else None

    # ---------- 관측 ----------
    @contextmanager
    def trace(self, name: str, *, as_type: str = "span", metadata: Mapping | None = None, input: Any = None) -> Iterator[Any]:
        """요청 하나 = 트레이스 하나. 이 안에서 부른 child()만 보낸다."""
        name = name if name.startswith(ROOT_PREFIX) else ROOT_PREFIX + name
        if _ACTIVE.get():  # 이미 트레이스 안이면 하위 관측으로
            with self.child(name[len(ROOT_PREFIX):], as_type=as_type, metadata=metadata, input=input) as obs:
                yield obs
            return
        c = self.client()
        if c is None or not self.budget.allow(2):  # 트레이스 + 첫 관측
            yield NOOP
            return
        with self._observe(c, name, as_type, metadata, input) as obs:
            tok = _ACTIVE.set(True)
            try:
                yield obs
            finally:
                try:
                    _ACTIVE.reset(tok)
                except ValueError:  # 비동기 생성기가 다른 문맥에서 닫힌 경우
                    _ACTIVE.set(False)

    @contextmanager
    def child(self, name: str, *, as_type: str = "span", metadata: Mapping | None = None, input: Any = None) -> Iterator[Any]:
        if not _ACTIVE.get() or (c := self.client()) is None or not self.budget.allow(1):
            yield NOOP
            return
        with self._observe(c, name, as_type, metadata, input) as obs:
            yield obs

    def start_child(self, name: str, *, as_type: str = "span", metadata: Mapping | None = None) -> Any:
        """끝을 나중에 정하는 하위 관측(스트리밍). 반드시 .end()를 부른다."""
        if not _ACTIVE.get() or (c := self.client()) is None or not self.budget.allow(1):
            return NOOP
        try:
            return _Safe(c.start_observation(name=name, as_type=as_type, metadata=dict(metadata or {})), self)
        except Exception:  # noqa: BLE001
            self.errors += 1
            return NOOP

    @contextmanager
    def _observe(self, c: Any, name: str, as_type: str, metadata: Mapping | None, input: Any) -> Iterator[Any]:
        try:
            cm = c.start_as_current_observation(name=name, as_type=as_type, metadata=dict(metadata or {}), input=self.content(input))
            obs = _Safe(cm.__enter__(), self)
        except Exception:  # noqa: BLE001 — 관측 실패가 요청을 막지 않는다
            self.errors += 1
            yield NOOP
            return
        try:
            yield obs
        except BaseException as e:
            obs.update(level="ERROR", status_message=type(e).__name__)
            raise
        finally:
            try:
                cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                self.errors += 1

    # ---------- 상태·종료 ----------
    def status(self) -> dict:
        m, d = self.budget.used()
        return {"enabled": self.enabled, "host": self.base_url if self.enabled else None, "sample_rate": self.sample_rate,
                "capture_content": self.capture, "month_units": m, "monthly_cap": self.budget.monthly_cap, "day_units": d,
                "daily_cap": self.budget.daily_cap, "dropped": self.budget.dropped, "errors": self.errors,
                "usage_checked_at": datetime.fromtimestamp(self.budget.last_refresh, tz=timezone.utc).isoformat(timespec="seconds")
                if self.budget.last_refresh else None, "usage_error": self.budget.refresh_error}

    def flush(self) -> None:
        if self._client is not None:
            try:
                self._client.flush()
            except Exception:  # noqa: BLE001
                self.errors += 1

    def shutdown(self) -> None:
        if self._client is not None:
            try:
                self._client.shutdown()
            except Exception:  # noqa: BLE001
                self.errors += 1


class _Safe:
    """SDK 관측 객체를 감싼다. update·end의 예외를 삼키고 내용 필드는 정책대로 거른다."""

    def __init__(self, obs: Any, owner: Observer):
        self._obs, self._owner = obs, owner

    def update(self, **kw: Any) -> _Safe:
        for k in ("input", "output"):
            if k in kw:
                kw[k] = self._owner.content(kw[k])
                if kw[k] is None:
                    kw.pop(k)
        try:
            self._obs.update(**kw)
        except Exception:  # noqa: BLE001
            self._owner.errors += 1
        return self

    def end(self, **kw: Any) -> None:
        try:
            self._obs.end(**kw)
        except Exception:  # noqa: BLE001
            self._owner.errors += 1


def _clip(data: Any) -> Any:
    if isinstance(data, str):
        return data if len(data) <= MAX_CONTENT else data[:MAX_CONTENT] + "…"
    if isinstance(data, dict):
        return {k: _clip(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_clip(v) for v in data[:50]]
    return data


def usage_details(usage: Mapping[str, Any] | None) -> dict[str, int] | None:
    """OpenAI 호환 usage에서 정수 토큰 수만 남긴다(Langfuse가 그대로 매핑하는 키)."""
    keys = ("prompt_tokens", "completion_tokens", "total_tokens")
    out = {k: int(usage[k]) for k in keys if usage and isinstance(usage.get(k), (int, float))}
    return out or None


_OBS: Observer | None = None
_OBS_LOCK = threading.Lock()


def get_observer() -> Observer:
    """프로세스에 하나. 환경변수(.env는 API 설정이 이미 읽는다)에서 만든다."""
    global _OBS
    with _OBS_LOCK:
        if _OBS is None:
            env = {}
            try:
                from agent.llm.router import REPO, _env_map

                env = _env_map(REPO / ".env")
            except Exception:  # noqa: BLE001
                env = dict(os.environ)
            _OBS = Observer(env)
        return _OBS


def set_observer(obs: Observer | None) -> None:
    """시험용."""
    global _OBS
    _OBS = obs
