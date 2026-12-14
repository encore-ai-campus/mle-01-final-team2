import copy
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from tools.evaluate_metric_contract import evaluate
from tools.integrated_eval_metrics import citation_metrics, condition_metrics, retrieval_metrics


FIXTURE = Path(__file__).parent / "fixtures/evaluation/metric_contract_synthetic_v2.json"
SCHEMA = Path(__file__).parents[1] / "schemas/evaluation/e2e-metric-contract-v2.schema.json"


class IntegratedMetricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_v2_schema_and_complete_report_are_deterministic(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator(schema).validate(self.payload)
        first = evaluate(self.payload)
        second = evaluate(copy.deepcopy(self.payload))
        self.assertEqual(first, second)
        self.assertEqual(first["schema_version"], "e2e-metric-contract-v2")
        self.assertFalse(first["official_evaluation"])
        self.assertIsNone(first["integrated_metrics"]["composite_score"])
        self.assertEqual(first["records"]["contract_version"], "e2e-metric-contract-v2")
        self.assertEqual(len(first["case_results"]), len(self.payload["cases"]))
        linked = next(row for row in first["case_results"] if row["case_id"] == "V2-05")
        self.assertEqual(linked["verdict"]["actual"], "ELIGIBLE")
        self.assertEqual(linked["citation_metrics"]["missing_reference_evidence"], ["G5"])
        self.assertEqual(linked["retrieval_metrics"]["case_id"], "V2-05")
        self.assertEqual(linked["condition_metrics"]["status"], "SCORED")
        self.assertEqual(first["verdict"]["execution_failures_excluded"], 1)
        self.assertEqual(first["verdict"]["scored_cases"], 7)
        self.assertEqual(first["verdict"]["unknown_rate"]["denominator"], 7)
        failed = next(row for row in first["case_results"] if row["case_id"] == "V2-06")
        self.assertEqual(failed["failure_types"], ["CONDITION_SEARCH_FAILED", "EVALUATION_UNSCORABLE",
                                                   "EXECUTION_FAILED", "RETRIEVAL_FAILED"])

    def test_condition_metrics_separate_unknown_missing_failure_and_alignment(self):
        report = evaluate(self.payload)["integrated_metrics"]["conditions"]
        self.assertEqual(report["condition_accuracy"], {"numerator": 5, "denominator": 6, "value": 5 / 6})
        self.assertEqual(report["reference_unknown_recall"]["value"], 1.0)
        self.assertEqual(report["condition_search_not_found_cases"], 1)
        self.assertEqual(report["evaluation_failures"], 1)
        self.assertEqual(report["unsafe_fail_as_pass"], 1)
        self.assertEqual(report["omitted_reference_conditions"], 1)
        self.assertEqual(report["extra_predicted_conditions"], 1)
        self.assertEqual(report["attribute_accuracy"]["REVENUE"]["value"], 0.0)

    def test_unapproved_or_wrong_alignment_is_not_guessed(self):
        case = copy.deepcopy(self.payload["cases"][7])
        case["condition_alignment"][0]["approval_status"] = "UNREVIEWED"
        with self.assertRaisesRegex(ValueError, "Unapproved"):
            condition_metrics([case])
        case["condition_alignment"][0]["approval_status"] = "APPROVED"
        case["condition_alignment"][0]["actual_condition_id"] = "missing"
        with self.assertRaisesRegex(ValueError, "absent condition"):
            condition_metrics([case])

    def test_retrieval_preserves_failed_queries_and_distinguishes_missing_qrels(self):
        report = evaluate(self.payload)["integrated_metrics"]["retrieval"]
        self.assertEqual(report["retrieval_failures_included_as_empty"], 1)
        self.assertEqual(report["duplicate_result_ids_ignored"], 1)
        self.assertEqual(report["queries_without_relevant_target"], 1)
        self.assertEqual(report["queries_without_judged_qrels"], 1)
        self.assertEqual(report["metrics"]["hit@1"]["denominator"], 8)
        self.assertEqual(report["metrics"]["hit@1"]["value"], 4 / 8)
        self.assertEqual(report["metrics"]["recall@1"]["denominator"], 7)
        self.assertEqual(report["metrics"]["recall@10"]["denominator"], 7)
        failed = next(row for row in report["cases"] if row["case_id"] == "V2-06")
        self.assertTrue(failed["search_failed"])
        self.assertFalse(failed["hit@10"])

    def test_citation_structure_and_approved_reference_are_separate(self):
        report = evaluate(self.payload)["integrated_metrics"]["citations"]
        self.assertEqual(report["id_validity"]["value"], 3 / 4)
        self.assertEqual(report["search_result_presence"]["value"], 3 / 4)
        self.assertEqual(report["invalid_citation_id_rate"]["value"], 1 / 4)
        self.assertEqual(report["reference_precision"]["value"], 2 / 4)
        self.assertEqual(report["reference_recall"]["value"], 2 / 6)
        self.assertEqual(report["missing_required_evidence_rate"]["value"], 4 / 6)
        self.assertEqual(report["decisions_without_grounded_citation"]["value"], 2 / 5)
        self.assertEqual(report["cases_without_reference_evidence_excluded"], 3)
        different = next(row for row in report["cases"] if row["case_id"] == "V2-05")
        self.assertEqual(different["valid_ids"], ["D5"])
        self.assertEqual(different["missing_reference_evidence"], ["G5"])

    def test_unreviewed_citation_reference_is_excluded_but_structure_is_kept(self):
        report = citation_metrics([{"case_id": "unreviewed", "known_citation_ids": ["D"],
                                    "search_result_ids": [{"id": "D", "rank": 1}],
                                    "actual_citation_ids": ["D"], "reference_citation_ids": ["D"],
                                    "reference_citation_status": "UNREVIEWED"}])
        self.assertEqual(report["id_validity"]["value"], 1.0)
        self.assertIsNone(report["reference_precision"]["value"])
        self.assertEqual(report["cases_with_unapproved_reference_evidence_excluded"], 1)

    def test_retrieval_skips_unjudged_ids_using_existing_qrel_rank_policy(self):
        report = retrieval_metrics([{"case_id": "judged-rank", "retrieval_status": "SUCCESS",
                                     "retrieved_ids": ["UNJUDGED", "REL"],
                                     "relevance": {"UNJUDGED": None, "REL": 1}}])
        self.assertEqual(report["metrics"]["hit@1"]["value"], 1.0)
        self.assertEqual(report["metrics"]["mrr@1"]["value"], 1.0)


if __name__ == "__main__":
    unittest.main()
