"""공고 질의 v1 근거 기준값(DENSE_MIN) 격자 측정.

v1(규칙 판정)은 하이브리드 검색에서 벡터 유사도가 DENSE_MIN 이상인 청크만 근거로 본다(agent/agents/notice_qa.py).
근거가 없으면 한 번 재작성(모델)해 다시 찾고, 그래도 없으면 거절한다. 이 흐름을 기준값만 바꿔 흉내 낸다.

질문마다 검색 1차 결과, 재작성 문장(모델 1번), 2차 결과를 한 번만 받아 두고, 기준값마다 답·거절을 다시 계산한다.
재작성은 실제로는 1차에서 근거가 없을 때만 일어나지만, 문장은 기준값과 무관하므로 미리 받아 둬도 결과가 같다.
답 글은 만들지 않는다(답할지·거절할지와 넘기는 근거만 본다).

쓰는 법(저장소 루트):
  python tools/dense_min_sweep.py collect --out <raw.json>       # 검색·재작성(모델 약 48번, 임베딩 약 96번)
  python tools/dense_min_sweep.py sweep --raw <raw.json> --out <summary.json>
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GRID = [round(0.30 + 0.02 * i, 2) for i in range(21)]  # 0.30 ~ 0.70
CURRENT = 0.44  # 운영값(agent/agents/notice_qa.py DENSE_MIN, 2026-12-14)


# ---------------------------------------------------------------- 계산(모델·검색 없음, 시험 대상)
def decide(row: dict, t: float, max_context: int = 6) -> dict:
    """한 질문을 기준값 t로 판정한다. row: {"pass1": [{"notice_id","dense"}...], "pass2": [...], "mode1", "mode2"}."""
    def relevant(hits, mode):
        if mode != "hybrid":  # 벡터가 없으면 v1은 낱말 겹침으로 본다. 이 측정은 하이브리드만 다룬다
            return []
        return [h for h in hits if (h.get("dense") or 0) >= t][:max_context]

    rel = relevant(row["pass1"], row.get("mode1"))
    rewritten = False
    if not rel:
        rewritten = True
        rel = relevant(row.get("pass2", []), row.get("mode2"))
    kept = list(dict.fromkeys(h["notice_id"] for h in rel))
    return {"answered": bool(rel), "rewritten": rewritten, "kept": kept}


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0}


def evaluate(rows: list[dict], qrels: dict[str, dict[str, int]], t: float) -> dict:
    """기준값 t에서의 거절·근거 지표. 거절은 부정 질의를 양성으로 본다."""
    tp = fp = fn = 0
    normal = negative = false_abstain = rewrites = 0
    ev_tp = ev_fp = ev_fn = 0
    for row in rows:
        d = decide(row, t)
        neg = row["kind"] == "negative"
        abstain = not d["answered"]
        rewrites += d["rewritten"]
        if neg:
            negative += 1
            tp += abstain
            fn += not abstain
        else:
            normal += 1
            fp += abstain
            false_abstain += abstain
            gold = {n for n, r in qrels.get(row["qid"], {}).items() if r >= 1}
            kept = set(d["kept"])
            ev_tp += len(kept & gold)
            ev_fp += len(kept - gold)
            ev_fn += len(gold - kept) if d["answered"] else len(gold)
    return {"t": t, "questions": len(rows), "normal": normal, "negative": negative,
            "abstain": prf(tp, fp, fn), "correct_abstain": tp, "missed_abstain": fn,
            "false_abstain": false_abstain, "false_abstain_rate": round(false_abstain / normal, 4) if normal else 0.0,
            "rewrite_rate": round(rewrites / len(rows), 4) if rows else 0.0,
            "evidence": prf(ev_tp, ev_fp, ev_fn)}


def pick(results: list[dict], max_false_abstain: float = 0.05) -> dict:
    """거절 F1이 가장 높은 값. 같으면 정상 질문 잘못 거절이 적은 값, 그다음 근거 F1, 그다음 현재값에 가까운 값."""
    ok = [r for r in results if r["false_abstain_rate"] <= max_false_abstain] or results
    return max(ok, key=lambda r: (r["abstain"]["f1"], -r["false_abstain_rate"], r["evidence"]["f1"], -abs(r["t"] - CURRENT)))


def sweep(raw: dict, qrels: dict[str, dict[str, int]], split: dict) -> dict:
    rows = raw["rows"]
    by = {name: [r for r in rows if r["qid"] in set(split[name])] for name in ("dev", "test")}
    by["all"] = rows
    grid = {name: [evaluate(rs, qrels, t) for t in GRID] for name, rs in by.items()}
    best = pick(grid["dev"])
    at = lambda name, t: next(r for r in grid[name] if r["t"] == t)
    return {"meta": raw.get("meta", {}), "grid": grid, "chosen_on_dev": best["t"],
            "compare": {name: {"current": at(name, CURRENT), "chosen": at(name, best["t"])} for name in ("dev", "test", "all")},
            "dense_top1": {r["qid"]: {"kind": r["kind"], "pass1": max((h.get("dense") or 0) for h in r["pass1"]) if r["pass1"] else 0,
                                      "pass2": max((h.get("dense") or 0) for h in r.get("pass2", [])) if r.get("pass2") else 0}
                           for r in rows}}


# ---------------------------------------------------------------- 수집(검색·모델)
def _paths():
    sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


class _LocalST:
    """ft-nat 질의 임베딩을 로컬 sentence-transformers로(HF 캐시 전용, 내려받지 않음). 운영 임베딩 서버와 같은 모델·접두어."""

    def __init__(self, model_id: str, query_prefix: str):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        from sentence_transformers import SentenceTransformer

        self.cfg = type("Cfg", (), {"query_prefix": query_prefix, "doc_prefix": ""})()
        self.model = SentenceTransformer(model_id, device="cpu")

    def embed(self, texts, prefix: str = "") -> list[list[float]]:
        return self.model.encode([prefix + t for t in texts], normalize_embeddings=True).tolist()


def _ftnat_retriever(eng):
    """운영 검색(ft-nat 768, RRF k=30, w_bm25=1, w_dense=8)을 로컬에서: 청크 벡터는 embedding_compare 캐시, 질의는 로컬 모델."""
    import numpy as np

    from agent.rag.dense import DenseIndex
    from agent.rag.hybrid import HybridRetriever

    d = ROOT / "data/eval/embedding_compare/embeddinggemma-2-ft-nat"
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    dense = DenseIndex(json.loads((d / "ids.json").read_text(encoding="utf-8")), np.load(d / "vectors.npy"), {"dim": meta["dim"]})
    emb = _LocalST("blanden77/jiwongak-embeddinggemma-2-ft-nat", meta["query_prefix"])
    return HybridRetriever(eng.chunks, eng.bm25, dense, emb, k=30, w_bm25=1.0, w_dense=8.0)


async def collect(out: Path, embed: str = "openai") -> dict:
    _paths()
    os.environ.setdefault("LLM_ALLOW_EXTERNAL_ANSWER", "1")
    import eval_crag as ec
    from silver_labels import load_key

    from agent.agents.notice_qa import REWRITE_SYSTEM, TOP_K, rail_hits, rule_rewrite
    from agent.llm import load_router
    from agent.rag.dense import DenseIndex
    from agent.rag.embedder import EmbedConfig, Embedder
    from agent.rag.hybrid import HybridRetriever
    from tools.graphrag.engine import Engine

    eng = Engine()
    if embed == "ftnat":  # 명세 G6(2026-12-14): 운영 임베딩(ft-nat)으로 다시 잰다
        retr = _ftnat_retriever(eng)
    else:
        key = load_key()
        cfg = EmbedConfig("https://api.openai.com/v1", "text-embedding-3-small", key, 512, ROOT / "data" / "index")
        dense = DenseIndex.load(cfg.index_path)
        if not key or dense is None:
            raise SystemExit("임베딩 키나 벡터 색인이 없어 하이브리드 검색을 할 수 없다")
        retr = HybridRetriever(eng.chunks, eng.bm25, dense, Embedder(cfg))
    router = ec.CountingRouter(load_router())
    allowed = {n["notice_id"] for n in eng.notices if eng.is_open(n)}
    queries = ec.load_jsonl(ec.EVAL_DIR / "queries.jsonl")

    def view(res):
        hits, _ = rail_hits(res["hits"])
        return [{"chunk_id": h["chunk"]["chunk_id"], "notice_id": h["chunk"]["notice_id"], "dense": h.get("dense")} for h in hits]

    rows = []
    for q in queries:
        r1 = retr.search_detailed(q["query"], allowed, TOP_K)
        try:
            c = await router.generate("route", [{"role": "system", "content": REWRITE_SYSTEM}, {"role": "user", "content": q["query"]}])
            new = (c.text or "").strip().splitlines()[0].strip(' "\'') if c.text else None
        except Exception:
            new = None
        new = new or rule_rewrite(q["query"])
        if new == q["query"]:
            new = rule_rewrite(q["query"]) + " 공고"
        r2 = retr.search_detailed(new[:200], allowed, TOP_K)
        rows.append({"qid": q["qid"], "kind": q["kind"], "query": q["query"], "rewrite": new[:200],
                     "mode1": r1["mode"], "mode2": r2["mode"], "pass1": view(r1), "pass2": view(r2)})
    raw = {"meta": {"questions": len(rows), "top_k": TOP_K, "allowed_open_notices": len(allowed),
                    "llm_calls": getattr(router, "calls", None), "data": "cleaned LATEST(로컬)", "embed": embed}, "rows": rows}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    return raw


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--out", required=True)
    c.add_argument("--embed", choices=["openai", "ftnat"], default="openai", help="ftnat: 운영 임베딩(로컬 모델+청크 벡터 캐시)")
    s = sub.add_parser("sweep")
    s.add_argument("--raw", required=True)
    s.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "collect":
        raw = asyncio.run(collect(Path(a.out), a.embed))
        print(f"질문 {raw['meta']['questions']}개 수집, 모델 호출 {raw['meta']['llm_calls']}")
        return
    _paths()
    import eval_crag as ec

    res = sweep(json.loads(Path(a.raw).read_text(encoding="utf-8")), ec.load_qrels(), json.loads(ec.SPLIT_FILE.read_text(encoding="utf-8")))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in ("dev", "test", "all"):
        cur, ch = res["compare"][name]["current"], res["compare"][name]["chosen"]
        print(f"[{name}] 현재 {CURRENT}: 거절F1 {cur['abstain']['f1']} 잘못거절 {cur['false_abstain_rate']} 근거F1 {cur['evidence']['f1']}"
              f" | 고른 {ch['t']}: 거절F1 {ch['abstain']['f1']} 잘못거절 {ch['false_abstain_rate']} 근거F1 {ch['evidence']['f1']}")


if __name__ == "__main__":
    main()
