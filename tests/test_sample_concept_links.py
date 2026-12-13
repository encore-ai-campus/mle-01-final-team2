"""조건→개념 연결 표본 도구(tools/sample_concept_links.py)의 층 나누기·가중 정밀도(Aura 없이)."""
from __future__ import annotations

import unittest

from tools import sample_concept_links as S


def link(attr, value, name, cid="C", ev=""):
    return {"attribute": attr, "value": value, "concept_name": name, "concept_id": cid, "cond_id": cid, "evidence": ev,
            "notice_id": "N", "title": "T"}


class StratumTests(unittest.TestCase):
    def test_applicant_type_exact_vs_alias(self):
        self.assertEqual(S.stratum(link("applicant_type", '{"labels": ["대학생"]}', "대학생")), "applicant_type_exact")
        self.assertEqual(S.stratum(link("applicant_type", '{"labels": ["대학 재학생"]}', "대학생")), "applicant_type_alias")

    def test_hint_flags_pre_certification(self):
        x = link("certification", '{"labels": ["사회적기업", "예비사회적기업"]}', "사회적기업", ev="(예비)사회적기업")
        self.assertIn("예비", S.hint(x))
        self.assertEqual(S.hint(link("region", '{"concept_id": "REGION:1"}', "서울특별시", ev="supt_regin=서울")), "")


class DrawAndScoreTests(unittest.TestCase):
    def test_small_strata_full_and_weights(self):
        links = [link("applicant_type", '{"labels": ["대학생"]}', "대학생", cid=f"A{i}") for i in range(90)]
        links += [link("industry", '["제조업"]', "제조업", cid=f"I{i}") for i in range(3)]
        rows = S.draw(links, seed=1)
        app = [r for r in rows if r["stratum"] == "applicant_type_exact"]
        self.assertEqual(len(app), 30)
        self.assertEqual(app[0]["weight"], 3.0)
        self.assertEqual(sum(r["stratum"] == "industry" for r in rows), 3)

    def test_weighted_precision_ignores_unknown(self):
        rows = [{"stratum": "a", "weight": "10", "판정": "O"}, {"stratum": "a", "weight": "10", "판정": "X"},
                {"stratum": "b", "weight": "1", "판정": "O"}, {"stratum": "b", "weight": "1", "판정": "?"}]
        out = S.score(rows)
        self.assertEqual(out["strata"]["a"]["precision"], 0.5)
        self.assertEqual(out["weighted_precision"], round(11 / 21, 4))


if __name__ == "__main__":
    unittest.main()
