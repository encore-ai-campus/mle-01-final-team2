#!/usr/bin/env python3
"""RRF 적용 전·후 검색 비교(오프라인, CPU, 읽기 전용). 강사 피드백 'RRF Ranking 적용 전과 후의 검색 성능 비교'.

같은 질의·같은 정답(qrels)·같은 모집 중 공고 범위에서 네 갈래를 잰다.
- bm25: BM25만(운영 BM25, 상위 200 청크)
- dense: 벡터만(ft-nat 768, 미리 잰 청크·질의 벡터 캐시, 상위 200 청크)
- rrf: BM25 + 벡터 RRF(운영 설정 k=30, 가중치 1:8. agent/rag/hybrid.HybridRetriever 그대로)
- rrf+graph: rrf에 그래프 신호(운영 RAG_GRAPH_BOOST=4, agent/rag/graph_boost.fuse 그대로, 로컬 그래프 파일)

청크 순위 → 공고 순위(공고마다 가장 좋은 청크)로 바꿔 잰다. 판정 없는 공고는 순위에서 빼고 잰다(retrieval_eval.metrics와 같은 규칙).
지표: nDCG@10, Recall@5/10/20, MRR, 판정 없음@10. 갈래끼리 질의별 짝 차이와 부트스트랩 95% 구간(embedding_compare.paired_diff).
모델 호출·네트워크·DB 쓰기는 없다.

사용: python tools/eval_rrf_arms.py [--data-root 본 체크아웃] [--qrels-dir .../v1_5_graph] [--graph-weight 4] [--out 결과.json]
--data-root: 추적하지 않는 data/(정리층·벡터 캐시·그래프 파일·qrels)가 다른 체크아웃에 있을 때(예: 작업 트리에서 돌릴 때).
코드는 이 저장소 것을 쓰고, 데이터만 그쪽에서 읽는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

MODEL = "embeddinggemma-2-ft-nat"
PROD = {"k": 30, "w_bm25": 1.0, "w_dense": 8.0}  # config/models.yaml ft-nat rrf
ARMS = ("bm25", "dense", "rrf", "rrf+graph")
METRICS = ("ndcg@10", "recall@5", "recall@10", "recall@20", "mrr", "unjudged@10")
PAIRS = (("dense", "bm25"), ("rrf", "bm25"), ("rrf", "dense"), ("rrf+graph", "rrf"), ("rrf+graph", "dense"))


def recall_at(ranked: list[str], qrel: dict[str, int | None], k: int) -> float | None:
    """판정 없는 공고를 뺀 순위의 앞 k개에 든 관련(rel>=1) 공고 비율. 관련 공고가 없으면 None."""
    rel = {n for n, r in qrel.items() if r is not None and r >= 1}
    if not rel:
        return None
    cond = [n for n in ranked if qrel.get(n) is not None]
    return sum(1 for n in cond[:k] if n in rel) / len(rel)


def score_query(ranked: list[str], qrel: dict[str, int | None]) -> dict:
    from embedding_compare import mrr
    from retrieval_eval import metrics

    if not any(r is not None for r in qrel.values()):  # 판정이 하나도 없는 질의는 모든 지표에서 뺀다(판정 없음@10 포함)
        return dict.fromkeys(METRICS)
    m = metrics(ranked, qrel)
    return {"ndcg@10": m["ndcg@10"], "recall@5": m["recall@5"], "recall@10": recall_at(ranked, qrel, 10),
            "recall@20": recall_at(ranked, qrel, 20), "mrr": mrr(ranked, qrel), "unjudged@10": m["unjudged@10"]}


def summarize(per: dict[str, dict[str, dict]]) -> dict:
    """per[arm][qid] = 질의별 지표 → 갈래별 평균과 짝 차이."""
    from embedding_compare import paired_diff
    from retrieval_eval import _mean

    out = {"arms": {}, "paired": {}}
    for arm, rows in per.items():
        out["arms"][arm] = {m: _mean([r[m] for r in rows.values()]) for m in METRICS}
        out["arms"][arm]["n_scored"] = sum(1 for r in rows.values() if r["ndcg@10"] is not None)
    for a, b in PAIRS:
        if a in per and b in per:
            out["paired"][f"{a} - {b}"] = {m: paired_diff({q: r[m] for q, r in per[a].items()}, {q: r[m] for q, r in per[b].items()})
                                           for m in ("ndcg@10", "recall@10", "recall@20", "mrr")}
    return out


def run(data_root: Path, qrels_dir: Path, graph_weight: float) -> dict:
    import numpy as np
    from embedding_compare import QueryVecs
    from graphrag import cleaned, concept_aliases
    from graphrag.engine import Engine
    from graphrag.region_filter import sidos_in_text
    from retrieval_eval import notice_rank

    from agent.rag.dense import DenseIndex
    from agent.rag.graph_boost import GraphIndex, fuse, jsonl
    from agent.rag.hybrid import HybridRetriever

    cleaned.CLEANED = data_root / "data/cleaned"  # 정리층을 데이터 쪽에서 읽는다(같은 저장소면 그대로)
    snap = (cleaned.CLEANED / "LATEST").read_text(encoding="utf-8").strip()
    eng = Engine(as_of=date(int(snap[:4]), int(snap[4:6]), int(snap[6:8])))
    open_ids = {n["notice_id"] for n in eng.notices if eng.is_open(n)}
    by_chunk = {c["chunk_id"]: c for c in eng.chunks}

    cache = data_root / "data/eval/embedding_compare"
    queries = [q for q in jsonl(cache / "queries.jsonl") if q["kind"] == "normal"]
    qrels: dict[str, dict] = {}
    for r in jsonl(qrels_dir / "qrels.jsonl"):
        qrels.setdefault(r["qid"], {})[r["notice_id"]] = r["rel"]
    d = cache / MODEL
    ids = json.loads((d / "ids.json").read_text(encoding="utf-8"))
    qids = json.loads((d / "qids.json").read_text(encoding="utf-8"))
    qv = np.load(d / "qvecs.npy")
    order = {qid: i for i, qid in enumerate(qids)}
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    dense = DenseIndex(ids, np.load(d / "vectors.npy"), meta)
    qmap = QueryVecs([q["query"] for q in queries], np.vstack([qv[order[q["qid"]]] for q in queries]))
    hy = HybridRetriever(eng.chunks, eng.bm25, dense, qmap, **PROD)
    aliases = {a: cid for a, cid in concept_aliases.spec()["aliases"].items() if cid}
    g = GraphIndex(jsonl(data_root / "data/graph/nodes.jsonl"), jsonl(data_root / "data/graph/edges.jsonl"), aliases)

    def allowed(cid: str) -> bool:
        c = by_chunk.get(cid)
        return c is not None and c["notice_id"] in open_ids

    per: dict[str, dict[str, dict]] = {a: {} for a in ARMS}
    with_signal: list[str] = []
    for q in queries:
        text, qrel = q["query"], qrels.get(q["qid"], {})
        rrf = hy.search(text, open_ids, top=200)
        ent = g.entities(text, sidos_in_text(text, eng.rg))
        if any(ent.values()):
            with_signal.append(q["qid"])
        hits = {
            "bm25": eng.bm25.search(text, open_ids, top=200),
            "dense": [(s, by_chunk[cid]) for cid, s in dense.search(qmap.embed([text])[0], allowed, top=200)],
            "rrf": rrf,
            "rrf+graph": fuse(rrf, g, ent, graph_weight, PROD["k"]),
        }
        for arm, h in hits.items():
            per[arm][q["qid"]] = score_query([n for n, _ in notice_rank(h, 50)], qrel)

    return {"measured_at": date.today().isoformat(), "qrels": str(qrels_dir), "cleaned_snapshot": snap,
            "open_notices": len(open_ids), "embedding": {"cache": MODEL, "model": meta.get("model"), "dim": meta.get("dim")},
            "rrf": PROD, "graph_weight": graph_weight, "queries": len(queries),
            "queries_with_qrels": sum(1 for q in queries if any(r is not None for r in qrels.get(q["qid"], {}).values())),
            "queries_with_graph_signal": len(with_signal), "graph_signal_qids": with_signal,
            **summarize(per), "per_query": per}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-root", type=Path, default=ROOT)
    ap.add_argument("--qrels-dir", type=Path, help="기본 <data-root>/data/eval/retrieval/v1_5_graph")
    ap.add_argument("--graph-weight", type=float, default=4.0)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root = a.data_root.resolve()
    rep = run(root, (a.qrels_dir or root / "data/eval/retrieval/v1_5_graph").resolve(), a.graph_weight)
    if a.out:
        a.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "per_query"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
