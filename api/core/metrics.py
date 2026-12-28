"""Prometheus 지표(`GET /metrics`). 수집기(Grafana Alloy 등)가 같은 서버 안에서 긁어 가는 것을 전제로 한다.

- HTTP: 요청 수·지연(라우트 템플릿 단위, 예: `/api/eligibility/{notice_id}`. 실제 ID는 넣지 않아 라벨 수가 늘지 않는다)
- 판정: 사용자에게 돌려준 공고별 판정 수(`jiwongak_verdicts_total{verdict}`, 화면과 같은 네 구분)
- 채팅: 응답 결과 수(`jiwongak_chat_outcomes_total{agent,outcome,reason}`). 근거 없음 거절(reason=NO_EVIDENCE) 비율을 본다(2026-12-04, 기준값 0.56 지켜보기)
- 비용: 요청별 모델 비용 어림(`jiwongak_request_cost_usd_total{feature,kind}`, cost.py)
- 데이터: 출처별 수집 후 지난 시간, 열린 공고 수·전체 공고 수, 정리층 스냅숏 날짜. 엔진이 이미 올라와 있을 때만 낸다(지표 때문에 엔진을 올리지 않는다)
- 외부 의존: 모델 예비 전환·BM25 전환·Neo4j·Supabase 실패(dependency_metrics.py), 차단기·벡터 색인·준비 상태
- 서버: 디스크·메모리·예약 작업·적재 미완료(host_metrics.py)
- 사용자 입력·질문·공고 본문·사용자 ID는 지표에 넣지 않는다
- 보호: `METRICS_TOKEN`을 넣으면 `Authorization: Bearer <값>`이 있어야 열린다. 운영(prod)에서 비어 있으면 404(닫힘).
  AWS에서는 Caddy가 밖에서 오는 `/metrics`를 막고, 같은 Docker 네트워크의 수집기만 `api:8000/metrics`로 읽는다
"""
from __future__ import annotations

import hmac
import logging
import re
import time
from datetime import datetime

from fastapi import Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily

from .dependency_metrics import COUNTERS

log = logging.getLogger("jiwongak.metrics")
SNAPSHOT = re.compile(r"(\d{8})(?:_\d{4})?")  # 하루 첫 실행 YYYYMMDD, 30분 수집 YYYYMMDD_HHMM
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)


class DataCollector:
    """긁을 때마다 엔진 상태에서 데이터 지표를 계산한다. engine_provider는 엔진(또는 None)을 돌려준다."""

    def __init__(self, engine_provider, snapshot_provider, as_of_provider, now=None):
        self.engine_provider, self.snapshot_provider, self.as_of_provider = engine_provider, snapshot_provider, as_of_provider
        self.now = now

    def collect(self):
        engine = self.engine_provider()
        if engine is None:
            return
        notices = engine.notices
        total = GaugeMetricFamily("jiwongak_notices", "공고 수", labels=["state"])
        total.add_metric(["all"], len(notices))
        total.add_metric(["open"], sum(1 for n in notices if engine.is_open(n)))
        yield total
        age = GaugeMetricFamily("jiwongak_data_age_hours", "출처별 가장 늦은 수집 시각으로부터 지난 시간", labels=["source"])
        for source, iso in self.as_of_provider(notices).items():
            dt = datetime.fromisoformat(iso)
            now = self.now() if self.now else datetime.now(dt.tzinfo)
            age.add_metric([source], (now - dt).total_seconds() / 3600)
        yield age
        snap = self.snapshot_provider()
        if m := SNAPSHOT.fullmatch(snap or ""):
            g = GaugeMetricFamily("jiwongak_data_snapshot_date", "정리층 스냅숏 날짜(YYYYMMDD 숫자)")
            g.add_metric([], int(m[1]))
            yield g


class StateCollector:
    """이미 만들어진 객체의 지금 상태(차단기·벡터 색인·준비 상태). 지표 때문에 무거운 것을 새로 만들지 않는다."""

    def __init__(self, router_provider, retriever_provider, readiness_peek):
        self.router_provider, self.retriever_provider, self.readiness_peek = router_provider, retriever_provider, readiness_peek

    def collect(self):
        for part in (self._breakers, self._dense, self._ready):
            try:
                yield part()
            except Exception as e:  # noqa: BLE001 — 하나가 깨져도 나머지 지표는 낸다
                log.warning("state metric failed: %s", type(e).__name__)

    def _breakers(self):
        g = GaugeMetricFamily("jiwongak_llm_breaker_open", "모델 provider 차단기(1=열림, 잠시 건너뜀)", labels=["provider"])
        router = self.router_provider()
        for name, state in (router.status() if router is not None else {}).items():
            g.add_metric([name], float(state == "open"))
        return g

    def _dense(self):
        g = GaugeMetricFamily("jiwongak_search_dense_ready", "벡터 검색을 쓸 수 있는지(0이면 BM25만)")
        r = self.retriever_provider()
        if r is not None:
            g.add_metric([], float(r.dense_ready))
        return g

    def _ready(self):
        g = GaugeMetricFamily("jiwongak_ready", "판정 엔진·데이터 준비 상태(1=정상)")
        g.add_metric([], float(self.readiness_peek() is None))
        return g


class Metrics:
    def __init__(self, collector: DataCollector | None = None, *extra):
        self.registry = CollectorRegistry()
        self.requests = Counter("jiwongak_http_requests_total", "HTTP 요청 수", ["method", "route", "status"], registry=self.registry)
        self.latency = Histogram("jiwongak_http_request_duration_seconds", "HTTP 요청 지연", ["method", "route"],
                                 buckets=BUCKETS, registry=self.registry)
        self.verdicts = Counter("jiwongak_verdicts_total", "응답한 공고별 판정 수", ["verdict"], registry=self.registry)
        self.chat = Counter("jiwongak_chat_outcomes_total", "채팅 응답 결과 수(마지막 에이전트·결과·사유)", ["agent", "outcome", "reason"],
                            registry=self.registry)
        self.cost = Counter("jiwongak_request_cost_usd_total", "모델 비용 어림(USD). 단가는 config/models.yaml pricing", ["feature", "kind"],
                            registry=self.registry)
        self.cost_requests = Counter("jiwongak_request_cost_requests_total", "비용을 센 요청 수(priced=no: 단가나 토큰을 모르는 호출이 있음)",
                                     ["feature", "priced"], registry=self.registry)
        for c in (*COUNTERS, *([collector] if collector is not None else []), *extra):
            self.registry.register(c)

    def observe(self, method: str, route: str, status: int, seconds: float) -> None:
        self.requests.labels(method, route, str(status)).inc()
        self.latency.labels(method, route).observe(seconds)

    def count_verdicts(self, verdicts) -> None:
        """화면과 같은 네 구분으로 센다. 확인 필요 중 기본 조건을 모두 충족한 공고는 BASIC_MET(판정 값 자체는 NEEDS_CHECK)."""
        for v in verdicts:
            self.verdicts.labels(v).inc()

    def count_chat(self, done: dict) -> None:
        """done 이벤트 하나를 센다. 라벨은 정해진 값(에이전트 이름·결과·사유 코드)만 쓰고 질문·사용자는 넣지 않는다."""
        agents = done.get("agents") or []
        agent = str(agents[-1]) if agents else "none"
        self.chat.labels(agent[:40], str(done.get("outcome") or "unknown")[:40], str(done.get("reason_code") or "none")[:60]).inc()

    def count_cost(self, row: dict) -> None:
        self.cost_requests.labels(row["feature"], "yes" if row["priced"] else "no").inc()
        self.cost.labels(row["feature"], "self_hosted").inc(row["usd_self_hosted"])
        self.cost.labels(row["feature"], "external").inc(row["usd_external"])

    def render(self) -> bytes:
        return generate_latest(self.registry)


def route_of(scope) -> str:
    route = scope.get("route")
    return getattr(route, "path", None) or "unmatched"


def install(app, metrics: Metrics, token: str | None, environment: str) -> None:
    """미들웨어와 `/metrics`를 붙인다."""
    @app.middleware("http")
    async def _measure(request: Request, call_next):
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = route_of(request.scope)
            if route != "/metrics":
                metrics.observe(request.method, route, status, time.perf_counter() - start)

    @app.get("/metrics", include_in_schema=False)
    def _metrics(request: Request) -> Response:
        if not token:
            if environment == "prod":
                return Response(status_code=404)
        else:
            auth = request.headers.get("authorization", "")
            if not hmac.compare_digest(auth.encode(), f"Bearer {token}".encode()):
                return Response(status_code=401)
        return Response(metrics.render(), media_type=CONTENT_TYPE_LATEST)
