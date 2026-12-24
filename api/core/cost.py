"""요청별 모델 비용 어림. 사용자가 보낸 요청 하나마다 한 줄을 남긴다(data/reviews/request_cost.jsonl, 운영 기본 켬).

- 자체 호스팅(vLLM): 그 요청에서 모델이 돌던 시간 × GPU 시간당 값. 겹쳐 돈 호출은 한 번만 센다.
  다른 요청과 GPU를 나눠 쓴 몫은 빼지 않으므로 동시에 몰리면 실제보다 크게 나온다.
- 외부 모델: 토큰 × 1M 토큰당 값. 단가나 토큰 수를 모르면 0으로 치지 않고 priced=false로 표시한다.
- 단가는 config/models.yaml의 pricing 한 곳에만 둔다.
- 질문·답·공고 번호·사용자 ID는 남기지 않는다. 기록에 실패해도 요청은 그대로 끝난다.
- 볼 때: python -m tools.request_cost
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("jiwongak.cost")
ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "data" / "reviews" / "request_cost.jsonl"
MAX_BYTES = 20_000_000  # 넘으면 .1로 넘기고 새로 쓴다(서버 디스크 보호). 한 줄 약 400바이트, 5만 건쯤
_lock = threading.Lock()


def load_pricing(cfg: Mapping, env: Mapping[str, str]) -> dict:
    """provider 이름 → {"kind": "self_hosted"} 또는 {"kind": "external", "price": {...} | None}."""
    p = cfg.get("pricing") or {}
    prices = p.get("usd_per_1m_tokens") or {}
    providers = {}
    for name, spec in (cfg.get("providers") or {}).items():
        if spec.get("type") == "template":
            continue
        policy = env.get(spec.get("data_policy_env", "")) or spec.get("data_policy", "self_hosted")
        model = env.get(spec.get("model_env", "")) or spec.get("model")
        providers[name] = {"kind": "self_hosted"} if policy == "self_hosted" else {"kind": "external", "price": prices.get(model)}
    return {"gpu_usd_per_hour": p.get("gpu_usd_per_hour"), "providers": providers}


@lru_cache(maxsize=1)
def _pricing() -> dict:
    import os

    import yaml

    from agent.llm.router import DEFAULT_CONFIG, REPO, _env_map

    path = Path(os.environ.get("MODELS_CONFIG") or DEFAULT_CONFIG)
    return load_pricing(yaml.safe_load(path.read_text(encoding="utf-8")), _env_map(REPO / ".env"))


def estimate(summary: Mapping, pricing: Mapping) -> dict:
    """summarize_llm_metrics 결과 하나의 비용."""
    gpu, usd_ext, priced, used = 0.0, 0.0, True, []
    rate = pricing["gpu_usd_per_hour"]
    for name, ms in (summary.get("busy_ms") or {}).items():
        spec = pricing["providers"].get(name)
        used.append(name)
        if spec is None:
            priced = False
        elif spec["kind"] == "self_hosted":
            gpu += ms / 1000
    if gpu and rate is None:
        priced = False
    for c in summary.get("calls") or []:
        spec = pricing["providers"].get(c.get("provider"))
        if spec is None or spec["kind"] != "external":
            continue
        tokens = c.get("prompt_tokens"), c.get("completion_tokens")
        if spec["price"] is None or None in tokens:
            priced = False
            continue
        usd_ext += (tokens[0] * spec["price"]["prompt"] + tokens[1] * spec["price"]["completion"]) / 1e6
    usage = summary.get("token_usage") or {}
    usd_self = gpu / 3600 * (rate or 0)
    return {"calls": summary.get("logical_call_count", 0), "providers": sorted(used),
            "failed_calls": sum(1 for c in summary.get("calls") or [] if not c.get("provider")),
            "tokens_in": usage.get("prompt_tokens") or 0, "tokens_out": usage.get("completion_tokens") or 0,
            "gpu_s": round(gpu, 3), "usd_self_hosted": round(usd_self, 8), "usd_external": round(usd_ext, 8),
            "usd": round(usd_self + usd_ext, 8), "priced": priced}


def append(row: dict, path: Path | None = None) -> None:
    path = path or PATH
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > MAX_BYTES:
            path.replace(path.with_name(path.name + ".1"))
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def record(app, feature: str, summary: Mapping | None, *, done: Mapping | None = None) -> None:
    """한 요청의 비용을 지표와 파일에 남긴다. 어떤 오류도 밖으로 내지 않는다."""
    if not summary:
        return
    try:
        from .config import get_settings

        done = done or {}
        row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "id": "c_" + secrets.token_hex(6), "feature": feature,
               "agents": [str(a) for a in done.get("agents") or []], "outcome": done.get("outcome"),
               "elapsed_ms": (done.get("timing") or {}).get("total_ms"), **estimate(summary, _pricing())}
        if (metrics := getattr(app.state, "metrics", None)) is not None:
            metrics.count_cost(row)
        s = get_settings()
        if s.request_cost_log if s.request_cost_log is not None else s.environment == "prod":
            append(row)
    except Exception as e:  # noqa: BLE001 — 비용 기록 때문에 답이 끊기지 않는다
        log.warning("cost record failed: %s", type(e).__name__)


@contextmanager
def track(app, feature: str):
    """채팅이 아닌 요청(신청 문서 초안 등)의 모델 호출을 묶어 센다. 실패로 끝난 요청도 이미 쓴 비용은 남긴다."""
    from agent.llm.router import capture_llm_metrics, summarize_llm_metrics

    with capture_llm_metrics(share_bad_output=False) as m:
        try:
            yield
        finally:
            if m["logical_calls"]:
                record(app, feature, summarize_llm_metrics(m))
