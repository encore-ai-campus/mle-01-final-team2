"""그래프 신호 융합(tools/eval_graph_fusion.py): 개체 찾기·공고 점수·RRF 더하기(데이터 없이)."""
from __future__ import annotations

import unittest

from tools import eval_graph_fusion as F

NODES = [
    {"label": "Concept", "concept_id": "REGION:11", "scheme": "REGION", "name": "서울특별시"},
    {"label": "Concept", "concept_id": "REGION:1111", "scheme": "REGION", "name": "종로구"},
    {"label": "Concept", "concept_id": "AT:예비창업자", "scheme": "APPLICANT_TYPE", "name": "예비창업자"},
    {"label": "Concept", "concept_id": "BT:창업기업", "scheme": "BUSINESS_TYPE", "name": "창업기업"},
    {"label": "Concept", "concept_id": "BT:초기창업기업", "scheme": "BUSINESS_TYPE", "name": "초기창업기업"},
    {"label": "SupportCategory", "category_id": "CAT:1", "name": "시설ㆍ공간ㆍ보육"},
    {"label": "Notice", "notice_id": "A"}, {"label": "Notice", "notice_id": "B"},
]
EDGES = [
    {"type": "WITHIN", "from": "REGION:1111", "to": "REGION:11"},
    {"type": "HAS_REQUIREMENT", "from": "A", "to": "A#R"}, {"type": "HAS_CONDITION", "from": "A#R", "to": "c1"},
    {"type": "ABOUT", "from": "c1", "to": "AT:예비창업자"}, {"type": "HAS_CONDITION", "from": "A#R", "to": "c2"},
    {"type": "ABOUT", "from": "c2", "to": "REGION:1111"}, {"type": "IN_SUPPORT_CATEGORY", "from": "A", "to": "CAT:1"},
    {"type": "HAS_REQUIREMENT", "from": "B", "to": "B#R"}, {"type": "HAS_CONDITION", "from": "B#R", "to": "c3"},
    {"type": "ABOUT", "from": "c3", "to": "BT:창업기업"},
]


class GraphIndexTests(unittest.TestCase):
    def setUp(self):
        self.g = F.GraphIndex(NODES, EDGES, {"예비 창업자": "AT:예비창업자"})

    def test_entities_prefer_longest_name(self):
        ent = self.g.entities("초기창업기업 공간 입주", set())
        self.assertEqual(ent["concepts"], {"BT:초기창업기업"})  # '창업기업'이 다시 걸리지 않는다
        self.assertEqual(ent["cats"], {"시설ㆍ공간ㆍ보육"})

    def test_score_counts_signal_kinds_with_region_hierarchy(self):
        ent = self.g.entities("서울 예비창업자 공간", {"REGION:11"})
        self.assertEqual(self.g.score("A", ent), 3)  # 개념 + 지역(종로구는 서울 하위) + 분야
        self.assertEqual(self.g.score("B", ent), 0)

    def test_fuse_moves_graph_match_up_and_noop_without_signal(self):
        base = [(0.5, {"notice_id": "B"}), (0.4, {"notice_id": "A"})]
        ent = self.g.entities("예비창업자 지원", set())
        self.assertEqual([c["notice_id"] for _, c in F.fuse(base, self.g, ent, 8, 30)], ["A", "B"])
        empty = {"concepts": set(), "regions": set(), "cats": set()}
        self.assertIs(F.fuse(base, self.g, empty, 8, 30), base)


class CvTests(unittest.TestCase):
    def test_cv_picks_better_weight(self):
        per = {0.0: {f"q{i}": 0.5 for i in range(10)}, 1.0: {f"q{i}": 0.6 for i in range(10)}}
        out = F.cv_pick(per, repeats=2)
        self.assertEqual(out["picked"], {1.0: 10})
        self.assertEqual(out["ndcg@10_cv"], 0.6)


if __name__ == "__main__":
    unittest.main()
