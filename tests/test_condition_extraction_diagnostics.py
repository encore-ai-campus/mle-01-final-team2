import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.condition_extraction_diagnostics import diagnose_rows, write_diagnostics
from tools import extract_condition_candidates as extractor
from tools.extract_condition_candidates import extract_one


ROOT = Path(__file__).resolve().parents[1]


def source(text, *, complete="COMPLETE", nid="TEST:1"):
    return {"notice_id": nid, "source_system": "BIZINFO", "raw_text": text,
            "completeness_status": complete, "evidence": [{"source_kind": "NOTICE_FIELD",
            "path": "condition_texts.eligibility.text", "chunk_ids": []}]}


class ConditionExtractionDiagnosticsTests(unittest.TestCase):
    def test_optional_extract_one_diagnostics_do_not_change_predictions(self):
        row = source("以묒냼湲곗뾽, 李쎌뾽 ??3???대궡")
        normal = extract_one(row)
        stages = {}
        observed = extract_one(row, diagnostics=stages)
        self.assertEqual(normal, observed)
        self.assertEqual(stages["final_candidate_count"], len(normal))
        self.assertEqual(stages["filtering_dropped_count"], 0)

    def test_empty_incomplete_and_no_rule_match_causes_are_observed(self):
        rows = [source("", complete="PARTIAL", nid="TEST:EMPTY"),
                source("지원 대상 상세 내용", complete="PARTIAL", nid="TEST:NOMATCH")]
        diag, preds = diagnose_rows(rows, [], root=ROOT)
        self.assertEqual(preds, [])
        self.assertIn("INPUT_EMPTY", diag[0]["diagnostic_cause_codes"])
        self.assertIn("INPUT_INCOMPLETE", diag[0]["diagnostic_cause_codes"])
        self.assertIn("NO_RULE_MATCH", diag[1]["diagnostic_cause_codes"])

    def test_unclassified_marker_and_duplicate_count_are_observed(self):
        rows = [source(extractor.PATTERNS[0][2].pattern.split("|")[0], nid="TEST:UNCLASSIFIED"),
                source(extractor.PATTERNS[6][2].pattern.split("|")[0], nid="TEST:DUP")]
        with patch.object(extractor, "PATTERNS", extractor.PATTERNS + [extractor.PATTERNS[6]]):
            diag, _ = diagnose_rows(rows, [], root=ROOT)
        self.assertIn("ATTRIBUTE_UNRESOLVED", diag[0]["diagnostic_cause_codes"])
        self.assertGreaterEqual(diag[1]["duplicate_removed_count"], 1)
        self.assertIn("DUPLICATE_REMOVED", diag[1]["diagnostic_cause_codes"])

    def test_diagnostic_artifacts_are_sidecars_with_aggregates(self):
        diag, _ = diagnose_rows([source("지원 대상 상세 내용", nid="TEST:NOMATCH")], [], root=ROOT)
        with tempfile.TemporaryDirectory() as d:
            jp, cp = write_diagnostics(diag, d)
            self.assertEqual(len(jp.read_text(encoding="utf-8").splitlines()), 1)
            with cp.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertTrue(any(r["stage_or_cause"] == "NO_RULE_MATCH" and int(r["count"]) == 1 for r in rows))

    def test_schema_evidence_and_normalization_failures_are_reported(self):
        text = extractor.PATTERNS[6][2].pattern.split("|")[0]
        row = source(text, nid="TEST:INVALID")

        def malformed(item, diagnostics=None):
            candidates = extract_one(item, diagnostics=diagnostics)
            if candidates:
                candidates[0]["schema_version"] = "invalid-version"
                candidates[0]["source"]["location"]["start_char"] = len(text) + 1
            diagnostics["normalization_failed_count"] = diagnostics["attribute_classification_success_count"]
            diagnostics["normalization_success_count"] = 0
            return candidates

        diag, _ = diagnose_rows([row], [], root=ROOT, extractor=malformed)
        codes = diag[0]["diagnostic_cause_codes"]
        self.assertIn("SCHEMA_VALIDATION_FAILED", codes)
        self.assertIn("EVIDENCE_INVALID", codes)
        self.assertIn("NORMALIZATION_FAILED", codes)


if __name__ == "__main__":
    unittest.main()
