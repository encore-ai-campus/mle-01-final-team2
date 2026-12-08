"""임베딩 5종 RAG 답변 비교 도구(tools/rag_embed_compare.py) 시험. 외부 API·엔진·데이터 없이 순수 함수만 본다.

실행: python -m unittest tests.test_rag_embed_compare -v
"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import rag_embed_compare as rc  # noqa: E402


def chunk(nid, i, text="본문"):
    return {"chunk_id": f"{nid}#c:{i}", "notice_id": nid, "section": "title_summary", "text": text}


def ctx3():
    ranked = [(0.9, chunk("A", 0)), (0.8, chunk("A", 1)), (0.7, chunk("B", 0)), (0.6, chunk("C", 0, "가" * 2000))]
    return rc.select_context(ranked, {"A": "공고A", "B": "공고B"}, k=3)


class ContextTest(unittest.TestCase):
    def test_one_chunk_per_notice_in_rank_order(self):
        ctx = ctx3()
        self.assertEqual([s["notice_id"] for s in ctx], ["A", "B", "C"])
        self.assertEqual([s["id"] for s in ctx], ["s1", "s2", "s3"])
        self.assertEqual(ctx[0]["chunk_id"], "A#c:0")
        self.assertEqual(len(ctx[2]["text"]), rc.CONTEXT_CHARS)
        self.assertEqual(ctx[2]["title"], "")

    def test_sources_and_messages(self):
        ctx = ctx3()
        rows = rc.sources_payload(ctx, reverse=True)
        self.assertEqual([r["id"] for r in rows], ["s3", "s2", "s1"])
        self.assertEqual(set(rows[0]), {"id", "공고", "구역", "원문"})
        m = rc.gen_messages("SYS", ctx, "질문?")
        self.assertEqual(m[0]["content"], "SYS")
        self.assertTrue(m[1]["content"].startswith("<sources>") and m[1]["content"].endswith("질문: 질문?"))
        j = rc.judge_messages(ctx, "질문?", "답", reverse=True)
        payload = j[1]["content"].split("<sources>")[1].split("</sources>")[0]
        self.assertEqual(json.loads(payload)[0]["id"], "s3")
        self.assertIn("<answer>답</answer>", j[1]["content"])


class ParseTest(unittest.TestCase):
    def test_citations(self):
        c = rc.parse_citations("가.[s1][s2] 나.[s1] 다.[s9]", ctx3())
        self.assertEqual(c["cited_ids"], ["s1", "s2"])
        self.assertEqual(c["invalid_ids"], ["s9"])
        self.assertEqual(c["citations"], 4)
        self.assertEqual(c["cited_notices"], ["A", "B"])

    def test_judge_clamps_and_rejects_garbage(self):
        j = rc.parse_judge('앞말 {"claims_total": 2, "claims_supported": 5, "cited_sentences": 1, "citations_correct": 3, '
                           '"refusal": false, "usefulness": 9, "recommended": ["s1"]}')
        self.assertEqual(j["claims_supported"], 2)
        self.assertEqual(j["citations_correct"], 1)
        self.assertEqual(j["usefulness"], 5)
        self.assertIsNone(rc.parse_judge("JSON 아님"))
        s = rc.judge_scores({"claims_total": 0, "claims_supported": 0, "cited_sentences": 0, "citations_correct": 0, "refusal": True, "usefulness": 4})
        self.assertIsNone(s["faithfulness"])
        self.assertIsNone(s["citation_precision"])


class ScoreTest(unittest.TestCase):
    def rec(self, answer, kind="normal", qid="Q01", refusal=False, useful=4):
        j = {"claims_total": 2, "claims_supported": 1, "cited_sentences": 2, "citations_correct": 2, "refusal": refusal, "usefulness": useful, "recommended": []}
        return {"qid": qid, "kind": kind, "model": "m", "ndcg@10": 0.5, "answer": answer, "context": ctx3(), "judge_a": j, "judge_b": dict(j, usefulness=useful - 1),
                "gen_usage": {"prompt_tokens": 1000, "completion_tokens": 100, "reasoning_tokens": 40}, "gen_latency_s": 2.0, "retrieval_latency_ms": 30.0,
                "judge_a_usage": {"prompt_tokens": 500, "completion_tokens": 50}, "judge_b_usage": {"prompt_tokens": 500, "completion_tokens": 50}}

    def test_correctness_uses_qrels(self):
        x = rc.item_score(self.rec("가.[s1] 나.[s2]"), {"A": 2, "B": 0, "C": 2})
        self.assertTrue(x["ctx_has_rel2"])
        self.assertTrue(x["ans_has_rel2"])
        self.assertEqual(x["rel2_use_rate"], 0.5)
        self.assertEqual(x["cited_precision_rel1"], 0.5)
        self.assertEqual(x["cited_irrelevant"], 1)
        self.assertEqual(x["faithfulness"], 0.5)
        self.assertEqual(x["usefulness"], 3.5)
        self.assertFalse(x["wrong_refusal"])

    def test_unjudged_notices_left_out(self):
        x = rc.item_score(self.rec("가.[s2]"), {"A": 2})
        self.assertFalse(x["ans_has_rel2"])
        self.assertIsNone(x["cited_precision_rel1"])

    def test_refusals(self):
        x = rc.item_score(self.rec("없습니다.", refusal=True), {"A": 2})
        self.assertTrue(x["wrong_refusal"])
        n = rc.item_score(self.rec("없습니다.", kind="negative", qid="N01", refusal=True), {})
        self.assertTrue(n["refusal_correct"])

    def test_aggregate_cost_and_blocks(self):
        items = [rc.item_score(self.rec("가.[s1]"), {"A": 2}), rc.item_score(self.rec("가.[s1]", qid="S01"), {"A": 1}),
                 rc.item_score(self.rec("없음", kind="negative", qid="N01", refusal=True), {})]
        s = rc.aggregate(items, price_in=1.0, price_out=10.0)
        self.assertEqual(s["normal"]["n"], 2)
        self.assertEqual(s["sentence"]["n"], 1)
        self.assertEqual(s["keyword"]["ans_has_rel2"], 1.0)
        self.assertEqual(s["negative"]["refusal_correct_rate"], 1.0)
        self.assertEqual(s["cost"]["gen_tokens_in"], 3000)
        self.assertAlmostEqual(s["cost"]["gen_cost_usd"], 3000 / 1e6 + 300 / 1e6 * 10, places=6)
        self.assertEqual(s["latency"]["gen_median_s"], 2.0)


class StatsTest(unittest.TestCase):
    def test_kappa(self):
        self.assertEqual(rc.cohen_kappa([True, False, True, False], [True, False, True, False]), 1.0)
        self.assertEqual(rc.cohen_kappa([True, True], [True, True]), 1.0)
        self.assertIsNone(rc.cohen_kappa([1], [1, 2]))

    def test_spearman(self):
        self.assertEqual(rc.spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)
        self.assertEqual(rc.spearman([1, 2, 3, 4], [4, 3, 2, 1]), -1.0)
        self.assertIsNone(rc.spearman([1, None], [1, 2]))

    def test_paired_diff(self):
        d = rc.paired_diff({"q1": 1.0, "q2": 0.5, "q3": None}, {"q1": 0.5, "q2": 0.5, "q3": 1.0})
        self.assertEqual((d["n"], d["wins"], d["ties"], d["losses"]), (2, 1, 1, 0))
        self.assertEqual(d["mean"], 0.25)

    def test_agreement(self):
        j = {"claims_total": 2, "claims_supported": 2, "cited_sentences": 1, "citations_correct": 1, "refusal": False, "usefulness": 5, "recommended": []}
        a = rc.judge_agreement([{"judge_a": j, "judge_b": dict(j, usefulness=4)}, {"judge_a": j, "judge_b": j}])
        self.assertEqual(a["pairs"], 2)
        self.assertEqual(a["refusal_agree"], 1.0)
        self.assertEqual(a["usefulness_exact"], 0.5)
        self.assertEqual(a["usefulness_within1"], 1.0)
        self.assertEqual(rc.judge_agreement([])["pairs"], 0)

    def test_mlflow_runs(self):
        s = {"normal": {"n": 1, "ndcg@10": 0.5, "usefulness": None}, "sentence": {"n": 0}, "keyword": {"n": 1},
             "negative": {"n": 1, "refusal_correct_rate": 1.0}, "cost": {"gen_cost_usd": 0.1}, "latency": {"gen_median_s": None}}
        res = {"measured_at": "2026-12-08", "config": {"top_notices": 5, "context_chars": 1200, "gen_model": "g", "judge_model": "j", "prompt_version": "p",
                                                      "qrels": "x/v2_sentence/qrels.jsonl"},
               "models": {"kure-v1": {"summary": s, "judge_agreement": {"pairs": 3}, "diff_vs_openai": {"usefulness": {"mean": 0.2}, "ndcg@10": {"mean": 0.1}, "x": None}}}}
        r = rc.mlflow_runs(res)[0]
        self.assertEqual(r["name"], "kure-v1-rag")
        self.assertEqual(r["params"]["qrels"], "v2_sentence")
        self.assertEqual(r["metrics"]["normal_ndcg_at_10"], 0.5)
        self.assertNotIn("normal_usefulness", r["metrics"])
        self.assertEqual(r["metrics"]["usefulness_diff_vs_openai"], 0.2)
        self.assertEqual(r["metrics"]["ndcg_at_10_diff_vs_openai"], 0.1)
        self.assertTrue(all(re.fullmatch(r"[A-Za-z0-9_./ -]+", k) for k in r["metrics"]))
        self.assertEqual(r["metrics"]["judge_pairs"], 3)
        self.assertEqual(r["tags"]["baseline_role"], "candidate")

    def test_arms_match_adr(self):
        self.assertEqual(set(rc.ARMS), {"openai-3-small", "kure-v1", "bge-m3", "embeddinggemma-2", "embeddinggemma-2-ft-nat"})
        self.assertEqual((rc.ARMS["embeddinggemma-2-ft-nat"]["k"], rc.ARMS["embeddinggemma-2-ft-nat"]["w_dense"]), (30, 8.0))
        self.assertEqual(rc.ARMS["openai-3-small"]["w_dense"], 1.0)


if __name__ == "__main__":
    unittest.main()
