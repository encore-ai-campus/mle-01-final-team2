"""임베딩 파인튜닝 도구(tools/embedding_finetune.py)의 GPU 없는 부분 시험.

실행: python -m unittest tests.test_embedding_finetune -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import embedding_finetune as ft


class SplitAndSampleTest(unittest.TestCase):
    def test_split_is_stable_per_notice(self):
        self.assertEqual(ft.split_of("PBLN_1"), ft.split_of("PBLN_1"))
        shares = [ft.split_of(f"N{i}") == "val" for i in range(2000)]
        self.assertTrue(0.05 < sum(shares) / 2000 < 0.15)

    def test_sample_skips_short_and_prefers_distinct_sections(self):
        long = "가" * 100
        corpus = [{"chunk_id": "n1#a:0", "notice_id": "n1", "text": long}, {"chunk_id": "n1#a:1", "notice_id": "n1", "text": long},
                  {"chunk_id": "n1#b:0", "notice_id": "n1", "text": long}, {"chunk_id": "n1#c:0", "notice_id": "n1", "text": "짧다"}]
        got = ft.sample_chunks(corpus, per_notice=2)
        self.assertEqual(len(got), 2)
        self.assertEqual({g["chunk_id"].split("#")[1][0] for g in got}, {"a", "b"})  # 같은 섹션 둘보다 다른 섹션 먼저
        self.assertNotIn("n1#c:0", {g["chunk_id"] for g in got})


class LeakTest(unittest.TestCase):
    def test_exact_and_near_duplicates_score_high(self):
        ev = ["예비창업자 사업화 자금 지원"]
        self.assertEqual(ft.leak_score("예비창업자  사업화 자금지원", ev), 1.0)
        self.assertGreaterEqual(ft.leak_score("예비창업자 사업화 자금 지원사업", ev), ft.LEAK_JACCARD)
        self.assertLess(ft.leak_score("스마트공장 설비 구축 보조금", ev), 0.2)


class ParseTest(unittest.TestCase):
    def test_parse_queries(self):
        self.assertEqual(ft.parse_queries('```json\n{"queries": ["청년 창업 공간", "청년이 입주할 사무실 지원 있나요?"]}\n```'),
                         ["청년 창업 공간", "청년이 입주할 사무실 지원 있나요?"])
        self.assertEqual(ft.parse_queries("모르겠다"), [])
        self.assertEqual(ft.parse_queries('{"queries": ["가", 3, "수출 바우처"]}'), ["수출 바우처"])


class TagPathTest(unittest.TestCase):
    def test_tagged_paths(self):
        self.assertEqual(ft._syn_path("").name, "synthetic.jsonl")
        self.assertEqual(ft._trip_path("natural").name, "triplets_natural.jsonl")
        self.assertIn("문장형", ft.GEN_SYSTEM_NATURAL)


class NegativeTest(unittest.TestCase):
    def test_pick_negative_skips_positive_notice_and_near_ties(self):
        ranked = [("p#a:0", "P", 0.9)] * 4 + [("p#b:0", "P", 0.8), ("x#a:0", "X", 0.89), ("y#a:0", "Y", 0.7)]
        self.assertEqual(ft.pick_negative(ranked, "P", pos_score=0.9), "y#a:0")  # X는 정답 점수의 95% 이상이라 거짓 오답일 수 있다
        self.assertIsNone(ft.pick_negative(ranked[:5], "P", 0.9))


if __name__ == "__main__":
    unittest.main()
