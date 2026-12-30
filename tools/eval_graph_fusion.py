#!/usr/bin/env python3
"""하이브리드 검색(BM25+벡터 RRF)에 그래프 신호를 셋째 순위로 섞으면 nDCG가 바뀌는지 잰다(오프라인, 읽기 전용).

강사 피드백(2026-12-11) 다음 주 목표 '하이브리드 검색(벡터 DB + 그래프 연계)'과 명세 G3·G4의 측정.

그래프 신호
- 질문에서 찾는 것(모두 그래프에 있는 이름만, 추측 없음):
  - 개념: 그래프 Concept 이름(지역 제외)과 별칭 사전(data/ref/concept_aliases_v0.1.json)의 표기가 질문에 그대로 나오면
  - 지역: 시도 표기(tools/graphrag/region_filter.sidos_in_text)
  - 지원 분야: SupportCategory 이름을 'ㆍ·()/'로 나눈 낱말(2글자 이상)이 질문에 나오면
- 공고 쪽: 로컬 그래프(data/graph/nodes·edges.jsonl)의 공고 → 요건 → 조건 → 개념(ABOUT), 공고 → 분야(IN_SUPPORT_CATEGORY).
  지역은 조건 지역이 질문 시도이거나 그 하위(WITHIN)면 맞음으로 본다.
- 공고 점수 = 맞은 신호 종류 수(개념·지역·분야, 0~3). 0보다 큰 공고를 (점수 내림차순, 기본 순위)로 줄 세워 셋째 순위 목록으로 쓴다.
  RRF 점수 = 기본 RRF + w_graph / (k + 그래프 순위). 질문에서 아무것도 못 찾으면 기본 순위 그대로다.

기본 검색은 운영 설정(config/models.yaml: ft-nat 768, k=30, w_bm25=1, w_dense=8)을 그대로 쓴다. 질의 벡터는 미리 잰 캐시
(data/eval/embedding_compare/embeddinggemma-2-ft-nat)를 쓰므로 네트워크가 필요 없다.

사용: python tools/eval_graph_fusion.py [--qrels-dir data/eval/retrieval/v1_4_ftnat] [--weights 0,0.5,1,2,4] [--out 결과.json]
가중치를 질의 100개에서 고르면 과적합이라, 결과 파일에 5겹 교차검증(가중치를 접힘 밖에서 고름) 값도 같이 남긴다.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
if __package__:
    from .retrieval_artifacts import candidate_rows, commit_sha, file_identity
else:
    from retrieval_artifacts import candidate_rows, commit_sha, file_identity

CACHE = ROOT / "data/eval/embedding_compare"
MODEL = "embeddinggemma-2-ft-nat"
PROD = {"k": 30, "w_bm25": 1.0, "w_dense": 8.0}
from agent.rag.graph_boost import GraphIndex, fuse, jsonl  # 운영과 같은 구현을 잰다


class OnnxCrossEncoder:
    """로컬 ONNX cross-encoder 채점기(평가용). 내려받지 않고 HF 캐시 스냅샷의 onnx/model.onnx와 tokenizer.json만 읽는다.
    운영 리랭커(agent/rag/rerank.py, sentence-transformers)와 같은 모델의 첫 로짓을 점수로 쓴다."""

    def __init__(self, model_id: str, max_length: int = 512):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        snaps = sorted((Path.home() / ".cache/huggingface/hub" / f"models--{model_id.replace('/', '--')}" / "snapshots").glob("*/onnx/model.onnx"))
        if not snaps:
            raise FileNotFoundError(f"{model_id}: 로컬 ONNX 없음")
        d = snaps[-1].parents[1]
        self.name = model_id
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.enable_truncation(max_length)
        self.tok.enable_padding()
        self.sess = ort.InferenceSession(str(snaps[-1]), providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def score(self, query: str, texts: list[str]) -> list[float]:
        import numpy as np

        enc = self.tok.encode_batch([(query, t) for t in texts])
        feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
        out = self.sess.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
        return [float(x) for x in out.reshape(len(texts), -1)[:, 0]]


def cv_pick(per: dict[float, dict[str, float]], folds: int = 5, repeats: int = 20, seed: int = 0) -> dict:
    """가중치를 접힘 밖 평균으로 고르고 접힘 안 nDCG를 모은다(과적합을 뺀 추정)."""
    qids = sorted(next(iter(per.values())))
    rng = random.Random(seed)
    vals, picks = [], defaultdict(int)
    for _ in range(repeats):
        rng.shuffle(qids)
        for f in range(folds):
            test = set(qids[f::folds])
            train = [q for q in qids if q not in test]
            best = max(per, key=lambda w: (sum(per[w][q] for q in train), -w))
            picks[best] += 1
            vals += [per[best][q] for q in test]
    return {"ndcg@10_cv": round(sum(vals) / len(vals), 4), "picked": dict(sorted(picks.items()))}


def run(qrels_dir: Path, weights: list[float], pool_out: Path | None = None, pool_k: int = 10, rerank_model: str | None = None,
        rerank_backend: str | None = None, details_out: Path | None = None) -> dict:
    import numpy as np
    from embedding_compare import QueryVecs, mrr, paired_diff
    from graphrag import concept_aliases
    from graphrag.engine import Engine
    from graphrag.region_filter import sidos_in_text
    from retrieval_eval import _mean, metrics, notice_rank

    from agent.rag.dense import DenseIndex
    from agent.rag.hybrid import HybridRetriever

    eng = Engine()
    from graphrag import cleaned
    snapshot_id = (cleaned.CLEANED / "LATEST").read_text(encoding="utf-8").strip()
    open_ids = {n["notice_id"] for n in eng.notices if eng.is_open(n)}
    queries = [q for q in jsonl(CACHE / "queries.jsonl") if q["kind"] == "normal"]
    qrels: dict[str, dict] = {}
    for r in jsonl(qrels_dir / "qrels.jsonl"):
        qrels.setdefault(r["qid"], {})[r["notice_id"]] = r["rel"]
    d = CACHE / MODEL
    ids = json.loads((d / "ids.json").read_text(encoding="utf-8"))
    qids = json.loads((d / "qids.json").read_text(encoding="utf-8"))
    qv = np.load(d / "qvecs.npy")
    order = {qid: i for i, qid in enumerate(qids)}
    dense = DenseIndex(ids, np.load(d / "vectors.npy"), json.loads((d / "meta.json").read_text(encoding="utf-8")))
    qmap = QueryVecs([q["query"] for q in queries], np.vstack([qv[order[q["qid"]]] for q in queries]))
    hy = HybridRetriever(eng.chunks, eng.bm25, dense, qmap, **PROD)
    aliases = {a: cid for a, cid in concept_aliases.spec()["aliases"].items() if cid}
    g = GraphIndex(jsonl(ROOT / "data/graph/nodes.jsonl"), jsonl(ROOT / "data/graph/edges.jsonl"), aliases)

    reranker = None
    if rerank_model:  # 명세 G4: ft-nat 기준 리랭커 재측정. 로컬에 받아 둔 모델만 쓴다(내려받지 않음)
        from agent.rag.rerank import RERANK_POOL, CrossEncoderReranker, rerank_hits
        reranker = OnnxCrossEncoder(rerank_model) if rerank_backend == "onnx" else CrossEncoderReranker(rerank_model)
    labels = [str(w) for w in weights] + ([f"{w}+rerank" for w in weights] if reranker else [])
    per_w: dict[str, dict[str, float]] = {k: {} for k in labels}
    agg: dict[str, list[dict]] = {k: [] for k in labels}
    rerank_ms: list[float] = []
    found, pool = {}, {}
    detail_rows: list[dict] = []
    actual_modes: dict[str, int] = defaultdict(int)
    fallback_qids: list[str] = []
    search_ms: list[float] = []

    def record(label: str, qid: str, ranked: list[str]) -> None:
        m = metrics(ranked, qrels.get(qid, {}))
        m["mrr"] = mrr(ranked, qrels.get(qid, {}))
        agg[label].append(m)
        if m["ndcg@10"] is not None:
            per_w[label][qid] = m["ndcg@10"]

    for q in queries:
        search_started = time.perf_counter()
        search = hy.search_detailed(q["query"], open_ids, top=200)
        search_ms.append((time.perf_counter() - search_started) * 1000)
        actual_modes[search.get("mode", "unobserved")] += 1
        if search.get("mode") == "bm25":
            fallback_qids.append(q["qid"])
        base = [(row["score"], row["chunk"]) for row in search["hits"]]
        ent = g.entities(q["query"], sidos_in_text(q["query"], eng.rg))
        found[q["qid"]] = {"query": q["query"], **{k: sorted(g.concept_name.get(x, x) for x in v) for k, v in ent.items()}}
        for w in weights:
            fused = fuse(base, g, ent, w, PROD["k"])
            ranked = [n for n, _ in notice_rank(fused, 50)]
            record(str(w), q["qid"], ranked)
            # 기본·그래프 순위 상위 공고 중 판정 없는 것(판정 보강 풀). 기본 쪽도 넣어야 비교가 공정하다
            for rank, nid in enumerate(ranked[:pool_k], 1):
                if nid not in qrels.get(q["qid"], {}):
                    r = pool.setdefault((q["qid"], nid), {"qid": q["qid"], "notice_id": nid, "found_by": ["graph_fusion"]})
                    r["best_rank"] = min(r.get("best_rank", rank), rank)
            if details_out:
                detail_rows.extend(candidate_rows(
                    qid=q["qid"], graph_weight=w, base_hits=base, fused_hits=fused,
                    final_hits=fused, reranked_hits=None, rerank_status="not_requested",
                    evaluation_arm=str(w), search_mode=search.get("mode", "unobserved"),
                    fallback_status="bm25_fallback" if search.get("mode") == "bm25" else "none",
                ))
            if reranker:  # 운영과 같이 상위 RERANK_POOL 청크만 다시 매기고 나머지는 뒤에 그대로 둔다
                t = time.perf_counter()
                head = rerank_hits(reranker, q["query"], [{"chunk": c, "score": sc} for sc, c in fused[:RERANK_POOL]], RERANK_POOL)
                rerank_ms.append((time.perf_counter() - t) * 1000)
                rr = [(len(head) - i, h["chunk"]) for i, h in enumerate(head)] + [(-1.0, c) for _, c in fused[RERANK_POOL:]]
                record(f"{w}+rerank", q["qid"], [n for n, _ in notice_rank(rr, 50)])
                if details_out:
                    rerank_status = "scored" if head and all("rerank" in row for row in head) else ("fallback" if head else "empty_pool")
                    detail_rows.extend(candidate_rows(
                        qid=q["qid"], graph_weight=w, base_hits=base, fused_hits=fused,
                        final_hits=rr, reranked_hits=head, rerank_status=rerank_status,
                        evaluation_arm=f"{w}+rerank", search_mode=search.get("mode", "unobserved"),
                        fallback_status="bm25_fallback" if search.get("mode") == "bm25" else "none",
                    ))
    res = {}
    for k in labels:
        res[k] = {m: _mean([x[m] for x in agg[k]]) for m in ("ndcg@10", "recall@5", "mrr", "unjudged@10")}
        if k != labels[0]:
            res[k]["ndcg@10_diff_vs_base"] = paired_diff(per_w[k], per_w[labels[0]])
    if pool_out:
        pool_out.mkdir(parents=True, exist_ok=True)
        rows = sorted(pool.values(), key=lambda r: (r["qid"], r["notice_id"]))
        (pool_out / "pool_new.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    with_signal = [qid for qid, f in found.items() if f["concepts"] or f["regions"] or f["cats"]]
    run_metadata = {
        "commit_sha": commit_sha(ROOT),
        "evaluation_path": "offline_hybrid_graph_fusion",
        "query_ids": [q["qid"] for q in queries],
        "query_set": file_identity(CACHE / "queries.jsonl", ROOT),
        "qrels": file_identity(qrels_dir / "qrels.jsonl", ROOT),
        "data_snapshot_id": snapshot_id or None,
        "embedding_cache_meta": file_identity(d / "meta.json", ROOT),
        "embedding_model": {"cache_id": MODEL, "model": meta.get("model"), "dim": meta.get("dim"),
                            "status": "observed" if meta.get("model") and meta.get("dim") else "unobserved"},
        "graph_nodes": file_identity(ROOT / "data/graph/nodes.jsonl", ROOT),
        "graph_edges": file_identity(ROOT / "data/graph/edges.jsonl", ROOT),
        "search": {"candidate_pool": 200, "top_k": 50, "actual_modes": dict(actual_modes),
                   "dense_ready": bool(hy.dense_ready), "fallback_qids": fallback_qids,
                   "fallback_count": len(fallback_qids)},
        "rrf": dict(PROD),
        "graph_boost": {"implementation": "local_graph_fusion", "weights": weights},
        "reranker": {"configured": bool(rerank_model), "model": rerank_model,
                     "backend": rerank_backend or ("sentence_transformers" if rerank_model else None),
                     "pool": 30 if rerank_model else None},
        "latency_ms": {"search_p50": sorted(search_ms)[len(search_ms) // 2] if search_ms else None,
                       "rerank_p50": sorted(rerank_ms)[len(rerank_ms) // 2] if rerank_ms else None},
    }
    if details_out:
        details_out.parent.mkdir(parents=True, exist_ok=True)
        with details_out.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps({"record_type": "run_metadata", **run_metadata}, ensure_ascii=False) + "\n")
            for row in detail_rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"measured_at": date.today().isoformat(), "qrels": str(qrels_dir.relative_to(ROOT)), "model": MODEL, "rrf": PROD,
            "queries": len(queries), "queries_with_graph_signal": len(with_signal), "weights": res,
            "cv": cv_pick({w: per_w[str(w)] for w in weights}), "reranker": rerank_model,
            "rerank_ms_p50": sorted(rerank_ms)[len(rerank_ms) // 2] if rerank_ms else None,
            "run_metadata": run_metadata, "details_path": str(details_out) if details_out else None,
            "entities": found}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qrels-dir", type=Path, default=ROOT / "data/eval/retrieval/v1_4_ftnat")
    ap.add_argument("--weights", default="0,0.5,1,2,4,8")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--pool-out", type=Path, help="그래프 융합 상위 --pool-k 안의 판정 없는 쌍을 이 폴더 pool_new.jsonl로(embedding_compare.py augment --step judge가 읽는다)")
    ap.add_argument("--pool-k", type=int, default=10)
    ap.add_argument("--rerank-backend", default=None, help="onnx: 로컬에 ONNX 가중치만 있을 때")
    ap.add_argument("--rerank", default=None, help="로컬 cross-encoder 이름(예: BAAI/bge-reranker-v2-m3). 주면 각 가중치에 +rerank 결과도 잰다")
    ap.add_argument("--details-out", type=Path, default=None, help="선택적 후보별 JSONL(질의 원문과 chunk text는 저장하지 않음)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    weights = [float(x) for x in a.weights.split(",")]
    if weights[0] != 0:
        weights = [0.0, *weights]
    rep = run(a.qrels_dir.resolve(), weights, a.pool_out, a.pool_k, a.rerank, a.rerank_backend, a.details_out)
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "entities"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
