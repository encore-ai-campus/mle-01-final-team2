"""관리자 모니터링 요약(`GET /api/admin/monitoring`). 같은 프로세스의 Prometheus 레지스트리를 읽어 JSON으로 줄인다.

- 값은 이 API 프로세스가 켜진 뒤 누적이다(재시작하면 0부터). 긴 기간 추세는 Grafana(Alloy → Grafana Cloud)에서 본다
- 지연 p50·p95는 히스토그램 버킷 사이를 직선으로 나눠 어림한다(Prometheus `histogram_quantile`과 같은 방식)
- 주소·키·사용자 정보는 넣지 않는다. LLM은 provider 이름·차단기 상태·역할 배정만
- Grafana 주소는 서버 환경변수 `GRAFANA_DASHBOARD_URL`(새 창 링크)·`GRAFANA_EMBED_URL`(iframe)에서 읽는다. http(s)만 받는다
"""
from __future__ import annotations

import math
import os
import time
from collections import defaultdict
from urllib.parse import urlparse

STARTED_AT = time.time()  # 라우터를 불러올 때(=앱이 뜰 때) 한 번 정한다

P_REQ = "jiwongak_http_requests"
P_LAT = "jiwongak_http_request_duration_seconds"
P_VERDICT = "jiwongak_verdicts"
P_CHAT = "jiwongak_chat_outcomes"


def quantile(q: float, buckets: list[tuple[float, float]]) -> float | None:
    """누적 버킷 [(le, 누적 개수)]에서 q 분위수를 어림한다. 표본이 없으면 None. +Inf에 걸리면 마지막 유한 경계."""
    buckets = sorted(buckets)
    if not buckets or buckets[-1][1] <= 0:
        return None
    rank = q * buckets[-1][1]
    prev_le, prev_n = 0.0, 0.0
    for le, n in buckets:
        if n >= rank:
            if math.isinf(le):
                return prev_le
            if n == prev_n:
                return le
            return prev_le + (le - prev_le) * (rank - prev_n) / (n - prev_n)
        prev_le, prev_n = le, n
    return prev_le


def chat_summary(rows: list[tuple[str, str, str, int]]) -> dict:
    """채팅 결과 요약. 공고 질의(notice_qa)의 근거 없음 거절 비율을 따로 낸다(기준값 DENSE_MIN 지켜보기)."""
    total = sum(n for *_, n in rows)
    by_outcome: dict[str, int] = defaultdict(int)
    by_reason: dict[str, int] = defaultdict(int)
    for _, outcome, reason, n in rows:
        by_outcome[outcome] += n
        by_reason[reason] += n
    qa = [r for r in rows if r[0] == "notice_qa"]
    qa_total = sum(n for *_, n in qa)
    qa_none = sum(n for _, _, reason, n in qa if reason == "NO_EVIDENCE")
    return {"total": total, "by_outcome": dict(sorted(by_outcome.items())), "by_reason": dict(sorted(by_reason.items())),
            "notice_qa": {"total": qa_total, "no_evidence": qa_none,
                          "no_evidence_rate": round(qa_none / qa_total, 4) if qa_total else None}}


def _samples(registry):
    for fam in registry.collect():
        for s in fam.samples:
            yield fam.name, s


def _safe_url(value: str | None) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    u = urlparse(v)
    return v if u.scheme in ("http", "https") and u.netloc else None


def grafana_links(env=None) -> dict:
    env = os.environ if env is None else env
    return {"dashboard_url": _safe_url(env.get("GRAFANA_DASHBOARD_URL")), "embed_url": _safe_url(env.get("GRAFANA_EMBED_URL"))}


def llm_summary(router) -> dict:
    """provider 이름·차단기(closed/open)·역할 배정만. 실제 연결 확인(/v1/models)은 /health/llm이 한다."""
    if router is None:
        return {"loaded": False, "providers": [], "breakers": {}, "roles": {}}
    try:
        breakers = dict(router.status())
        return {"loaded": True, "providers": sorted(router.providers), "breakers": breakers,
                "open_breakers": sorted(n for n, st in breakers.items() if st == "open"),
                "roles": {k: list(v) for k, v in router.roles.items()}}
    except Exception as e:  # noqa: BLE001 — 요약 화면이 LLM 설정 문제로 깨지지 않게
        return {"loaded": False, "providers": [], "breakers": {}, "roles": {}, "error": type(e).__name__}


def summarize(registry, *, stale_hours: float = 0, llm: dict | None = None, grafana: dict | None = None,
              now: float | None = None, started_at: float | None = None) -> dict:
    now = time.time() if now is None else now
    started = STARTED_AT if started_at is None else started_at
    counts: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: {"total": 0, "4xx": 0, "5xx": 0})
    buckets: dict[tuple[str, str], dict[float, float]] = defaultdict(dict)
    sums: dict[tuple[str, str], float] = defaultdict(float)
    verdicts: dict[str, int] = {}
    chat: list[tuple[str, str, str, int]] = []
    notices: dict[str, int] = {}
    ages: dict[str, float] = {}
    snapshot = None
    for fam, s in _samples(registry):
        lb = s.labels
        if fam == P_REQ and s.name.endswith("_total"):
            c = counts[(lb["method"], lb["route"])]
            c["total"] += s.value
            if lb["status"].startswith("5"):
                c["5xx"] += s.value
            elif lb["status"].startswith("4"):
                c["4xx"] += s.value
        elif fam == P_LAT and s.name.endswith("_bucket"):
            buckets[(lb["method"], lb["route"])][float(lb["le"])] = s.value
        elif fam == P_LAT and s.name.endswith("_sum"):
            sums[(lb["method"], lb["route"])] = s.value
        elif fam == P_VERDICT and s.name.endswith("_total"):
            verdicts[lb["verdict"]] = int(s.value)
        elif fam == P_CHAT and s.name.endswith("_total"):
            chat.append((lb["agent"], lb["outcome"], lb["reason"], int(s.value)))
        elif s.name == "jiwongak_notices":
            notices[lb["state"]] = int(s.value)
        elif s.name == "jiwongak_data_age_hours":
            ages[lb["source"]] = s.value
        elif s.name == "jiwongak_data_snapshot_date":
            snapshot = str(int(s.value))

    def ms(v):
        return None if v is None else round(v * 1000, 1)

    routes, all_b = [], defaultdict(float)
    for key in sorted(set(counts) | set(buckets)):
        c, b = counts.get(key, {"total": 0, "4xx": 0, "5xx": 0}), buckets.get(key, {})
        for le, n in b.items():
            all_b[le] += n
        pairs = list(b.items())
        n = b.get(math.inf, 0)
        routes.append({"method": key[0], "route": key[1], "requests": int(c["total"]), "errors_4xx": int(c["4xx"]),
                       "errors_5xx": int(c["5xx"]), "p50_ms": ms(quantile(0.5, pairs)), "p95_ms": ms(quantile(0.95, pairs)),
                       "avg_ms": ms(sums[key] / n) if n else None})
    routes.sort(key=lambda r: (-r["requests"], r["route"], r["method"]))
    total = sum(r["requests"] for r in routes)
    e5 = sum(r["errors_5xx"] for r in routes)
    e4 = sum(r["errors_4xx"] for r in routes)
    pairs = list(all_b.items())
    sources = [{"source": src, "age_hours": round(h, 2), "stale": bool(stale_hours and h > stale_hours)}
               for src, h in sorted(ages.items())]
    return {
        "generated_at": now,
        "process": {"started_at": started, "uptime_seconds": round(max(0.0, now - started), 1)},
        "requests": {"total": total, "errors_5xx": e5, "errors_4xx": e4,
                     "error_rate": round(e5 / total, 4) if total else None,
                     "p50_ms": ms(quantile(0.5, pairs)), "p95_ms": ms(quantile(0.95, pairs))},
        "routes": routes,
        "verdicts": dict(sorted(verdicts.items())),
        "chat": chat_summary(chat),
        "data": {"loaded": bool(notices or ages), "notices": notices or None, "snapshot": snapshot, "stale_hours": stale_hours or None,
                 "sources": sources, "stale": any(s["stale"] for s in sources)},
        "llm": llm if llm is not None else llm_summary(None),
        "grafana": grafana if grafana is not None else grafana_links(),
    }
