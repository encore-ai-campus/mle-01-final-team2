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
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

CACHE = ROOT / "data/eval/embedding_compare"
MODEL = "embeddinggemma-2-ft-nat"
PROD = {"k": 30, "w_bm25": 1.0, "w_dense": 8.0}
SPLIT = re.compile(r"[ㆍ·()/\s]+")


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class GraphIndex:
    """로컬 그래프에서 공고별 개념·분야·지역 집합과 질문 속 개체 찾기."""

    def __init__(self, nodes: list[dict], edges: list[dict], aliases: dict[str, str] | None = None):
        self.concept_name = {n["concept_id"]: n["name"] for n in nodes if n.get("label") == "Concept"}
        self.region_ids = {n["concept_id"] for n in nodes if n.get("label") == "Concept" and n.get("scheme") == "REGION"}
        self.cat_name = {n.get("category_id") or n.get("id") or n.get("name"): n["name"] for n in nodes if n.get("label") == "SupportCategory"}
        out = defaultdict(list)
        for e in edges:
            out[(e["type"], e["from"])].append(e["to"])
        self.parent = {e["from"]: e["to"] for e in edges if e["type"] == "WITHIN"}
        self.notice_concepts: dict[str, set[str]] = defaultdict(set)
        self.notice_regions: dict[str, set[str]] = defaultdict(set)
        self.notice_cats: dict[str, set[str]] = defaultdict(set)
        for n in nodes:
            if n.get("label") != "Notice":
                continue
            nid = n["notice_id"]
            for cat in out[("IN_SUPPORT_CATEGORY", nid)]:
                self.notice_cats[nid].add(self.cat_name.get(cat, cat))
            stack = list(out[("HAS_REQUIREMENT", nid)])
            seen = set()
            while stack:  # 요건 → 조건(→ 자식 조건)
                x = stack.pop()
                if x in seen:
                    continue
                seen.add(x)
                stack += out[("HAS_CONDITION", x)] + out[("HAS_CHILD", x)]
                for k in out[("ABOUT", x)]:
                    (self.notice_regions if k in self.region_ids else self.notice_concepts)[nid].add(k)
        names = {name: cid for cid, name in self.concept_name.items() if cid not in self.region_ids and len(name) >= 2}
        for a, cid in (aliases or {}).items():
            if cid in self.concept_name and cid not in self.region_ids and len(a) >= 2:
                names.setdefault(a, cid)
        self.concept_terms = sorted(names.items(), key=lambda t: -len(t[0]))  # 긴 이름 먼저(초기창업기업 > 창업기업)
        self.cat_terms = sorted({(w, name) for name in self.notice_cats_all() for w in SPLIT.split(name) if len(w) >= 2}, key=lambda t: -len(t[0]))

    def notice_cats_all(self) -> set[str]:
        return {c for s in self.notice_cats.values() for c in s}

    def ancestors(self, rid: str) -> set[str]:
        out, x = set(), rid
        while x in self.parent and x not in out:
            out.add(x)
            x = self.parent[x]
        return out | {x}

    def entities(self, q: str, sidos: set[str]) -> dict:
        concepts, rest = set(), q
        for term, cid in self.concept_terms:
            if term in rest:
                concepts.add(cid)
                rest = rest.replace(term, " ")  # 겹치는 짧은 이름이 다시 걸리지 않게
        cats = {name for w, name in self.cat_terms if w in q}
        return {"concepts": concepts, "regions": set(sidos), "cats": cats}

    def score(self, nid: str, ent: dict) -> int:
        s = 0
        if ent["concepts"] and ent["concepts"] & self.notice_concepts.get(nid, set()):
            s += 1
        if ent["regions"] and any(ent["regions"] & self.ancestors(r) for r in self.notice_regions.get(nid, set())):
            s += 1
        if ent["cats"] and ent["cats"] & self.notice_cats.get(nid, set()):
            s += 1
        return s


def fuse(base_hits: list[tuple[float, dict]], g: GraphIndex, ent: dict, w_graph: float, k: int) -> list[tuple[float, dict]]:
    """기본 RRF 결과(점수 내림차순)에 그래프 순위를 더한다. 신호가 없으면 그대로."""
    if not w_graph or not any(ent.values()):
        return base_hits
    nscore = {}
    for _, c in base_hits:
        nscore.setdefault(c["notice_id"], g.score(c["notice_id"], ent))
    order = [i for i, (_, c) in enumerate(base_hits) if nscore[c["notice_id"]] > 0]
    order.sort(key=lambda i: (-nscore[base_hits[i][1]["notice_id"]], i))
    grank = {i: r for r, i in enumerate(order, 1)}
    out = [(s + (w_graph / (k + grank[i]) if i in grank else 0.0), c) for i, (s, c) in enumerate(base_hits)]
    return sorted(out, key=lambda t: -t[0])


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


def run(qrels_dir: Path, weights: list[float]) -> dict:
    import numpy as np
    from embedding_compare import QueryVecs, mrr, paired_diff
    from graphrag import concept_aliases
    from graphrag.engine import Engine
    from graphrag.region_filter import sidos_in_text
    from retrieval_eval import _mean, metrics, notice_rank

    from agent.rag.dense import DenseIndex
    from agent.rag.hybrid import HybridRetriever

    eng = Engine()
    open_ids = {n["notice_id"] for n in eng.notices if eng.is_open(n)}
    queries = [q for q in _jsonl(CACHE / "queries.jsonl") if q["kind"] == "normal"]
    qrels: dict[str, dict] = {}
    for r in _jsonl(qrels_dir / "qrels.jsonl"):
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
    g = GraphIndex(_jsonl(ROOT / "data/graph/nodes.jsonl"), _jsonl(ROOT / "data/graph/edges.jsonl"), aliases)

    per_w: dict[float, dict[str, float]] = {w: {} for w in weights}
    agg: dict[float, list[dict]] = {w: [] for w in weights}
    found = {}
    for q in queries:
        base = hy.search(q["query"], open_ids, top=200)
        ent = g.entities(q["query"], sidos_in_text(q["query"], eng.rg))
        found[q["qid"]] = {"query": q["query"], **{k: sorted(g.concept_name.get(x, x) for x in v) for k, v in ent.items()}}
        for w in weights:
            ranked = [n for n, _ in notice_rank(fuse(base, g, ent, w, PROD["k"]), 50)]
            m = metrics(ranked, qrels.get(q["qid"], {}))
            m["mrr"] = mrr(ranked, qrels.get(q["qid"], {}))
            agg[w].append(m)
            if m["ndcg@10"] is not None:
                per_w[w][q["qid"]] = m["ndcg@10"]
    res = {}
    for w in weights:
        res[str(w)] = {k: _mean([m[k] for m in agg[w]]) for k in ("ndcg@10", "recall@5", "mrr", "unjudged@10")}
        if w:
            res[str(w)]["ndcg@10_diff_vs_base"] = paired_diff(per_w[w], per_w[weights[0]])
    with_signal = [qid for qid, f in found.items() if f["concepts"] or f["regions"] or f["cats"]]
    return {"measured_at": date.today().isoformat(), "qrels": str(qrels_dir.relative_to(ROOT)), "model": MODEL, "rrf": PROD,
            "queries": len(queries), "queries_with_graph_signal": len(with_signal), "weights": res,
            "cv": cv_pick({w: per_w[w] for w in weights}), "entities": found}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qrels-dir", type=Path, default=ROOT / "data/eval/retrieval/v1_4_ftnat")
    ap.add_argument("--weights", default="0,0.5,1,2,4,8")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    weights = [float(x) for x in a.weights.split(",")]
    if weights[0] != 0:
        weights = [0.0, *weights]
    rep = run(a.qrels_dir.resolve(), weights)
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "entities"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
