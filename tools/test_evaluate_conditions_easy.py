"""쉬운 채점(필드 있음 판정, tools/evaluate_conditions_easy.py) 시험.

실행: python -m unittest tools.test_evaluate_conditions_easy
"""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import evaluate_conditions_easy as E  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402


def gold_row(nid, *fields):
    return {"notice_id": nid, "gold_conditions": [{"field": f} for f in fields], "missed_condition_candidates": []}


class EasyScoreTests(unittest.TestCase):
    def test_counts_by_notice_and_field_not_by_condition(self):
        gold = [gold_row("A", "BUSINESS_AGE", "BUSINESS_AGE", "INDUSTRY"), gold_row("B", "BUSINESS_TYPE")]
        preds = [{"notice_id": "A", "field": "BUSINESS_AGE"},  # 둘 중 하나만 내도 맞다
                 {"notice_id": "A", "field": "REVENUE"},  # 거짓 양성
                 {"notice_id": "B", "field": "BUSINESS_TYPE", "operator": "EQ", "value": "엉뚱한 값"}]  # 값은 보지 않는다
        r = E.score_easy(gold, preds)
        self.assertEqual((r["tp"], r["fp"], r["fn"]), (2, 1, 1))
        self.assertEqual(r["cells"], 2 * len(E.closed_fields()))
        self.assertEqual(r["tn"], r["cells"] - 4)
        self.assertEqual((r["precision"], r["recall"]), (0.6667, 0.6667))
        self.assertEqual(r["focus"]["field"], "BUSINESS_AGE")
        self.assertEqual((r["focus"]["support"], r["focus"]["f1"]), (1, 1.0))

    def test_aliases_map_and_fieldless_ignored(self):
        gold = [gold_row("A", "APPLICANT_ADDRESS", None)]
        preds = [{"notice_id": "A", "field": "RESIDENCE"}, {"notice_id": "A", "field": None}, {"notice_id": "Z", "field": "INDUSTRY"}]
        r = E.score_easy(gold, preds)
        self.assertEqual((r["tp"], r["fp"], r["fn"]), (1, 0, 0))  # 별칭은 같은 필드, 다른 공고 예측은 무시

    def test_missed_candidates_count_as_gold_like_strict_scorer(self):
        gold = [{"notice_id": "A", "gold_conditions": [], "missed_condition_candidates": [{"field": "INDUSTRY"}]}]
        self.assertEqual(E.score_easy(gold, [])["fn"], 1)
        self.assertEqual(E.score_easy(gold, [])["f1"], None)  # 예측이 하나도 없으면 정밀도를 정할 수 없다

    def test_gold_as_prediction_is_perfect(self):
        gold, _ = v12.load_gold()
        r = E.score_easy(gold, E.gold_conditions(gold))
        self.assertEqual((r["f1"], r["fp"], r["fn"]), (1.0, 0, 0))
        self.assertEqual(r["notices"], 30)

    def test_cli_prints_both_scores(self):
        path = ROOT / "data/evaluations/conditions/v1.2/20261129/development/rule_v4/development_conditions.jsonl"
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(E.main(["--predictions", str(path), "--ids", "test6"]), 0)
        d = json.loads(buf.getvalue())
        self.assertEqual(d["strict"]["f1"], 0.3429)  # 결정 기록의 규칙 v4 시험 6 점수
        self.assertEqual((d["easy"]["tp"], d["easy"]["fp"], d["easy"]["fn"]), (9, 0, 9))


class CandidateStageTests(unittest.TestCase):
    def test_rule_v5_age_candidates(self):
        import report_candidate_stage as rc

        r = rc.build()["extractors"]["rule_v5"]
        self.assertEqual(r["all30"]["age"]["support"], 9)
        self.assertEqual((r["all30"]["age"]["predicted"], r["all30"]["age"]["tp"]), (7, 7))
        self.assertEqual({m["notice_id"] for m in r["missed_age"]}, {"KSTARTUP:178507", "KSTARTUP:177051"})
        self.assertEqual(r["test6"]["strict_f1"], 0.3333)


if __name__ == "__main__":
    unittest.main()
