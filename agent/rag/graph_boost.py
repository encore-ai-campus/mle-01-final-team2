"""검색에 그래프 신호 더하기(하이브리드 검색 + 그래프 연계, 2026-12-13, 팀 검토 전).

질문에 나온 개념·시도·지원 분야를 그래프(로컬 내보내기 data/graph/nodes·edges.jsonl)에서 찾고,
조건이 그 개념·지역(하위 지역 포함)에 걸린 공고나 그 분야 공고를 RRF 셋째 순위로 더한다.
- 공고 점수 = 맞은 신호 종류 수(개념·지역·분야, 0~3). 0보다 큰 공고를 (점수 내림차순, 기본 순위)로 줄 세워 w/(k+순위)를 더한다.
- 질문에서 아무것도 못 찾으면 기본 순위 그대로다. 모델 호출·DB 조회 없음(시작 때 파일을 한 번 읽는다).
- 운영: RAG_GRAPH_BOOST=가중치(기본 0 = 끔). 측정은 tools/eval_graph_fusion.py, 결과는 docs/EVAL_강사피드백_후속측정_20261213.md 4절.
"""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from pathlib import Path

log = logging.getLogger("jiwongak.rag")
ROOT = Path(__file__).resolve().parents[2]

SPLIT = re.compile(r"[ㆍ·()/\s]+")


def jsonl(p: Path) -> list[dict]:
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


def fuse(base_hits: list[tuple[float, dict]], g: GraphIndex, ent: dict, w_graph: float, k: int,
         key=lambda c: c["notice_id"]) -> list[tuple[float, dict]]:
    """기본 RRF 결과(점수 내림차순)에 그래프 순위를 더한다. 신호가 없으면 그대로. key: 항목 → 공고 id."""
    if not w_graph or not any(ent.values()):
        return base_hits
    nscore: dict[str, int] = {}
    for _, c in base_hits:
        nscore.setdefault(key(c), g.score(key(c), ent))
    order = [i for i, (_, c) in enumerate(base_hits) if nscore[key(c)] > 0]
    order.sort(key=lambda i: (-nscore[key(base_hits[i][1])], i))
    grank = {i: r for r, i in enumerate(order, 1)}
    out = [(s + (w_graph / (k + grank[i]) if i in grank else 0.0), c) for i, (s, c) in enumerate(base_hits)]
    return sorted(out, key=lambda t: -t[0])


class GraphBoost:
    """HybridRetriever가 부르는 그래프 신호. rows: [{"chunk": 청크, "score": RRF 점수}](점수 내림차순)."""

    def __init__(self, index: GraphIndex, rg, weight: float, k: int):
        self.index, self.rg, self.weight, self.k = index, rg, weight, k

    def entities(self, query: str) -> dict:
        from tools.graphrag.region_filter import sidos_in_text
        return self.index.entities(query, sidos_in_text(query, self.rg))

    def apply(self, query: str, rows: list[dict]) -> list[dict]:
        ent = self.entities(query)
        if not self.weight or not any(ent.values()):
            return rows
        fused = fuse([(r["score"], r) for r in rows], self.index, ent, self.weight, self.k, key=lambda r: r["chunk"]["notice_id"])
        out = []
        for s, r in fused:
            if s != r["score"]:
                r = {**r, "graph": round(s - r["score"], 5), "score": s}
            out.append(r)
        return out


def load(weight: float, k: int, root: Path = ROOT) -> GraphBoost | None:
    """그래프 파일이 없거나 가중치가 0이면 None(끔)."""
    if not weight:
        return None
    nodes, edges = root / "data/graph/nodes.jsonl", root / "data/graph/edges.jsonl"
    if not (nodes.exists() and edges.exists()):
        log.warning("graph boost off: data/graph 파일 없음")
        return None
    from tools.graphrag import concept_aliases
    from tools.graphrag.regions import RegionGraph
    aliases = {a: cid for a, cid in concept_aliases.spec()["aliases"].items() if cid}
    return GraphBoost(GraphIndex(jsonl(nodes), jsonl(edges), aliases), RegionGraph(), weight, k)
