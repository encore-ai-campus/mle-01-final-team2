"""그래프 신호 색인을 Neo4j에서 만들기(agent/rag/graph_boost.py, 2026-12-14): 파일 버전과 같은 색인, 출처 고르기·내려가기."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.rag import graph_boost as GB
from tests.test_eval_graph_fusion import EDGES, NODES

ALIASES = {"예비 창업자": "AT:예비창업자"}


def rows_like_neo4j() -> dict[str, list[dict]]:
    """test_eval_graph_fusion의 작은 그래프를 Neo4jGraphRepository.boost_rows()가 돌려줄 모양으로 바꾼 것."""
    return {
        "concepts": [{"id": n["concept_id"], "name": n["name"], "region": n.get("scheme") == "REGION"}
                     for n in NODES if n["label"] == "Concept"],
        "within": [{"child": "REGION:1111", "parent": "REGION:11"}],
        "cats": [{"notice_id": "A", "cat": "시설ㆍ공간ㆍ보육"}],
        "about": [{"notice_id": "A", "concept_id": "AT:예비창업자"}, {"notice_id": "A", "concept_id": "REGION:1111"},
                  {"notice_id": "B", "concept_id": "BT:창업기업"}],
    }


class FakeRepo:
    def __init__(self, rows=None, error: Exception | None = None):
        self.rows, self.error, self.calls = rows, error, 0

    def boost_rows(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.rows


def as_dict(g: GB.GraphIndex) -> dict:
    return {"concept_name": g.concept_name, "region_ids": g.region_ids, "parent": g.parent,
            "notice_concepts": dict(g.notice_concepts), "notice_regions": dict(g.notice_regions),
            "notice_cats": dict(g.notice_cats), "concept_terms": g.concept_terms, "cat_terms": g.cat_terms}


class FromNeo4jRowsTests(unittest.TestCase):
    def test_same_index_as_file_version(self):
        file_idx = GB.GraphIndex(NODES, EDGES, ALIASES)
        neo_idx = GB.GraphIndex.from_neo4j_rows(rows_like_neo4j(), ALIASES)
        self.assertEqual(as_dict(neo_idx), as_dict(file_idx))
        self.assertEqual((file_idx.source, neo_idx.source), ("file", "neo4j"))
        ent = neo_idx.entities("서울 예비창업자 공간", {"REGION:11"})
        self.assertEqual([neo_idx.score(n, ent) for n in "AB"], [file_idx.score(n, ent) for n in "AB"])
        self.assertEqual(neo_idx.notice_count(), 2)

    def test_shared_name_matches_every_concept_regardless_of_order(self):
        rows = rows_like_neo4j()
        rows["concepts"] += [{"id": "CERTIFICATION:사회적기업", "name": "사회적기업", "region": False},
                             {"id": "APPLICANT_TYPE:사회적기업", "name": "사회적기업", "region": False}]
        flipped = {**rows, "concepts": list(reversed(rows["concepts"]))}
        a = GB.GraphIndex.from_neo4j_rows(rows, {"사회적 기업": "CERTIFICATION:사회적기업"})
        b = GB.GraphIndex.from_neo4j_rows(flipped, {"사회적 기업": "CERTIFICATION:사회적기업"})
        want = {"CERTIFICATION:사회적기업", "APPLICANT_TYPE:사회적기업"}
        self.assertEqual(a.entities("사회적기업 육성", set())["concepts"], want)
        self.assertEqual(a.concept_terms, b.concept_terms)
        self.assertEqual(a.entities("사회적 기업 육성", set())["concepts"], {"CERTIFICATION:사회적기업"})

    def test_rows_without_name_or_id_are_skipped(self):
        rows = rows_like_neo4j()
        rows["concepts"].append({"id": None, "name": "이름만", "region": False})
        rows["concepts"].append({"id": "X:1", "name": None, "region": False})
        idx = GB.GraphIndex.from_neo4j_rows(rows, {})
        self.assertNotIn(None, idx.concept_name)
        self.assertNotIn("X:1", idx.concept_name)


class LoadSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data/graph").mkdir(parents=True)
        for name, rows in (("nodes", NODES), ("edges", EDGES)):
            (self.root / f"data/graph/{name}.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        self.p = patch.object(GB, "_aliases", return_value=ALIASES)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_auto_prefers_neo4j(self):
        repo = FakeRepo(rows_like_neo4j())
        boost = GB.load(4, 30, root=self.root, repo=repo, source="auto")
        self.assertEqual(boost.index.source, "neo4j")
        self.assertEqual(repo.calls, 1)

    def test_auto_falls_back_to_file_when_neo4j_fails(self):
        with self.assertLogs("jiwongak.rag", "WARNING"):
            boost = GB.load(4, 30, root=self.root, repo=FakeRepo(error=RuntimeError("down")), source="auto")
        self.assertEqual(boost.index.source, "file")

    def test_auto_without_repo_uses_file(self):
        self.assertEqual(GB.load(4, 30, root=self.root, repo=None, source="auto").index.source, "file")

    def test_neo4j_only_turns_off_on_failure(self):
        with self.assertLogs("jiwongak.rag", "WARNING"):
            self.assertIsNone(GB.load(4, 30, root=self.root, repo=FakeRepo(error=OSError()), source="neo4j"))
        with self.assertLogs("jiwongak.rag", "WARNING"):
            self.assertIsNone(GB.load(4, 30, root=self.root, repo=None, source="neo4j"))

    def test_file_only_does_not_touch_repo(self):
        repo = FakeRepo(rows_like_neo4j())
        self.assertEqual(GB.load(4, 30, root=self.root, repo=repo, source="file").index.source, "file")
        self.assertEqual(repo.calls, 0)

    def test_weight_zero_is_off_without_queries(self):
        repo = FakeRepo(rows_like_neo4j())
        self.assertIsNone(GB.load(0, 30, root=self.root, repo=repo))
        self.assertEqual(repo.calls, 0)

    def test_source_from_env_and_unknown_value(self):
        repo = FakeRepo(rows_like_neo4j())
        with patch.dict("os.environ", {"RAG_GRAPH_SOURCE": "auto"}):
            self.assertEqual(GB.load(4, 30, root=self.root, repo=repo).index.source, "neo4j")
        with patch.dict("os.environ", {"RAG_GRAPH_SOURCE": "graph"}), self.assertLogs("jiwongak.rag", "WARNING"):
            self.assertEqual(GB.load(4, 30, root=self.root, repo=repo).index.source, "file")
        self.assertEqual(repo.calls, 1)  # 모르는 값은 file: Neo4j를 읽지 않는다

    def test_default_uses_repo_when_available(self):
        # 운영은 이미 RAG_GRAPH_BOOST=4: 이 브랜치가 들어가도 설정을 바꾸기 전엔 예전처럼 파일만 읽는다
        repo = FakeRepo(rows_like_neo4j())
        with patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("RAG_GRAPH_SOURCE", None)
            self.assertEqual(GB.load(4, 30, root=self.root, repo=repo).index.source, "neo4j")
        self.assertEqual(repo.calls, 1)

    def test_nothing_available_is_off(self):
        empty = Path(self.tmp.name) / "none"
        with self.assertLogs("jiwongak.rag", "WARNING"):
            self.assertIsNone(GB.load(4, 30, root=empty, repo=FakeRepo(error=RuntimeError()), source="auto"))

    def test_corrupt_file_falls_back_to_unboosted_search(self):
        (self.root / "data/graph/nodes.jsonl").write_text("{", encoding="utf-8")
        with self.assertLogs("jiwongak.rag", "WARNING"):
            self.assertIsNone(GB.load(4, 30, root=self.root, source="file"))

    def test_fuse_scores_each_notice_once_without_changing_chunk_ranks(self):
        from unittest.mock import Mock

        graph = Mock()
        graph.score.side_effect = lambda notice_id, entities: {"A": 1, "B": 2}[notice_id]
        first = {"notice_id": "A", "chunk_id": "A#0"}
        second = {"notice_id": "A", "chunk_id": "A#1"}
        third = {"notice_id": "B", "chunk_id": "B#0"}
        result = GB.fuse([(0.1, first), (0.1, second), (0.1, third)], graph, {"cats": {"C"}}, 4, 30)
        self.assertEqual(result, [(0.1 + 4/31, third), (0.1 + 4/32, first), (0.1 + 4/33, second)])
        self.assertEqual(graph.score.call_count, 2)


class RetrieverWiringTests(unittest.TestCase):
    def test_status_reports_graph_boost_source(self):
        from agent.rag.hybrid import HybridRetriever

        r = HybridRetriever([], bm25=None)
        self.assertIsNone(r.status()["graph_boost"])
        r.graph_boost = GB.GraphBoost(GB.GraphIndex.from_neo4j_rows(rows_like_neo4j(), {}), rg=None, weight=4, k=30)
        self.assertEqual(r.status()["graph_boost"], {"weight": 4, "index": "neo4j"})

    def test_get_retriever_passes_graph_repo_only_when_boost_on(self):
        from api import dependencies as deps
        from tests.test_search_dependencies import chunk, service

        source, repo = service([chunk()]), object()
        for env, expected in (({"RAG_GRAPH_BOOST": "4"}, {"graph_repo": repo}), ({"RAG_GRAPH_BOOST": "0"}, {})):
            deps.get_retriever.cache_clear()
            try:
                with patch.dict("os.environ", env), patch.object(deps, "get_eligibility_service", return_value=source), \
                        patch.object(deps, "get_graph_repo", return_value=repo), patch("agent.rag.from_env") as factory:
                    deps.get_retriever()
                    self.assertEqual(factory.call_args.kwargs, expected)
            finally:
                deps.get_retriever.cache_clear()


if __name__ == "__main__":
    unittest.main()
