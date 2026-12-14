"""홈 화면 관계 그래프 샘플(web/public/home-graph.json)을 그래프 적재 파일(data/graph/nodes·edges.jsonl)에서 만든다.

공고 · 기관 · 신청 대상(유형·인증·특수 집단) · 지역(시도) · 법령 다섯 종류만 남기고, 그 사이 단계(요건·조건·정의·조문)는 접어서
공고→대상, 대상→법령처럼 바로 잇는다. 홈 화면용 맛보기라 공고는 수십 건만 고른다(모바일에서도 가볍게 120개 안팎).
고르는 규칙은 결정적이다(공고 ID 순): ① 법령 정의가 있는 드문 대상(중소기업·사회적기업 등)을 가진 공고 먼저,
② 나머지는 시도가 겹치지 않게 돌아가며 채운다. 실행: python tools/build_home_graph.py [--notices 42]
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "data" / "graph"
OUT = ROOT / "web" / "public" / "home-graph.json"
TARGET_SCHEMES = ("APPLICANT_TYPE:", "CERTIFICATION:", "SPECIAL_GROUP:")
MAX_TARGETS_PER_NOTICE = 3  # K-Startup 공고는 대상이 8개씩 붙어 실타래가 된다


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def _short(title: str, n: int = 26) -> str:
    t = " ".join(title.replace("​", "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def build(n_notices: int = 42) -> dict:
    nodes = _jsonl(GRAPH / "nodes.jsonl")
    edges = _jsonl(GRAPH / "edges.jsonl")
    by: dict[str, dict] = {}
    for r in nodes:
        key = {"Concept": "concept_id", "Notice": "notice_id", "Organization": "org_id", "ExternalLaw": "law_id",
               "Definition": "def_id", "LawArticle": "article_id", "LawAppendix": "appendix_id"}.get(r["label"])
        if key:
            by[r[key]] = r

    req_notice = {e["to"]: e["from"] for e in edges if e["type"] == "HAS_REQUIREMENT"}
    cond_req = {e["to"]: e["from"] for e in edges if e["type"] == "HAS_CONDITION"}
    concepts: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        if e["type"] == "ABOUT" and (nid := req_notice.get(cond_req.get(e["from"], ""))):
            concepts[nid].add(e["to"])
    org_of = {e["from"]: e["to"] for e in edges if e["type"] == "ANNOUNCED_BY"}

    # 대상 → 법령(정의 → 조문·별표 → 법령)
    part_of = {e["from"]: e["to"] for e in edges if e["type"] == "PART_OF"}
    def_laws: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        if e["type"] == "CITES_LAW":
            law = part_of.get(e["to"]) or by.get(e["to"], {}).get("law_id") or e["to"]
            if law in by:
                def_laws[e["from"]].add(law)
    target_laws: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        if e["type"] == "DEFINED_BY":
            target_laws[e["from"]] |= def_laws.get(e["to"], set())
    is_a = [(e["from"], e["to"]) for e in edges if e["type"] == "IS_A"]

    def sido(cid: str) -> str | None:
        c = by.get(cid)
        while c and c.get("level") not in ("SIDO", "NATIONWIDE"):
            c = by.get(c.get("parent_region_id") or "")
        return c["concept_id"] if c else None

    freq = Counter(c for cs in concepts.values() for c in cs if c.startswith(TARGET_SCHEMES))
    open_notices = sorted(nid for nid in concepts if nid in by and by[nid].get("deadline"))

    def targets(nid: str) -> list[str]:
        ts = [c for c in concepts[nid] if c.startswith(TARGET_SCHEMES)]
        return sorted(ts, key=lambda c: (c not in target_laws, freq[c], c))[:MAX_TARGETS_PER_NOTICE]

    def regions(nid: str) -> list[str]:
        return sorted({s for c in concepts[nid] if c.startswith("REGION:") and (s := sido(c))})[:2]

    # 드문 대상 공고는 마감일이 없어도(상시·검수 정답 공고) 넣는다. 법령까지 이어지는 갈래가 여기서 나온다
    rare = sorted(nid for nid in concepts if nid in by and any(c in target_laws and freq[c] < 50 for c in concepts[nid]))
    picked: list[str] = rare[: n_notices // 2]
    seen_sido = Counter(s for nid in picked for s in regions(nid))
    rest = [nid for nid in open_notices if nid not in picked and regions(nid) and targets(nid)]
    while len(picked) < n_notices and rest:
        rest.sort(key=lambda nid: (min(seen_sido[s] for s in regions(nid)), nid))
        nid = rest.pop(0)
        picked.append(nid)
        seen_sido.update(regions(nid))

    out_nodes: dict[str, dict] = {}
    links: list[dict] = []

    def node(nid: str, kind: str, label: str, **extra) -> None:
        out_nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, **extra})

    def link(a: str, b: str, kind: str) -> None:
        links.append({"source": a, "target": b, "kind": kind})

    for nid in picked:
        n = by[nid]
        node(nid, "notice", _short(n["title"]), title=n["title"], source=n.get("source_system"), deadline=n.get("deadline"))
        if (oid := org_of.get(nid)) and oid in by:
            node(oid, "org", by[oid]["name"])
            link(nid, oid, "ANNOUNCED_BY")
        for t in targets(nid):
            node(t, "target", by[t]["name"] if t in by else t.split(":", 1)[1])
            link(nid, t, "FOR")
        for s in regions(nid):
            node(s, "region", by[s].get("name") or s)
            link(nid, s, "IN_REGION")
    for t in [x for x, v in out_nodes.items() if v["kind"] == "target"]:
        for law in sorted(target_laws.get(t, ())):
            node(law, "law", by[law]["name"], doc_kind=by[law].get("doc_kind"))
            link(t, law, "DEFINED_IN")
    for a, b in is_a:
        if a in out_nodes and b in out_nodes:
            link(a, b, "IS_A")

    counts = Counter(v["kind"] for v in out_nodes.values())
    return {"built_from": "data/graph (" + json.loads((GRAPH / "manifest.json").read_text(encoding="utf-8")).get("built", "?") + ")",
            "counts": dict(counts), "nodes": list(out_nodes.values()), "links": links}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--notices", type=int, default=42)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args()
    g = build(a.notices)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(g, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{a.out.relative_to(ROOT)}: 노드 {len(g['nodes'])} · 링크 {len(g['links'])} · {g['counts']}")


if __name__ == "__main__":
    main()
