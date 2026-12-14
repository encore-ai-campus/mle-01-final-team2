#!/usr/bin/env python3
"""그래프 신호 색인: Neo4j(Aura)에서 만든 것과 로컬 내보내기(data/graph)에서 만든 것이 같은지 잰다(읽기 전용).

agent/rag/graph_boost.py의 두 출처(RAG_GRAPH_SOURCE=neo4j|file)가 검색 순위를 똑같이 바꾸는지 보려는 것이다.
- 색인 비교: 공고 수, 개념 이름, 지역 계층(WITHIN), 공고별 개념·지역·분야 집합(양쪽에 다 있는 공고만)
- 질문 비교: 검색 평가셋 질의(data/eval/retrieval/v1/queries.jsonl)에서 뽑은 개체와 공고 점수(0~3)가 같은지
- 시간: Neo4j 색인 만들기(질의 4번 + 조립), 파일 색인 만들기

Aura에는 읽기 질의만 보낸다(Neo4jGraphRepository, READ_ACCESS). 두 출처는 적재·내보내기 시점이 다를 수 있어
차이가 나면 '데이터 시점 차이'인지 '규칙 차이'인지를 나눠 적는다(양쪽에 다 있는 공고에서만 집합을 견준다).

사용: python tools/check_graph_boost_parity.py [--out data/eval/graph_boost_parity_YYYYMMDD.json]
필요: .env의 NEO4J_URI·NEO4J_USER·NEO4J_PASSWORD, data/graph/nodes·edges.jsonl(python tools/graphrag/build.py export)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.rag import graph_boost as GB

KINDS = ("notice_concepts", "notice_regions", "notice_cats")


def neo4j_repo():
    from dotenv import load_dotenv

    from api.repositories.graph import Neo4jGraphRepository

    load_dotenv(ROOT / ".env")
    user = os.environ.get("NEO4J_USER") or os.environ.get("NEO4J_USERNAME")
    return Neo4jGraphRepository(os.environ["NEO4J_URI"], user, os.environ["NEO4J_PASSWORD"], os.environ.get("NEO4J_DATABASE"))


def notices(g: GB.GraphIndex) -> set[str]:
    return set(g.notice_concepts) | set(g.notice_regions) | set(g.notice_cats)


def compare_index(a: GB.GraphIndex, b: GB.GraphIndex) -> dict:
    """a = neo4j, b = file. 양쪽에 다 있는 공고에서 집합이 다른 공고 수와 예시."""
    na, nb = notices(a), notices(b)
    both = na & nb
    out = {"notices": {"neo4j": len(na), "file": len(nb), "both": len(both), "only_neo4j": len(na - nb), "only_file": len(nb - na)},
           "concepts": {"neo4j": len(a.concept_name), "file": len(b.concept_name),
                        "name_differs": sorted(k for k in set(a.concept_name) & set(b.concept_name) if a.concept_name[k] != b.concept_name[k])[:10],
                        "only_neo4j": sorted(set(a.concept_name) - set(b.concept_name))[:10],
                        "only_file": sorted(set(b.concept_name) - set(a.concept_name))[:10]},
           "region_ids_equal": a.region_ids == b.region_ids,
           "within": {"neo4j": len(a.parent), "file": len(b.parent),
                      "differs": sum(1 for k in set(a.parent) | set(b.parent) if a.parent.get(k) != b.parent.get(k))},
           "terms_equal": {"concept_terms": a.concept_terms == b.concept_terms, "cat_terms": a.cat_terms == b.cat_terms}}
    for kind in KINDS:
        da, db = getattr(a, kind), getattr(b, kind)
        diff = sorted(n for n in both if da.get(n, set()) != db.get(n, set()))
        links = Counter(k for n in both for k in da.get(n, set()) ^ db.get(n, set()))
        out[kind] = {"notices_differ": len(diff), "examples": [{"notice_id": n, "neo4j": sorted(da.get(n, set())), "file": sorted(db.get(n, set()))}
                                                               for n in diff[:5]],
                     "top_differing_targets": links.most_common(10)}
    return out


def compare_queries(a: GB.GraphIndex, b: GB.GraphIndex, queries: list[dict]) -> dict:
    """같은 질의에서 개체와, 양쪽에 다 있는 공고의 점수(0~3)가 같은지."""
    from tools.graphrag.regions import RegionGraph

    rg = RegionGraph()
    ba, bb = GB.GraphBoost(a, rg, 1, 30), GB.GraphBoost(b, rg, 1, 30)
    both = sorted(notices(a) & notices(b))
    rows, ent_same, score_same, with_signal = [], 0, 0, 0
    for q in queries:
        ea, eb = ba.entities(q["query"]), bb.entities(q["query"])
        same_ent = ea == eb
        mism = [n for n in both if a.score(n, ea) != b.score(n, eb)]
        ent_same += same_ent
        score_same += not mism
        with_signal += any(ea.values())
        if not same_ent or mism:
            rows.append({"qid": q["qid"], "query": q["query"], "neo4j": {k: sorted(v) for k, v in ea.items()},
                         "file": {k: sorted(v) for k, v in eb.items()}, "score_mismatch_notices": len(mism)})
    return {"queries": len(queries), "with_signal_neo4j": with_signal, "entities_equal": ent_same,
            "scores_equal_on_common_notices": score_same, "differences": rows[:20]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--queries", type=Path, default=ROOT / "data/eval/retrieval/v1/queries.jsonl")
    ap.add_argument("--out", type=Path, default=ROOT / f"data/eval/graph_boost_parity_{date.today():%Y%m%d}.json")
    a = ap.parse_args()

    aliases = GB._aliases()
    t = time.perf_counter()
    fidx = GB.index_from_file(ROOT, aliases)
    t_file = time.perf_counter() - t
    if fidx is None:
        print("data/graph/nodes·edges.jsonl 없음: python tools/graphrag/build.py export 먼저", file=sys.stderr)
        return 2
    repo = neo4j_repo()
    try:
        t = time.perf_counter()
        rows = repo.boost_rows()
        t_query = time.perf_counter() - t
        t = time.perf_counter()
        nidx = GB.GraphIndex.from_neo4j_rows(rows, aliases)
        t_build = time.perf_counter() - t
    finally:
        repo.close()

    queries = [json.loads(x) for x in a.queries.read_text(encoding="utf-8").splitlines() if x.strip()]
    manifest = ROOT / "data/graph/manifest.json"
    report = {"measured_at": date.today().isoformat(),
              "file_export": json.loads(manifest.read_text(encoding="utf-8")).get("built_at") if manifest.exists() else None,
              "timing_s": {"neo4j_queries": round(t_query, 2), "neo4j_build": round(t_build, 2), "file_load_and_build": round(t_file, 2)},
              "neo4j_rows": {k: len(v) for k, v in rows.items()},
              "index": compare_index(nidx, fidx),
              "query_check": compare_queries(nidx, fidx, queries)}
    a.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("timing_s", "neo4j_rows")} | {
        "notices": report["index"]["notices"],
        **{k: report["index"][k]["notices_differ"] for k in KINDS},
        "query_check": {k: v for k, v in report["query_check"].items() if k != "differences"}}, ensure_ascii=False))
    print(f"-> {a.out.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
