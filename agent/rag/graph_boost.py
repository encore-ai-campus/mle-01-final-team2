"""검색에 그래프 신호 더하기(하이브리드 검색 + 그래프 연계, 2026-12-13, 팀 검토 전).

질문에 나온 개념·시도·지원 분야를 그래프에서 찾고,
조건이 그 개념·지역(하위 지역 포함)에 걸린 공고나 그 분야 공고를 RRF 셋째 순위로 더한다.
- 공고 점수 = 맞은 신호 종류 수(개념·지역·분야, 0~3). 0보다 큰 공고를 (점수 내림차순, 기본 순위)로 줄 세워 w/(k+순위)를 더한다.
- 질문에서 아무것도 못 찾으면 기본 순위 그대로다. 질문마다 모델 호출·DB 조회는 없다(시작 때 색인을 한 번 만든다).
- 색인 출처(2026-12-14, 팀 검토 전): RAG_GRAPH_SOURCE=file(기본)|auto|neo4j.
  file은 로컬 내보내기(data/graph/nodes·edges.jsonl, 운영 이미지에 들어 있음)만 읽는다(예전 동작).
  auto·neo4j는 Neo4j(Aura, 읽기 전용 Cypher 4번)에서 만든다. 데이터 배포를 기다리지 않고 새 공고가 들어오지만
  시작이 7~9초 걸리고 Aura에 기댄다. 운영이 이미 가중치 4로 켜져 있어서(설계 문서 7절) 기본은 파일로 둔다.
  두 출처가 같은 색인을 만드는지는 tools/check_graph_boost_parity.py로 잰다.
- 운영: RAG_GRAPH_BOOST=가중치(기본 0 = 끔). 측정은 tools/eval_graph_fusion.py, 결과는 docs/evaluation/EVAL_강사피드백_후속측정_20261213.md 4절.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import defaultdict
from pathlib import Path

log = logging.getLogger("jiwongak.rag")
ROOT = Path(__file__).resolve().parents[2]

SPLIT = re.compile(r"[ㆍ·()/\s]+")


def jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class GraphIndex:
    """로컬 그래프에서 공고별 개념·분야·지역 집합과 질문 속 개체 찾기."""

    source = "file"  # 색인을 어디서 만들었나: file(data/graph 내보내기) / neo4j(Aura 읽기 전용 조회)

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
        self._terms(aliases)

    @classmethod
    def from_neo4j_rows(cls, rows: dict[str, list[dict]], aliases: dict[str, str] | None = None) -> GraphIndex:
        """Neo4jGraphRepository.boost_rows()의 결과로 같은 색인을 만든다(파일 버전과 같은 규칙).

        rows: concepts[{id, name, region}], within[{child, parent}], cats[{notice_id, cat}], about[{notice_id, concept_id}]"""
        g = cls.__new__(cls)
        g.source = "neo4j"
        g.concept_name = {r["id"]: r["name"] for r in rows["concepts"] if r.get("id") and r.get("name")}
        g.region_ids = {r["id"] for r in rows["concepts"] if r.get("id") and r.get("region")}
        g.cat_name = {}
        g.parent = {r["child"]: r["parent"] for r in rows["within"]}
        g.notice_concepts, g.notice_regions, g.notice_cats = defaultdict(set), defaultdict(set), defaultdict(set)
        for r in rows["cats"]:
            g.notice_cats[r["notice_id"]].add(r["cat"])
        for r in rows["about"]:
            k = r["concept_id"]
            (g.notice_regions if k in g.region_ids else g.notice_concepts)[r["notice_id"]].add(k)
        g._terms(aliases)
        return g

    def _terms(self, aliases: dict[str, str] | None) -> None:
        """질문에서 찾을 개념 이름·분야 낱말 목록(색인을 만든 곳과 상관없이 같은 규칙)."""
        # 같은 이름이 여러 개념에 걸리면(예: 사회적기업 = 신청 대상·인증) 모두 잡는다. 하나만 남기면 읽은 순서에 따라
        # 파일·Neo4j 색인이 서로 다른 개념을 고른다(2026-12-14 출처 비교에서 찾음). 별칭은 개념 이름과 겹치지 않을 때만 쓴다.
        names: dict[str, set[str]] = defaultdict(set)
        for cid, name in self.concept_name.items():
            if cid not in self.region_ids and len(name) >= 2:
                names[name].add(cid)
        own = set(names)
        for a, cid in (aliases or {}).items():
            if a not in own and cid in self.concept_name and cid not in self.region_ids and len(a) >= 2:
                names[a].add(cid)
        # 긴 이름 먼저(초기창업기업 > 창업기업), 같은 길이는 이름순(출처와 상관없이 같은 순서)
        self.concept_terms = sorted(((t, tuple(sorted(c))) for t, c in names.items()), key=lambda t: (-len(t[0]), t[0]))
        self.cat_terms = sorted({(w, name) for name in self.notice_cats_all() for w in SPLIT.split(name) if len(w) >= 2},
                                key=lambda t: (-len(t[0]), t))

    def notice_count(self) -> int:
        return len(set(self.notice_concepts) | set(self.notice_regions) | set(self.notice_cats))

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
        for term, cids in self.concept_terms:
            if term in rest:
                concepts.update(cids)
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
    candidates = [key(chunk) for _, chunk in base_hits]
    for notice_id in dict.fromkeys(candidates):
        nscore[notice_id] = g.score(notice_id, ent)
    order = [i for i, notice_id in enumerate(candidates) if nscore[notice_id] > 0]
    order.sort(key=lambda i: (-nscore[candidates[i]], i))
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


SOURCES = ("auto", "neo4j", "file")


def _aliases() -> dict[str, str]:
    from tools.graphrag import concept_aliases
    return {a: cid for a, cid in concept_aliases.spec()["aliases"].items() if cid}


def index_from_file(root: Path = ROOT, aliases: dict[str, str] | None = None) -> GraphIndex | None:
    nodes, edges = root / "data/graph/nodes.jsonl", root / "data/graph/edges.jsonl"
    if not (nodes.exists() and edges.exists()):
        return None
    return GraphIndex(jsonl(nodes), jsonl(edges), _aliases() if aliases is None else aliases)


def index_from_neo4j(repo, aliases: dict[str, str] | None = None) -> GraphIndex:
    """repo: boost_rows()를 가진 저장소(api.repositories.graph.Neo4jGraphRepository). 실패하면 예외를 그대로 올린다."""
    return GraphIndex.from_neo4j_rows(repo.boost_rows(), _aliases() if aliases is None else aliases)


def load(weight: float, k: int, root: Path = ROOT, repo=None, source: str | None = None) -> GraphBoost | None:
    """가중치가 0이면 None(끔). source(RAG_GRAPH_SOURCE, 기본 file):
    - auto: 그래프 저장소(repo)가 있으면 Neo4j에서 색인을 만들고, 없거나 실패하면 data/graph 파일로 내려간다
    - neo4j: Neo4j만(실패하면 끔). 연계 확인·측정용
    - file: 파일만(예전 동작, 기본)
    둘 다 안 되면 None(끔)이고 검색은 기본 RRF 그대로다."""
    if not weight:
        return None
    source = (source or os.getenv("RAG_GRAPH_SOURCE") or ("auto" if repo is not None else "file")).strip().lower()
    if source not in SOURCES:
        log.warning("graph boost: RAG_GRAPH_SOURCE=%s 모름, file로 본다", source)
        source = "file"
    from tools.graphrag.regions import RegionGraph
    index = None
    if source in ("auto", "neo4j") and repo is not None:
        t = time.perf_counter()
        try:
            index = index_from_neo4j(repo)
            log.info("graph boost index from neo4j: notices %d, %.1fs", index.notice_count(), time.perf_counter() - t)
        except Exception as e:  # noqa: BLE001 - 외부 의존성 장애 경계: 파일로 내려가거나 끈다
            log.warning("graph boost: neo4j 색인 실패(%s)", type(e).__name__)
    elif source == "neo4j":
        log.warning("graph boost: RAG_GRAPH_SOURCE=neo4j인데 그래프 저장소가 없음")
    if index is None and source in ("auto", "file"):
        try:
            index = index_from_file(root)
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("graph boost: file index unavailable (%s)", type(e).__name__)
        if index is None:
            log.warning("graph boost off: data/graph 파일 없음")
    if index is None:
        return None
    return GraphBoost(index, RegionGraph(), weight, k)
