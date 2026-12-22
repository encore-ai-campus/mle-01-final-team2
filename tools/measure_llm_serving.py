"""vLLM 서빙 벤치마크: OpenAI 호환 스트리밍으로 동시 요청 1·4·16에서 TTFT·TPOT·ITL·전체 지연·처리량·goodput·비용을 잰다.

- 요청: `/chat/completions`(stream, `stream_options.include_usage`), temperature 0. 프롬프트는 SFT 시험 셋(`data/sft/conditions_v2/test.jsonl`)의
  실제 조건 추출 프롬프트를 `sft_eval_model.build_messages`로 만든다(`--fields`·`--fewshot`도 같은 뜻). 공고가 적으면 돌려 쓴다
- 지표(요청마다 → 단계마다 p50·p95):
  · TTFT: 요청 보냄 ~ 첫 내용 조각 · TPOT: (전체 - TTFT) / (출력 토큰 - 1) · ITL: 이웃한 내용 조각 사이 간격(조각 하나 ≈ 토큰 하나)
  · 전체 지연(e2e) · 출력 토큰/초(단계 전체 출력 토큰 ÷ 단계 벽시계 시간) · 요청/초
  · goodput: SLO(`--slo-ttft-ms`·`--slo-tpot-ms`·선택 `--slo-e2e-s`)를 모두 지킨 성공 요청/초와 비율
  · 비용: `--gpu-hourly-usd`(RunPod 시간당 요금) ÷ (출력 토큰/초 × 3600) × 100만 = 출력 100만 토큰당 달러
  · 출력 토큰 수는 서버 usage(completion_tokens)를 쓰고, 없으면 내용 조각 수로 센다(`output_tokens_source`)
- 비교: `--compare-base-url`(·`--compare-model`)을 주면 두 번째 엔드포인트도 같은 순서로 재고 단계별 B/A 비율을 낸다.
  따로 잰 두 결과 파일은 `--compare-files A.json B.json`으로 네트워크 없이 견준다. prefix caching 켬/끔 비교에 쓴다
- `/metrics`(vLLM Prometheus)에서 prefix cache 조회·적중 카운터를 단계 앞뒤로 읽어 적중률을 붙인다(못 읽으면 비운다)
- 안전: 주소·키는 출력·파일에 남기지 않는다(라벨·모델 이름만). 모델 이름이 gpt·o1·o3·o4·claude·gemini로 시작하거나 주소가
  알려진 유료 API면 `--allow-external` 없이 멈춘다(유료 엔드포인트를 실수로 부르지 않게)
- 출력: `data/eval/llm_serving_<날짜>.json`. `--mlflow`면 로컬 MLflow(실험 llm-serving)에도 남긴다

사용(RunPod Pod 안, docs/guides/GUIDE_Qwen_QLoRA_학습_v0.1.md §2-5b):
  python tools/measure_llm_serving.py --base-url http://localhost:8000/v1 --model <모델 ID> --label cache-off \\
      --compare-base-url http://localhost:8001/v1 --compare-label cache-on --fields --gpu-hourly-usd <요금>
  python tools/measure_llm_serving.py --compare-files data/eval/llm_serving_a.json data/eval/llm_serving_b.json
  python tools/measure_llm_serving.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import sft_eval_model as s  # noqa: E402

SFT_V2 = ROOT / "data" / "sft" / "conditions_v2"
EXTERNAL_MODEL = re.compile(r"^(gpt|o1|o3|o4|claude|gemini)", re.IGNORECASE)
EXTERNAL_HOST = re.compile(r"api\.openai\.com|api\.anthropic\.com|generativelanguage\.googleapis\.com|openrouter\.ai|api\.together", re.I)
METRIC_HITS = re.compile(r"^(vllm:(?:gpu_)?prefix_cache_hits(?:_total)?)(\{[^}]*\})?\s+([0-9.eE+-]+)\s*$")
METRIC_QUERIES = re.compile(r"^(vllm:(?:gpu_)?prefix_cache_queries(?:_total)?)(\{[^}]*\})?\s+([0-9.eE+-]+)\s*$")


# ----------------------------------------------------------------------------- 지표 계산(순수 함수, 시험 대상)
def percentile(values: list[float], q: float) -> float | None:
    """선형 보간 백분위(numpy 기본과 같다). 값이 없으면 None."""
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    if len(v) == 1:
        return v[0]
    pos = (len(v) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def request_metrics(t_send: float, chunk_times: list[float], t_end: float, usage_tokens: int | None) -> dict:
    """한 요청의 TTFT·TPOT·ITL·e2e(초). chunk_times는 내용 조각이 도착한 절대 시각(perf_counter)."""
    e2e = t_end - t_send
    if not chunk_times:
        return {"ttft_s": None, "tpot_s": None, "itl_s": [], "e2e_s": e2e, "output_tokens": usage_tokens or 0,
                "output_tokens_source": "usage" if usage_tokens is not None else "chunks"}
    ttft = chunk_times[0] - t_send
    n = usage_tokens if usage_tokens is not None else len(chunk_times)
    tpot = (e2e - ttft) / (n - 1) if n > 1 else None
    itl = [b - a for a, b in zip(chunk_times, chunk_times[1:])]
    return {"ttft_s": ttft, "tpot_s": tpot, "itl_s": itl, "e2e_s": e2e, "output_tokens": n,
            "output_tokens_source": "usage" if usage_tokens is not None else "chunks"}


def meets_slo(r: dict, slo: dict) -> bool:
    if not r.get("ok") or r.get("ttft_s") is None:
        return False
    if r["ttft_s"] * 1000 > slo["ttft_ms"]:
        return False
    if r.get("tpot_s") is not None and r["tpot_s"] * 1000 > slo["tpot_ms"]:
        return False
    return not (slo.get("e2e_s") is not None and r["e2e_s"] > slo["e2e_s"])


def cost_per_million(gpu_hourly_usd: float | None, output_tok_per_s: float | None) -> float | None:
    """출력 100만 토큰당 달러 = 시간당 요금 ÷ (초당 출력 토큰 × 3600) × 1e6."""
    if not gpu_hourly_usd or not output_tok_per_s:
        return None
    return gpu_hourly_usd / (output_tok_per_s * 3600) * 1_000_000


def _ms(x: float | None) -> float | None:
    return None if x is None else round(x * 1000, 2)


def summarize(records: list[dict], wall_s: float, slo: dict, gpu_hourly_usd: float | None = None) -> dict:
    """한 동시성 단계의 요청 기록 → 요약. 지연은 밀리초(e2e는 초)."""
    ok = [r for r in records if r.get("ok")]
    tok = sum(r["output_tokens"] for r in ok)
    out_tps = tok / wall_s if wall_s > 0 else None
    good = [r for r in ok if meets_slo(r, slo)]
    itl = [x for r in ok for x in r.get("itl_s", [])]

    def dist(key: str, scale=_ms) -> dict:
        vals = [r[key] for r in ok if r.get(key) is not None]
        return {"p50": scale(percentile(vals, 50)), "p95": scale(percentile(vals, 95)), "mean": scale(sum(vals) / len(vals)) if vals else None}

    return {"requests": len(records), "ok": len(ok), "errors": len(records) - len(ok),
            "error_kinds": sorted({r.get("error") for r in records if not r.get("ok")} - {None}),
            "wall_s": round(wall_s, 3), "output_tokens": tok,
            "ttft_ms": dist("ttft_s"), "tpot_ms": dist("tpot_s"),
            "itl_ms": {"p50": _ms(percentile(itl, 50)), "p95": _ms(percentile(itl, 95))},
            "e2e_s": dist("e2e_s", scale=lambda x: None if x is None else round(x, 3)),
            "output_tok_per_s": round(out_tps, 2) if out_tps is not None else None,
            "request_per_s": round(len(ok) / wall_s, 3) if wall_s > 0 else None,
            "goodput_req_per_s": round(len(good) / wall_s, 3) if wall_s > 0 else None,
            "goodput_ratio": round(len(good) / len(records), 4) if records else None,
            "cost_per_1m_output_tokens_usd": (round(c, 4) if (c := cost_per_million(gpu_hourly_usd, out_tps)) is not None else None),
            "output_tokens_source": sorted({r["output_tokens_source"] for r in ok})}


def compare_runs(a: dict, b: dict) -> list[dict]:
    """두 결과(같은 동시성 단계끼리)의 B/A 비율. 1보다 작으면 B가 더 빠르거나(지연) 덜 낸다(처리량)."""
    def ratio(x, y):
        return round(y / x, 3) if x and y is not None else None

    keys = (("ttft_p50", ("ttft_ms", "p50")), ("ttft_p95", ("ttft_ms", "p95")), ("tpot_p95", ("tpot_ms", "p95")),
            ("itl_p95", ("itl_ms", "p95")), ("e2e_p95", ("e2e_s", "p95")), ("output_tok_per_s", ("output_tok_per_s",)),
            ("goodput_req_per_s", ("goodput_req_per_s",)), ("cost_per_1m", ("cost_per_1m_output_tokens_usd",)))

    def get(d, path):
        for p in path:
            d = (d or {}).get(p)
        return d

    by_c = {lv["concurrency"]: lv for lv in b["levels"]}
    rows = []
    for lv in a["levels"]:
        other = by_c.get(lv["concurrency"])
        if other is None:
            continue
        rows.append({"concurrency": lv["concurrency"], "a": a["label"], "b": b["label"],
                     **{f"{k}_b_over_a": ratio(get(lv["summary"], p), get(other["summary"], p)) for k, p in keys},
                     "prefix_cache_hit_rate": {"a": lv.get("prefix_cache_hit_rate"), "b": other.get("prefix_cache_hit_rate")}})
    return rows


def parse_prefix_cache(text: str) -> dict:
    """vLLM /metrics 글에서 prefix cache 조회·적중 카운터 합(이름은 판마다 조금 다르다)."""
    hits = queries = 0.0
    found = False
    for line in text.splitlines():
        if m := METRIC_HITS.match(line.strip()):
            hits += float(m[3])
            found = True
        elif m := METRIC_QUERIES.match(line.strip()):
            queries += float(m[3])
            found = True
    return {"hits": hits, "queries": queries} if found else {}


def hit_rate(before: dict, after: dict) -> float | None:
    if not before or not after:
        return None
    dq = after["queries"] - before["queries"]
    return round((after["hits"] - before["hits"]) / dq, 4) if dq > 0 else None


# ----------------------------------------------------------------------------- 요청 보내기
def load_prompts(split: str, sft_dir: Path, fields: bool, fewshot: int) -> list[list[dict]]:
    examples = s.ev.read_jsonl(sft_dir / f"{split}.jsonl")
    shots = []
    if fewshot:
        pool = s.shot_pool(split, sft_dir)
        if pool is None:
            raise ValueError(f"{split}에는 예시를 뽑을 학습 묶음이 없다")
        shots = s.pick_shots(s.ev.read_jsonl(pool), fewshot, {e["metadata"]["notice_id"] for e in examples},
                             {e["messages"][1]["content"] for e in examples})
    return [s.build_messages(e, shots, fields) for e in examples]


class Endpoint:
    def __init__(self, label: str, base_url: str, model: str, api_key: str | None = None, max_tokens: int = 1024,
                 structured: str = "off", schema: dict | None = None, timeout_s: float = 300):
        self.label, self.model, self.max_tokens, self.structured, self.timeout = label, model, max_tokens, structured, timeout_s
        self.base = base_url.rstrip("/")
        self.headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {api_key}"} if api_key else {})}
        self.extra = s.structured_body(structured, schema or s.condition_output_schema()) if structured != "off" else {}

    def __repr__(self) -> str:  # 주소·키를 남기지 않는다
        return f"Endpoint(label={self.label!r}, model={self.model!r})"

    def body(self, messages: list[dict]) -> dict:
        return {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": self.max_tokens, "stream": True,
                "stream_options": {"include_usage": True}, **self.extra}

    def metrics_url(self) -> str:
        return re.sub(r"/v1$", "", self.base) + "/metrics"


async def one_request(http, ep: Endpoint, messages: list[dict]) -> dict:
    t_send = time.perf_counter()
    chunks: list[float] = []
    usage = None
    try:
        async with http.stream("POST", ep.base + "/chat/completions", json=ep.body(messages), headers=ep.headers,
                               timeout=ep.timeout) as r:
            if r.status_code != 200:
                await r.aread()
                return {"ok": False, "error": f"HTTP {r.status_code}", "e2e_s": time.perf_counter() - t_send}
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                obj = json.loads(data)
                if obj.get("usage") and obj["usage"].get("completion_tokens") is not None:
                    usage = int(obj["usage"]["completion_tokens"])
                for ch in obj.get("choices") or []:
                    if (ch.get("delta") or {}).get("content"):
                        chunks.append(time.perf_counter())
    except Exception as exc:  # 연결·시간 초과는 그 요청을 실패로 센다
        return {"ok": False, "error": type(exc).__name__, "e2e_s": time.perf_counter() - t_send}
    m = request_metrics(t_send, chunks, time.perf_counter(), usage)
    return {"ok": m["ttft_s"] is not None, "error": None if m["ttft_s"] is not None else "EMPTY", **m}


async def scrape(http, ep: Endpoint) -> dict:
    try:
        r = await http.get(ep.metrics_url(), headers=ep.headers, timeout=10)
        return parse_prefix_cache(r.text) if r.status_code == 200 else {}
    except Exception:
        return {}


async def run_level(http, ep: Endpoint, prompts: list[list[dict]], concurrency: int, n_requests: int) -> tuple[list[dict], float]:
    """동시 concurrency개를 유지하며 n_requests개를 보낸다(닫힌 루프). (기록, 벽시계 초)."""
    queue = list(range(n_requests))
    records: list[dict] = []

    async def worker():
        while queue:
            i = queue.pop(0)
            records.append(await one_request(http, ep, prompts[i % len(prompts)]))

    t0 = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(min(concurrency, n_requests))))
    return records, time.perf_counter() - t0


async def bench(ep: Endpoint, prompts: list[list[dict]], levels: list[int], requests_per_level: int | None, warmup: int,
                slo: dict, gpu_hourly_usd: float | None, http=None) -> dict:
    import httpx

    own = http is None
    http = http or httpx.AsyncClient(timeout=ep.timeout, limits=httpx.Limits(max_connections=max(levels) + 4))
    w: dict = {}
    try:
        for i in range(warmup):  # 첫 요청(그래프 캡처·캐시 데우기) 영향을 빼되 따로 적는다
            w = await one_request(http, ep, prompts[i % len(prompts)])
        out = []
        for c in levels:
            n = requests_per_level or max(16, 2 * c)
            before = await scrape(http, ep)
            records, wall = await run_level(http, ep, prompts, c, n)
            after = await scrape(http, ep)
            summary = summarize(records, wall, slo, gpu_hourly_usd)
            out.append({"concurrency": c, "summary": summary, "prefix_cache_hit_rate": hit_rate(before, after)})
            print(json.dumps({"label": ep.label, "concurrency": c, "ttft_p95_ms": summary["ttft_ms"]["p95"],
                              "tpot_p95_ms": summary["tpot_ms"]["p95"], "output_tok_per_s": summary["output_tok_per_s"],
                              "goodput_ratio": summary["goodput_ratio"], "errors": summary["errors"]}, ensure_ascii=False), flush=True)
        return {"label": ep.label, "model": ep.model, "structured": ep.structured, "max_tokens": ep.max_tokens,
                "warmup": {"requests": warmup, "last_ttft_ms": _ms(w.get("ttft_s"))}, "levels": out}
    finally:
        if own:
            await http.aclose()


# ----------------------------------------------------------------------------- 실행
def guard(model: str, base_url: str, allow_external: bool) -> str | None:
    if allow_external:
        return None
    if EXTERNAL_MODEL.match(model):
        return f"외부 모델 이름으로 보인다({model})"
    if EXTERNAL_HOST.search(base_url):
        return "유료 외부 API 주소로 보인다"
    return None


def log_mlflow(result: dict) -> None:
    import mlflow  # 선택 의존성

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "http://127.0.0.1:5000"))
    mlflow.set_experiment("llm-serving")
    for run in result["runs"]:
        for lv in run["levels"]:
            sm = lv["summary"]
            with mlflow.start_run(run_name=f"{run['label']}:c{lv['concurrency']}"):
                mlflow.log_params({"label": run["label"], "model": run["model"], "concurrency": lv["concurrency"],
                                   "structured": run["structured"], "split": result["prompts"]["split"],
                                   "fields": result["prompts"]["fields"], "fewshot": result["prompts"]["fewshot"]})
                flat = {"ttft_p50_ms": sm["ttft_ms"]["p50"], "ttft_p95_ms": sm["ttft_ms"]["p95"], "tpot_p50_ms": sm["tpot_ms"]["p50"],
                        "tpot_p95_ms": sm["tpot_ms"]["p95"], "itl_p95_ms": sm["itl_ms"]["p95"], "e2e_p50_s": sm["e2e_s"]["p50"],
                        "e2e_p95_s": sm["e2e_s"]["p95"], "output_tok_per_s": sm["output_tok_per_s"], "goodput_req_per_s": sm["goodput_req_per_s"],
                        "goodput_ratio": sm["goodput_ratio"], "errors": sm["errors"], "cost_per_1m_output_tokens_usd": sm["cost_per_1m_output_tokens_usd"],
                        "prefix_cache_hit_rate": lv.get("prefix_cache_hit_rate")}
                mlflow.log_metrics({k: float(v) for k, v in flat.items() if v is not None})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", help="기본: VLLM_BASE_URL(환경 변수 또는 .env)")
    ap.add_argument("--model", help="기본: VLLM_MODEL")
    ap.add_argument("--label", default="a")
    ap.add_argument("--compare-base-url", help="두 번째 엔드포인트(예: prefix caching 켠 서버)")
    ap.add_argument("--compare-model", help="기본: --model과 같다")
    ap.add_argument("--compare-label", default="b")
    ap.add_argument("--compare-files", nargs=2, type=Path, metavar=("A", "B"), help="저장한 두 결과를 네트워크 없이 견준다")
    ap.add_argument("--concurrency", default="1,4,16")
    ap.add_argument("--requests-per-level", type=int, help="기본: max(16, 2×동시성)")
    ap.add_argument("--warmup", type=int, default=2)
    ap.add_argument("--split", default="test")
    ap.add_argument("--sft-dir", type=Path, default=SFT_V2)
    ap.add_argument("--fields", action="store_true", help="닫힌 필드 목록을 시스템 지시에 붙인다(앞부분이 길어져 캐시 효과가 커진다)")
    ap.add_argument("--fewshot", type=int, default=0)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--structured", default="off", choices=s.STRUCTURED)
    ap.add_argument("--slo-ttft-ms", type=float, default=2000)
    ap.add_argument("--slo-tpot-ms", type=float, default=100)
    ap.add_argument("--slo-e2e-s", type=float)
    ap.add_argument("--gpu-hourly-usd", type=float, help="RunPod GPU 시간당 요금(달러). 주면 출력 100만 토큰당 비용을 낸다")
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--allow-external", action="store_true", help="외부 유료 API 사용을 사람이 승인했을 때만")
    ap.add_argument("--dry-run", action="store_true", help="모델을 부르지 않고 프롬프트 수·길이만 본다")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--mlflow", action="store_true")
    a = ap.parse_args(argv)

    if a.compare_files:
        ra_, rb_ = (json.loads(p.read_text(encoding="utf-8"))["runs"][0] for p in a.compare_files)
        print(json.dumps(compare_runs(ra_, rb_), ensure_ascii=False, indent=2))
        return 0
    prompts = load_prompts(a.split, a.sft_dir, a.fields, a.fewshot)
    lengths = [sum(len(m["content"]) for m in p) for p in prompts]
    prompt_info = {"split": a.split, "sft_dir": a.sft_dir.relative_to(ROOT).as_posix() if a.sft_dir.is_relative_to(ROOT) else str(a.sft_dir),
                   "unique_prompts": len(prompts), "fields": a.fields, "fewshot": a.fewshot,
                   "prompt_chars_mean": round(sum(lengths) / len(lengths)) if lengths else 0,
                   "system_prefix_chars": len(prompts[0][0]["content"]) if prompts else 0}
    if a.dry_run:
        print(json.dumps(prompt_info, ensure_ascii=False))
        return 0
    env = s.load_env()
    base_url, model = a.base_url or env.get("VLLM_BASE_URL"), a.model or env.get("VLLM_MODEL")
    if not (base_url and model):
        print("--base-url·--model(또는 VLLM_BASE_URL·VLLM_MODEL)이 필요하다. --dry-run으로 프롬프트만 볼 수 있다", file=sys.stderr)
        return 2
    targets = [(a.label, base_url, model)]
    if a.compare_base_url:
        targets.append((a.compare_label, a.compare_base_url, a.compare_model or model))
    for _, url, m in targets:
        if why := guard(m, url, a.allow_external):
            print(f"{why}. 승인 없이 부르지 않는다(--allow-external)", file=sys.stderr)
            return 3
    levels = [int(x) for x in a.concurrency.split(",") if x.strip()]
    slo = {"ttft_ms": a.slo_ttft_ms, "tpot_ms": a.slo_tpot_ms, "e2e_s": a.slo_e2e_s}
    schema = s.condition_output_schema(a.fields or s.closed_fields_in(s.ev.read_jsonl(a.sft_dir / "train_all.jsonl")))
    runs = []
    for label, url, m in targets:
        ep = Endpoint(label, url, m, env.get("VLLM_API_KEY"), a.max_tokens, a.structured, schema, a.timeout)
        runs.append(asyncio.run(bench(ep, prompts, levels, a.requests_per_level, a.warmup, slo, a.gpu_hourly_usd)))
    result = {"measured_at": date.today().isoformat(), "tool": "tools/measure_llm_serving.py", "prompts": prompt_info,
              "slo": slo, "gpu_hourly_usd": a.gpu_hourly_usd, "concurrency": levels, "runs": runs,
              "comparison": compare_runs(runs[0], runs[1]) if len(runs) == 2 else None,
              "notes": "ITL은 스트림 조각 간격(조각 하나 ≈ 토큰 하나). 비용은 GPU 시간당 요금 ÷ 처리량으로 계산한 값이고 청구액이 아니다"}
    out = a.out or ROOT / "data" / "eval" / f"llm_serving_{date.today():%Y%m%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    if a.mlflow:
        log_mlflow(result)
    print("저장:", out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else str(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
