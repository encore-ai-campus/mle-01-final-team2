"""공고 질의 근거 앞뒤 확장(검토 문서 #2)과 리랭커 훅·RRF 격자(#3) 시험. 네트워크·모델·데이터 없이 돈다.

실행: python -m unittest tests.test_notice_qa_expand -v
"""
import asyncio
import importlib.util
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) for m in ("openai", "langgraph", "yaml", "numpy"))


def ch(nid, sec, i, text):
    return {"chunk_id": f"{nid}#{sec}:{i}", "notice_id": nid, "source": "KSTARTUP", "section": sec, "origin": "API", "text": text}


def hit(c, score=1.0):
    return {"chunk": c, "score": score, "dense": 0.9, "rank_bm25": 1, "rank_dense": 1}


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestExpandHits(unittest.TestCase):
    def setUp(self):
        from agent.agents.notice_qa import section_map

        # 2번 청크는 너무 짧아 만들지 않은 경우(번호가 비어도 순서상 이웃으로 본다)
        self.sec = [ch("N1", "support_details", i, f"항목{i} " + "가" * 100) for i in (0, 1, 3, 4, 5)]
        self.other = ch("N1", "apply_method", 0, "온라인 접수")
        self.smap = section_map(self.sec + [self.other])

    def test_chunk_index(self):
        from agent.agents.notice_qa import chunk_index

        self.assertEqual(chunk_index("KSTARTUP:1#att_benefit@f0-12:7"), 7)
        self.assertIsNone(chunk_index("N1#title"))

    def test_single_hit_gets_neighbors(self):
        from agent.agents.notice_qa import context_ids, expand_hits

        out = expand_hits([hit(self.sec[2])], self.smap)  # 3번 → 1번·4번(2번은 없다)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["expand"], "neighbors")
        self.assertEqual(context_ids(out), ["N1#support_details:1", "N1#support_details:3", "N1#support_details:4"])
        self.assertEqual(out[0]["chunk"]["chunk_id"], "N1#support_details:3")  # 대표 청크는 그대로

    def test_two_hits_same_section_merge_whole_section(self):
        from agent.agents.notice_qa import context_ids, expand_hits

        out = expand_hits([hit(self.sec[3]), hit(self.other), hit(self.sec[1])], self.smap)
        self.assertEqual([h["chunk"]["chunk_id"] for h in out], ["N1#support_details:4", "N1#apply_method:0"])  # 뒤 청크는 흡수
        self.assertEqual(out[0]["expand"], "section")
        self.assertEqual(context_ids(out)[:5], [c["chunk_id"] for c in self.sec])
        self.assertNotIn("expanded", out[1])  # 이웃이 없는 구역은 그대로

    def test_cap_limits_section(self):
        from agent.agents.notice_qa import context_ids, expand_hits

        size = len(self.sec[0]["text"])
        out = expand_hits([hit(self.sec[1]), hit(self.sec[2])], self.smap, cap=size * 3)  # 잡힌 1·3번 + 한 칸
        ids = context_ids(out)
        self.assertEqual(len(ids), 3)
        self.assertIn("N1#support_details:1", ids)
        self.assertIn("N1#support_details:3", ids)
        out = expand_hits([hit(self.sec[0]), hit(self.sec[4])], self.smap, cap=size * 2)  # 사이를 다 못 넣으면 잡힌 것만
        self.assertEqual(context_ids(out), ["N1#support_details:0", "N1#support_details:5"])

    def test_unknown_chunk_left_alone(self):
        from agent.agents.notice_qa import expand_hits

        h = hit(ch("N9", "x", 0, "모르는 청크"))
        self.assertEqual(expand_hits([h], self.smap), [h])


class FakeAnswerRouter:
    """grade는 모두 relevant, 답변은 확장으로 들어온 이웃 청크 id를 인용한다."""

    def __init__(self, cite):
        self.cite, self.seen = cite, None

    async def generate(self, role, messages, schema=None):
        import json
        import re

        from agent.llm.providers import Completion

        cands = json.loads(re.search(r"<sources>(.*)</sources>", messages[-1]["content"], re.S).group(1))
        parsed = schema.model_validate({"items": [{"id": c["id"], "label": "relevant"} for c in cands]})
        return Completion(text="", provider="fake", parsed=parsed)

    async def open_stream(self, role, messages):
        self.seen = messages[-1]["content"]
        cite = self.cite

        class H:
            degraded, provider, fallback_depth, usage = False, "fake", 0, None

            async def tokens(self):
                yield f"지원 내용은 항목 3입니다.[{cite}] "

        return H()


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestExpandInGraph(unittest.TestCase):
    def run_qa(self, expand, crag="v2"):
        from agent.agents import build_notice_qa
        from agent.agents.notice_qa import run_qa
        from agent.rag import HybridRetriever
        from tools.graphrag.search import BM25

        chunks = [ch("N1", "support_details", i, f"지원 항목 {i}: 사업화 자금 {i}천만 원") for i in range(4)]
        ret = HybridRetriever(chunks, BM25(chunks))
        r = FakeAnswerRouter("N1#support_details:3")
        qa = build_notice_qa(ret, r, lambda n: {"title": "공고"}, lambda: {"N1"}, crag=crag, expand=expand, reranker=None)

        async def go():
            return [e async for e in run_qa(qa, {"question": "지원 항목 2 금액은?", "notice_ids": ["N1"]})]

        return asyncio.run(go()), r

    def test_neighbor_citation_is_known_when_expanded(self):
        for crag in ("v1", "v2"):
            ev, r = self.run_qa(True, crag)
            done = ev[-1]
            self.assertIn("expand_context", done["tools_used"], crag)
            self.assertIn("N1#support_details:3", done["cited"], crag)  # 이웃 청크 인용이 가드를 통과한다
            self.assertNotIn("OUTPUT_BLOCKED", [e.get("code") for e in ev if e["type"] == "banner"], crag)
            self.assertIn("N1#support_details:3", r.seen)

    def test_off_keeps_old_behaviour(self):
        ev, r = self.run_qa(False)
        done = ev[-1]
        self.assertNotIn("expand_context", done["tools_used"])
        self.assertFalse(any(e["type"] == "expand" for e in ev))

    def test_env_flag(self):
        import os

        from agent.agents import notice_qa as nq

        old = os.environ.pop("NOTICE_QA_EXPAND", None)
        try:
            self.assertEqual(nq.expand_enabled(), nq.EXPAND_DEFAULT)
            os.environ["NOTICE_QA_EXPAND"] = "1"
            self.assertTrue(nq.expand_enabled())
            os.environ["NOTICE_QA_EXPAND"] = "0"
            self.assertFalse(nq.expand_enabled())
            self.assertTrue(nq.expand_enabled(True))
        finally:
            os.environ.pop("NOTICE_QA_EXPAND", None)
            if old is not None:
                os.environ["NOTICE_QA_EXPAND"] = old


class FakeReranker:
    name = "fake"

    def score(self, query, texts):
        return [float("3" in t) for t in texts]  # '3'이 있는 청크를 맨 앞으로


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestReranker(unittest.TestCase):
    def test_off_without_env(self):
        import os

        from agent.rag import rerank

        old = os.environ.pop("RERANKER_MODEL", None)
        try:
            self.assertIsNone(rerank.from_env())
            os.environ["RERANKER_MODEL"] = "no/such-model-anywhere"
            self.assertIsNone(rerank.from_env())  # 라이브러리·로컬 모델이 없으면 끈다(내려받지 않는다)
        finally:
            os.environ.pop("RERANKER_MODEL", None)
            if old is not None:
                os.environ["RERANKER_MODEL"] = old

    def test_rerank_hits_orders_and_falls_back(self):
        from agent.rag.rerank import rerank_hits

        hits = [hit(ch("N1", "s", i, f"t{i}")) for i in range(5)]
        out = rerank_hits(FakeReranker(), "q", hits, 2)
        self.assertEqual([h["chunk"]["chunk_id"] for h in out], ["N1#s:3", "N1#s:0"])
        self.assertEqual(out[0]["rerank"], 1.0)

        class Broken:
            name = "broken"

            def score(self, q, t):
                raise RuntimeError("x")

        self.assertEqual(rerank_hits(Broken(), "q", hits, 2), hits[:2])

    def test_notice_qa_uses_reranker(self):
        from agent.agents import build_notice_qa
        from agent.agents.notice_qa import run_qa
        from agent.rag import HybridRetriever
        from tools.graphrag.search import BM25

        chunks = [ch("N1", "support_details", i, f"지원 항목 {i} 자금") for i in range(4)]
        qa = build_notice_qa(HybridRetriever(chunks, BM25(chunks)), None, lambda n: {}, lambda: {"N1"}, expand=False,
                             reranker=FakeReranker())

        async def go():
            return [e async for e in run_qa(qa, {"question": "지원 항목 자금", "notice_ids": ["N1"]})]

        ev = asyncio.run(go())
        ret = next(e for e in ev if e["type"] == "retrieval")
        self.assertEqual(ret["chunks"][0]["chunk_id"], "N1#support_details:3")
        self.assertIn("rerank", ev[-1]["tools_used"])


@unittest.skipUnless(HAS_DEPS, "openai·langgraph·pyyaml·numpy가 필요하다")
class TestRrfGrid(unittest.TestCase):
    def test_grid_restores_params_and_picks_best(self):
        import sys
        from pathlib import Path
        from unittest import mock

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import retrieval_eval as rv

        class H:
            k, w_bm25, w_dense = 60, 1.0, 1.0

        class RT:
            hybrid = H()

        def fake_eval(rt, methods):
            h = rt.hybrid
            nd = 0.7 if (h.k, h.w_bm25, h.w_dense) == (10, 2.0, 0.5) else 0.6
            m = {"ndcg@10": nd, "recall@5": 0.3, "recall@5_strict": 0.4, "p@5": 0.8, "unjudged@10": 0.1, "neg_false_hit_rate": 0.5}
            return {"methods": {"rrf": m}}, []

        rt = RT()
        with mock.patch.object(rv, "evaluate", fake_eval):
            out = rv.rrf_grid(rt)
        self.assertEqual(len(out["rows"]), 18)
        self.assertEqual((out["best"]["k"], out["best"]["w_bm25"], out["best"]["w_dense"]), (10, 2.0, 0.5))
        self.assertEqual(out["delta_best_vs_baseline"]["ndcg@10"], 0.1)
        self.assertEqual((rt.hybrid.k, rt.hybrid.w_bm25, rt.hybrid.w_dense), (60, 1.0, 1.0))


if __name__ == "__main__":
    unittest.main()
