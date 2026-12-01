"""tools/eval_stats.py: 공고 단위 부트스트랩 구간과 짝 비교 검정."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import eval_stats as es  # noqa: E402

V4 = ROOT / "data/evaluations/conditions/v1.2/20261129/development/rule_v4/development_conditions.jsonl"


class PrfCiTest(unittest.TestCase):
    def test_point_is_micro_and_inside_interval(self):
        counts = [(2, 1, 3), (0, 2, 1), (4, 0, 0), (1, 1, 1), (0, 0, 2)]
        r = es.bootstrap_prf_ci(counts, reps=500, seed=1)
        p, rc, f = es.prf(7, 4, 7)
        self.assertAlmostEqual(r["f1"]["point"], round(f, 4))
        self.assertAlmostEqual(r["precision"]["point"], round(p, 4))
        self.assertAlmostEqual(r["recall"]["point"], round(rc, 4))
        for k in ("precision", "recall", "f1"):
            self.assertLessEqual(r[k]["low"], r[k]["point"])
            self.assertGreaterEqual(r[k]["high"], r[k]["point"])
        self.assertEqual(r["clusters"], 5)

    def test_fixed_seed_is_reproducible(self):
        counts = [(1, 0, 1), (0, 1, 2), (3, 1, 0)]
        self.assertEqual(es.bootstrap_prf_ci(counts, 300, 7), es.bootstrap_prf_ci(counts, 300, 7))

    def test_identical_notices_give_zero_width(self):
        r = es.bootstrap_prf_ci([(1, 1, 1)] * 10, reps=200)
        self.assertEqual(r["f1"]["low"], r["f1"]["high"])
        self.assertEqual(r["f1"]["se"], 0.0)

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            es.bootstrap_prf_ci([])


class AccuracyCiTest(unittest.TestCase):
    def test_wilson_known_value(self):
        w = es.wilson_ci(50, 100)
        self.assertAlmostEqual(w["low"], 0.4038, places=3)
        self.assertAlmostEqual(w["high"], 0.5962, places=3)

    def test_cluster_bootstrap_wider_than_wilson(self):
        clusters = [(720, 720)] * 5 + [(0, 720)] * 5
        r = es.bootstrap_accuracy_ci(clusters, reps=500)
        self.assertEqual(r["accuracy"]["point"], 0.5)
        self.assertGreater(r["accuracy"]["high"] - r["accuracy"]["low"], r["wilson_iid"]["high"] - r["wilson_iid"]["low"])


class PairedTestsTest(unittest.TestCase):
    def test_mcnemar_exact(self):
        self.assertEqual(es.mcnemar_exact(0, 5)["p_value"], 0.0625)
        self.assertEqual(es.mcnemar_exact(3, 3)["p_value"], 1.0)
        self.assertAlmostEqual(es.mcnemar_exact(1, 9)["p_value"], 2 * 11 / 1024, places=6)
        self.assertEqual(es.mcnemar_exact(0, 0)["p_value"], 1.0)

    def test_wilcoxon_all_positive(self):
        r = es.wilcoxon_signed_rank([0] * 5, [1, 2, 3, 4, 5])
        self.assertEqual(r["n_nonzero"], 5)
        self.assertEqual(r["w_plus"], 15.0)
        self.assertAlmostEqual(r["p_value"], 2 / 32)

    def test_wilcoxon_drops_zeros_and_handles_ties(self):
        r = es.wilcoxon_signed_rank([0, 0, 0, 0.5], [1, 1, -1, 0.5])
        self.assertEqual(r["n_nonzero"], 3)
        self.assertEqual(r["w_plus"], 4.0)
        self.assertEqual(r["p_value"], 1.0)

    def test_wilcoxon_no_difference(self):
        self.assertEqual(es.wilcoxon_signed_rank([0.1, 0.2], [0.1, 0.2])["p_value"], 1.0)

    def test_paired_bootstrap_identical_systems(self):
        c = [(1, 2, 0), (0, 1, 1), (2, 0, 2)]
        r = es.paired_bootstrap(c, c, reps=200)
        self.assertEqual((r["point"], r["low"], r["high"], r["p_value"]), (0.0, 0.0, 0.0, 1.0))

    def test_paired_bootstrap_direction(self):
        a = [(0, 1, 1)] * 6
        b = [(1, 0, 0)] * 6
        r = es.paired_bootstrap(a, b, reps=200)
        self.assertEqual(r["point"], 1.0)
        self.assertGreater(r["low"], 0)

    def test_power(self):
        self.assertAlmostEqual(es.mdd(0.05), 2.8016 * 0.05, places=3)
        self.assertEqual(es.notices_needed(0.05, 30, es.mdd(0.05)), 30)
        self.assertGreater(es.notices_needed(0.05, 30, 0.05), es.notices_needed(0.05, 30, 0.10))
        self.assertEqual(set(es.power_table(0.05, 30)["notices_needed"]), {"+5%p", "+10%p"})


@unittest.skipUnless(V4.exists(), "규칙 v4 예측 파일 없음")
class WiringTest(unittest.TestCase):
    def test_v12_score_ci_keeps_default_output(self):
        import evaluate_conditions_v12 as v12

        preds = [json.loads(x) for x in V4.read_text(encoding="utf-8").splitlines() if x.strip()]
        base = v12.score(preds)
        with_ci = v12.score(preds, ci=True, reps=200)
        self.assertNotIn("ci", base)
        self.assertEqual({k: v for k, v in with_ci.items() if k != "ci"}, base)
        self.assertEqual(with_ci["ci"]["f1"]["point"], base["f1"])
        self.assertEqual(with_ci["ci"]["clusters"], 30)

    def test_compare_same_predictions(self):
        preds = [json.loads(x) for x in V4.read_text(encoding="utf-8").splitlines() if x.strip()]
        r = es.compare_predictions(preds, preds, reps=200)
        self.assertEqual(r["mcnemar_gold_conditions"]["discordant"], 0)
        self.assertEqual(r["wilcoxon_per_notice_f1"]["p_value"], 1.0)
        self.assertEqual(r["paired_bootstrap_micro_f1"]["point"], 0.0)
        self.assertEqual(r["gold_conditions"], r["mcnemar_gold_conditions"]["both_hit"] + r["mcnemar_gold_conditions"]["neither"])

    def test_verdict_accuracy_ci(self):
        import verdict_accuracy as va

        pairs = [(va.NEEDS_CHECK, va.NEEDS_CHECK)] * 3 + [(va.NOT_ELIGIBLE, va.NEEDS_CHECK)]
        self.assertNotIn("accuracy_ci", va.score(pairs))
        r = va.score(pairs, [(2, 2), (1, 2)])
        self.assertEqual(r["accuracy"], 0.75)
        self.assertLessEqual(r["accuracy_ci"]["low"], 0.75)
        self.assertGreaterEqual(r["accuracy_ci"]["high"], 0.75)
        self.assertEqual(r["accuracy_ci"]["clusters"], 2)

    def test_mlflow_extraction_ci(self):
        import eval_mlflow

        pn = {"B": {"tp": 1, "fp": 0, "fn": 1}, "A": {"tp": 0, "fp": 1, "fn": 2}}
        r = eval_mlflow.extraction_ci(pn)
        self.assertEqual(r["f1"]["point"], round(es.prf(1, 1, 3)[2], 4))
        self.assertEqual(r, eval_mlflow.extraction_ci(dict(reversed(list(pn.items())))))


if __name__ == "__main__":
    unittest.main()
