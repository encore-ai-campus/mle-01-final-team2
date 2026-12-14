import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.e2e_metric_contract import reference_records_sha256, validate_records, verify_official_dataset
from tools.evaluate_metric_contract import evaluate
from tools.reason_code_metrics import evaluate_reason_codes


class ReasonCodeMetricTests(unittest.TestCase):
    def test_exact_partial_extra_empty_and_unlabelled(self):
        rows = [
            {"case_id": "a", "reference_codes": ["REQ_UNPARSED"], "predicted_codes": ["REQ_UNPARSED"], "reference_verdict": "ELIGIBLE", "predicted_verdict": "ELIGIBLE"},
            {"case_id": "b", "reference_codes": ["PROFILE_MISSING", "UNKNOWN_CONDITION"], "predicted_codes": ["PROFILE_MISSING"], "reference_verdict": "ELIGIBLE", "predicted_verdict": "ELIGIBLE"},
            {"case_id": "c", "reference_codes": [], "predicted_codes": ["SYNTHETIC_UNREGISTERED"], "reference_verdict": "UNKNOWN", "predicted_verdict": "UNKNOWN"},
            {"case_id": "d", "predicted_codes": ["REQ_UNPARSED"]},
        ]
        result = evaluate_reason_codes(rows, registered_codes={"REQ_UNPARSED", "PROFILE_MISSING", "UNKNOWN_CONDITION"})
        self.assertEqual(result["labelled_cases"], 3)
        self.assertEqual(result["unlabelled_cases_excluded"], 1)
        self.assertEqual(result["exact_set_match_rate"], 1 / 3)
        self.assertEqual(result["micro"]["tp"], 2)
        self.assertEqual(result["micro"]["fp"], 1)
        self.assertEqual(result["micro"]["fn"], 1)
        self.assertEqual(result["missing_code_counts"], {"UNKNOWN_CONDITION": 1})
        self.assertEqual(result["extra_code_counts"], {"SYNTHETIC_UNREGISTERED": 1})
        self.assertEqual(result["unregistered_codes"], ["SYNTHETIC_UNREGISTERED"])
        self.assertEqual(result["verdict_reason_cross_tab"]["verdict_match_reason_mismatch"], 2)

    def test_duplicate_codes_deduplicated_and_counted(self):
        result = evaluate_reason_codes([{"case_id": "a", "reference_codes": ["REQ_UNPARSED", "REQ_UNPARSED"],
                                        "predicted_codes": ["REQ_UNPARSED", "REQ_UNPARSED", "REQ_UNPARSED"]}])
        self.assertEqual(result["exact_set_match_rate"], 1.0)
        self.assertEqual(result["duplicate_code_occurrences_ignored"], 3)

    def test_duplicate_case_and_invalid_code_rejected(self):
        row = {"case_id": "a", "reference_codes": [], "predicted_codes": []}
        with self.assertRaises(ValueError): evaluate_reason_codes([row, row])
        with self.assertRaises(ValueError): evaluate_reason_codes([{**row, "predicted_codes": [""]}])


class ContractTests(unittest.TestCase):
    def test_synthetic_fixture_validates(self):
        path = Path(__file__).parent / "fixtures/evaluation/metric_contract_synthetic.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(validate_records(payload["cases"])["records"], 5)
        self.assertEqual(payload["run"]["mode"], "synthetic")
        scored = evaluate(payload)
        self.assertEqual(scored["verdict"]["scored_cases"], 4)
        self.assertEqual(scored["verdict"]["accuracy"], 1.0)
        self.assertFalse(scored["official_performance_claim"])
        metrics = evaluate_reason_codes([
            {"case_id": r["case_id"], **({"reference_codes": r["reference_reason_codes"]}
                                      if "reference_reason_codes" in r else {}),
             "predicted_codes": r["actual_reason_codes"]}
            for r in payload["cases"]])
        self.assertEqual(metrics["unlabelled_cases_excluded"], 1)
        self.assertEqual(metrics["labelled_cases"], 4)

    def test_duplicate_pair_and_bad_rank_rejected(self):
        base = {"case_id": "a", "run_id": "r", "search_result_ids": [{"id": "d", "rank": 1}]}
        with self.assertRaises(ValueError): validate_records([base, base])
        with self.assertRaises(ValueError): validate_records([{**base, "search_result_ids": [{"id": "d", "rank": 0}]}])

    def test_unreviewed_and_tampered_official_inputs_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dataset_file = folder / "dataset.json"
            dataset_file.write_text('{"cases":[]}', encoding="utf-8")
            dataset_digest = hashlib.sha256(dataset_file.read_bytes()).hexdigest()
            label_digest = reference_records_sha256([])
            artifact = folder / "approval.json"
            approval_record = {"dataset_id": "synthetic-only", "review_status": "APPROVED", "review_complete": True,
                               "approval_mode": "HUMAN_REVIEW_COMPLETE", "dataset_sha256": dataset_digest,
                               "reference_records_sha256": label_digest}
            artifact.write_text(json.dumps(approval_record), encoding="utf-8")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            approved = {"dataset_id": "synthetic-only", "review_status": "APPROVED", "review_complete": True,
                        "dataset_artifact": "dataset.json", "dataset_sha256": dataset_digest,
                        "approval": {"mode": "HUMAN_REVIEW_COMPLETE", "artifact": "approval.json", "sha256": digest}}
            self.assertEqual(verify_official_dataset(folder, approved)["review_status"], "APPROVED")
            for manifest in ({}, {**approved, "review_complete": False},
                             {**approved, "approval": {**approved["approval"], "sha256": "0" * 64}}):
                with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                    verify_official_dataset(folder, manifest)
            pending_record = {**approval_record, "review_status": "PENDING", "review_complete": False}
            pending_artifact = folder / "pending-approval.json"
            pending_artifact.write_text(json.dumps(pending_record), encoding="utf-8")
            pending_manifest = {**approved, "review_status": "PENDING", "review_complete": False,
                                "approval": {**approved["approval"], "artifact": "pending-approval.json",
                                             "sha256": hashlib.sha256(pending_artifact.read_bytes()).hexdigest()}}
            # Changing only the manifest status to APPROVED cannot promote pending human-review evidence.
            with self.assertRaises(ValueError):
                verify_official_dataset(folder, {**pending_manifest, "review_status": "APPROVED", "review_complete": True})

    def test_official_mode_requires_review_manifest_before_scoring(self):
        payload = {"contract_version": "e2e-metric-contract-v2",
                   "run": {"run_id": "r", "mode": "official", "config": {},
                           "data_version": "dataset", "data_sha256": "0" * 64}, "cases": []}
        with self.assertRaisesRegex(ValueError, "blocked"):
            evaluate(payload)
        v1 = {**payload, "contract_version": "e2e-metric-contract-v1"}
        with self.assertRaisesRegex(ValueError, "v2 is required"):
            evaluate(v1)

    def test_official_mode_accepts_only_hash_matched_reviewed_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dataset = folder / "dataset.json"
            approval = folder / "approval.json"
            dataset.write_text('{"frozen":true}', encoding="utf-8")
            case = {"case_id": "SYN-A", "run_id": "official-run", "notice_id": "SYN-N", "track_id": "T", "profile_id": "P",
                    "reference_verdict": "ELIGIBLE", "actual_verdict": "ELIGIBLE", "reference_reason_codes": [], "actual_reason_codes": [],
                    "reference_condition_states": {}, "actual_condition_states": {}, "reference_conditions": [], "actual_conditions": [],
                    "condition_search_status": "COMPLETED", "search_result_ids": [], "relevance": {"REL": 1},
                    "retrieval_status": "SUCCESS", "reference_citation_ids": [], "reference_citation_status": "UNAVAILABLE",
                    "actual_citation_ids": [], "known_citation_ids": [], "execution_status": "COMPLETED"}
            dataset_digest = hashlib.sha256(dataset.read_bytes()).hexdigest()
            label_digest = reference_records_sha256([case])
            approval_record = {"dataset_id": "reviewed-v1", "review_status": "APPROVED", "review_complete": True,
                               "approval_mode": "HUMAN_REVIEW_COMPLETE", "dataset_sha256": dataset_digest,
                               "reference_records_sha256": label_digest}
            approval.write_text(json.dumps(approval_record), encoding="utf-8")
            manifest = {"dataset_id": "reviewed-v1", "review_status": "APPROVED", "review_complete": True,
                        "dataset_artifact": "dataset.json", "dataset_sha256": dataset_digest,
                        "approval": {"mode": "HUMAN_REVIEW_COMPLETE", "artifact": "approval.json",
                                     "sha256": hashlib.sha256(approval.read_bytes()).hexdigest()}}
            payload = {"contract_version": "e2e-metric-contract-v2",
                       "run": {"run_id": "official-run", "mode": "official", "config": {},
                               "data_version": "reviewed-v1", "data_sha256": dataset_digest},
                       "cases": [case]}
            manifest_path = self._write_manifest(folder, manifest)
            self.assertEqual(evaluate(payload, official_manifest=manifest_path)["mode"], "official")
            self.assertTrue(evaluate(payload, official_manifest=manifest_path)["official_evaluation"])
            with self.assertRaisesRegex(ValueError, "version/ID differs"):
                evaluate({**payload, "run": {**payload["run"], "data_version": "other"}}, official_manifest=manifest_path)
            with self.assertRaisesRegex(ValueError, "hash is absent or differs"):
                evaluate({**payload, "run": {**payload["run"], "data_sha256": "0" * 64}}, official_manifest=manifest_path)
            # Changing only a status or dataset ID cannot reuse the unchanged approval artifact.
            self._write_manifest(folder, {**manifest, "review_status": "PENDING"})
            with self.assertRaisesRegex(ValueError, "blocked"):
                evaluate(payload, official_manifest=manifest_path)
            self._write_manifest(folder, manifest)
            changed = {**case, "reference_verdict": "NOT_ELIGIBLE"}
            with self.assertRaisesRegex(ValueError, "reference records differ"):
                evaluate({**payload, "cases": [changed]}, official_manifest=manifest_path)
            dataset.write_text('{"tampered":true}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "hash differs"):
                evaluate(payload, official_manifest=manifest_path)

    @staticmethod
    def _write_manifest(folder, manifest):
        path = folder / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path


if __name__ == "__main__":
    unittest.main()
