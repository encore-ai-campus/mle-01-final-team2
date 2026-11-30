"""공고 질의 에이전트(notice_qa)의 CRAG 단계를 평가한다. 같은 질문·같은 검색기에서 CRAG 판정 방식만 바꿔 전후를 비교한다.

지표
- 근거 선별(evidence): 검색된 후보 공고 가운데 grade가 남긴 공고(=답변 근거로 넘긴 공고)를 예측, 검색 평가셋 v1의
  관련도 1 이상을 정답으로 본 이진 분류. 정밀도·재현율·F1(질문 전체 합산, micro). 판정 없는(qrels에 없는) 공고는 뺀다.
  엄격 버전은 관련도 2만 정답으로 본다. 검색기는 고정이므로 이 점수는 grade·재작성의 차이만 보여 준다.
- 거절(abstain): "근거 없음"으로 답하지 않은 질문을 양성으로 본 이진 분류.
  정답 = 부정 질의(N*)이거나, 검색 후보에 관련 공고(관련도 1 이상)가 하나도 없는 일반 질의.
- 비용: 질문당 지연(p50·p95), 모델 호출 수, 입력·출력 토큰, 단가를 주면 달러 비용.

나누기
- 질의 48개(일반 40·부정 8)를 고정 시드로 개발(dev)·시험(test)으로 나눈다. 개선은 dev만 보고 하고, 최종 비교는 test로 한다.

실행(저장소 루트)
  python tools/eval_crag.py split
  python tools/eval_crag.py run --crag v1 --split dev --out data/eval/crag/v1_dev.json
  python tools/eval_crag.py compare data/eval/crag/v1_test.json data/eval/crag/v2_test.json

모델: agent.llm.load_router()가 .env와 환경변수로 만든 라우터를 쓴다(VLLM_BASE_URL 등). 없으면 규칙만으로 돈다.
DB(Aura·Supabase)는 쓰지 않는다. 정리층 파일만 읽는다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EVAL_DIR = ROOT / "data" / "eval" / "retrieval" / "v1"
OUT_DIR = ROOT / "data" / "eval" / "crag"
SPLIT_FILE = OUT_DIR / "split.json"
SEED = 20261130
TEST_SHARE = 0.4


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def qrels_dir() -> Path:
    """qrels 폴더. RETRIEVAL_QRELS_DIR(예: 보강 v1_1)가 있으면 그것, 없으면 v1. 질의·나누기는 v1 그대로."""
    return Path(os.environ["RETRIEVAL_QRELS_DIR"]) if os.environ.get("RETRIEVAL_QRELS_DIR") else EVAL_DIR


def load_qrels() -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for r in load_jsonl(qrels_dir() / "qrels.jsonl"):
        if r.get("rel") is not None:
            out.setdefault(r["qid"], {})[r["notice_id"]] = int(r["rel"])
    return out


# ---------------------------------------------------------------- 나누기
def make_split() -> dict:
    """일반·부정 질의를 따로 섞어 같은 비율로 나눈다(층화). 시드 고정이라 다시 돌려도 같다."""
    qs = load_jsonl(EVAL_DIR / "queries.jsonl")
    rng = random.Random(SEED)
    split = {"seed": SEED, "test_share": TEST_SHARE, "dev": [], "test": []}
    for kind in ("normal", "negative"):
        ids = sorted(q["qid"] for q in qs if q["kind"] == kind)
        rng.shuffle(ids)
        n_test = round(len(ids) * TEST_SHARE)
        split["test"] += sorted(ids[:n_test])
        split["dev"] += sorted(ids[n_test:])
    return split


# ---------------------------------------------------------------- 비용을 세는 라우터 감싸개
class CountingRouter:
    """LLMRouter를 감싸 모델 호출 수·토큰·걸린 시간을 센다. 판정·생성 동작은 그대로 넘긴다."""

    def __init__(self, inner):
        self.inner = inner
        self.reset()

    def reset(self) -> None:
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.seconds = 0.0
        self.by_role: dict[str, int] = {}

    def _count(self, role: str, usage: dict | None, dt: float) -> None:
        self.calls += 1
        self.seconds += dt
        self.by_role[role] = self.by_role.get(role, 0) + 1
        u = usage or {}
        self.tokens_in += int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        self.tokens_out += int(u.get("completion_tokens") or u.get("output_tokens") or 0)

    async def generate(self, role, messages, schema=None):
        t = time.perf_counter()
        try:
            c = await self.inner.generate(role, messages, schema)
        except Exception:
            self._count(role, None, time.perf_counter() - t)
            raise
        self._count(role, getattr(c, "usage", None), time.perf_counter() - t)
        return c

    async def open_stream(self, role, messages):
        t = time.perf_counter()
        h = await self.inner.open_stream(role, messages)
        if not h.degraded:
            self._count(role, h.usage, time.perf_counter() - t)
        return h

    def __getattr__(self, name):
        return getattr(self.inner, name)


# ---------------------------------------------------------------- 실행
def build(crag: str, use_router: bool):
    from agent.agents.notice_qa import build_notice_qa
    from agent.rag import from_env
    from tools.graphrag.engine import Engine

    eng = Engine()
    retriever = from_env(eng.chunks, eng.bm25)
    router = None
    if use_router:
        from agent.llm import load_router

        router = CountingRouter(load_router())
    meta = lambda nid: eng.by_id.get(nid)
    open_ids = lambda: {n["notice_id"] for n in eng.notices if eng.is_open(n)}
    graph = build_notice_qa(retriever, router, meta, open_ids, crag=crag)
    return graph, router, retriever


async def run_one(graph, question: str) -> dict:
    from agent.agents.notice_qa import run_qa

    retrieved: list[str] = []
    done: dict = {}
    grades: list[dict] = []
    async for ev in run_qa(graph, {"question": question}):
        k = ev.get("type")
        if k == "retrieval":
            retrieved += [c["notice_id"] for c in ev.get("chunks", [])]
        elif k == "grade":
            grades += ev.get("labels", [])
        elif k == "done":
            done = ev
    return {"retrieved": list(dict.fromkeys(retrieved)), "kept": list(dict.fromkeys(done.get("notice_ids", []))),
            "outcome": done.get("outcome"), "reason_code": done.get("reason_code"), "tools_used": done.get("tools_used", []),
            "grades": grades}


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f, 4), "tp": tp, "fp": fp, "fn": fn}


def score(rows: list[dict], qrels: dict[str, dict[str, int]]) -> dict:
    ev = {"loose": [0, 0, 0], "strict": [0, 0, 0]}
    ab = [0, 0, 0]  # 양성 = 거절
    unjudged = 0
    for r in rows:
        labels = qrels.get(r["qid"], {})
        kept = set(r["kept"])
        for nid in r["retrieved"]:
            if nid not in labels:
                unjudged += 1
                continue
            for name, th in (("loose", 1), ("strict", 2)):
                gold, pred = labels[nid] >= th, nid in kept
                ev[name][0] += gold and pred
                ev[name][1] += (not gold) and pred
                ev[name][2] += gold and not pred
        any_rel = any(labels.get(n, 0) >= 1 for n in r["retrieved"])
        gold_abstain = r["kind"] == "negative" or not any_rel
        pred_abstain = r["reason_code"] == "NO_EVIDENCE"
        ab[0] += gold_abstain and pred_abstain
        ab[1] += (not gold_abstain) and pred_abstain
        ab[2] += gold_abstain and not pred_abstain
    return {"evidence": prf(*ev["loose"]), "evidence_strict": prf(*ev["strict"]), "abstain": prf(*ab),
            "unjudged_candidates": unjudged}


def cost_block(rows: list[dict], price_in: float | None, price_out: float | None) -> dict:
    lat = [r["seconds"] for r in rows]
    tin, tout = sum(r["tokens_in"] for r in rows), sum(r["tokens_out"] for r in rows)
    out = {"queries": len(rows), "latency_p50_s": round(statistics.median(lat), 3) if lat else None,
           "latency_p95_s": round(sorted(lat)[max(0, int(len(lat) * 0.95) - 1)], 3) if lat else None,
           "llm_calls": sum(r["llm_calls"] for r in rows), "tokens_in": tin, "tokens_out": tout,
           "tokens_per_query": round((tin + tout) / len(rows), 1) if rows else 0}
    if price_in is not None and price_out is not None:  # 단가: 100만 토큰당 달러
        usd = tin / 1e6 * price_in + tout / 1e6 * price_out
        out.update(usd_total=round(usd, 5), usd_per_1k_queries=round(usd / len(rows) * 1000, 4) if rows else 0)
    return out


async def run(args) -> dict:
    split = json.loads(SPLIT_FILE.read_text(encoding="utf-8"))
    ids = set(split[args.split]) if args.split != "all" else set(split["dev"] + split["test"])
    queries = [q for q in load_jsonl(EVAL_DIR / "queries.jsonl") if q["qid"] in ids]
    if args.limit:
        queries = queries[: args.limit]
    graph, router, retriever = build(args.crag, not args.no_router)
    qrels = load_qrels()
    rows = []
    for q in queries:
        if router is not None:
            router.reset()
        t = time.perf_counter()
        res = await run_one(graph, q["query"])
        dt = time.perf_counter() - t
        rows.append({"qid": q["qid"], "kind": q["kind"], "query": q["query"], **res, "seconds": round(dt, 3),
                     "llm_calls": router.calls if router else 0, "tokens_in": router.tokens_in if router else 0,
                     "tokens_out": router.tokens_out if router else 0, "by_role": dict(router.by_role) if router else {}})
        print(f"{q['qid']} {res['outcome']:<9} kept={len(res['kept'])}/{len(res['retrieved'])} {dt:.2f}s", flush=True)
    return {"crag": args.crag, "split": args.split, "retrieval_mode": "hybrid" if retriever.dense_ready else "bm25",
            "router": not args.no_router, "metrics": score(rows, qrels), "cost": cost_block(rows, args.price_in, args.price_out),
            "rows": rows}


def aggregate(results: list[dict]) -> dict:
    """같은 설정을 여러 번 돌린 결과 → 지표 평균·표준편차와 흔들림(실행마다 거절 여부가 바뀐 질의 비율)."""
    keys = [("evidence", "f1"), ("evidence", "precision"), ("evidence", "recall"), ("evidence_strict", "f1"),
            ("abstain", "f1"), ("abstain", "precision"), ("abstain", "recall")]
    mean, sd = {}, {}
    for blk, k in keys:
        xs = [r["metrics"][blk][k] for r in results]
        mean.setdefault(blk, {})[k] = round(statistics.mean(xs), 4)
        sd.setdefault(blk, {})[k] = round(statistics.pstdev(xs), 4) if len(xs) > 1 else 0.0
    by_q: dict[str, list] = {}
    for r in results:
        for row in r["rows"]:
            by_q.setdefault(row["qid"], []).append((row["reason_code"] == "NO_EVIDENCE", frozenset(row["kept"])))
    flips = sorted(q for q, xs in by_q.items() if len({a for a, _ in xs}) > 1)
    kept_flip = sorted(q for q, xs in by_q.items() if len({k for _, k in xs}) > 1)
    return {"repeat": len(results), "mean": mean, "sd": sd,
            "stability": {"abstain_flip_share": round(len(flips) / len(by_q), 4) if by_q else 0.0, "abstain_flip_qids": flips,
                          "kept_change_share": round(len(kept_flip) / len(by_q), 4) if by_q else 0.0}}


def compare(paths: list[str]) -> None:
    runs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    print(f"{'지표':<22}" + "".join(f"{r['crag'] + '/' + r['split']:>16}" for r in runs))
    lines = [("근거 F1", "evidence", "f1"), ("근거 정밀도", "evidence", "precision"), ("근거 재현율", "evidence", "recall"),
             ("근거 F1(엄격)", "evidence_strict", "f1"), ("거절 F1", "abstain", "f1"), ("거절 정밀도", "abstain", "precision"),
             ("거절 재현율", "abstain", "recall")]
    for label, k, m in lines:
        print(f"{label:<22}" + "".join(f"{r['metrics'][k][m]:>16.3f}" for r in runs))
    for label, k in (("지연 p50(초)", "latency_p50_s"), ("지연 p95(초)", "latency_p95_s"), ("모델 호출", "llm_calls"),
                     ("토큰/질문", "tokens_per_query"), ("비용 USD/1천 질문", "usd_per_1k_queries")):
        print(f"{label:<22}" + "".join(f"{r['cost'].get(k, '-')!s:>16}" for r in runs))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("split")
    r = sub.add_parser("run")
    r.add_argument("--crag", default="v1", choices=["v1", "v2"])
    r.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    r.add_argument("--out", required=True)
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--no-router", action="store_true", help="모델 없이(규칙만) 돌린다")
    r.add_argument("--price-in", type=float, default=None, help="입력 100만 토큰당 달러")
    r.add_argument("--price-out", type=float, default=None, help="출력 100만 토큰당 달러")
    c = sub.add_parser("compare")
    c.add_argument("paths", nargs="+")
    a = ap.parse_args()
    if a.cmd == "split":
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        s = make_split()
        SPLIT_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"dev {len(s['dev'])} · test {len(s['test'])} → {SPLIT_FILE.relative_to(ROOT)}")
    elif a.cmd == "run":
        out = asyncio.run(run(a))
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        m = out["metrics"]
        print(json.dumps({"evidence": m["evidence"], "abstain": m["abstain"], "cost": out["cost"]}, ensure_ascii=False))
    else:
        compare(a.paths)


if __name__ == "__main__":
    main()
