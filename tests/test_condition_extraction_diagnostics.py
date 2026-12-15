"""Synthetic-only diagnostics for saved condition extraction artifacts."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import extract_condition_candidates as extractor
from tools.condition_extraction_diagnostics import (
    diagnose_rows,
    evaluate_condition_extraction,
    write_diagnostics,
)
from tools.extract_condition_candidates import extract_one

ROOT = Path(__file__).resolve().parents[1]


def _gold(cid: str, field: str, value: str, quote: str, start: int, operator: str = "EQ") -> dict:
    return {
        "gold_condition_id": cid, "condition_type": "ELIGIBILITY", "category": field,
        "field": field, "operator": operator, "value": value, "value_type": "STRING",
        "unit": None, "raw_text": quote, "source_field": "eligibility",
        "evidence_reference": {"start_char": start, "end_char": start + len(quote)},
        "reference_date_type": "UNKNOWN", "reference_date": None,
        "applicability_scope": "applicant", "evaluation_phase": "APPLICATION",
        "fulfillment_phase": "APPLICATION", "requirement_kind": "CURRENT_STATE",
        "temporal_constraint": None, "evidence_references": [], "external_reference": None,
        "decision_possible": False,
    }


def _pred(nid: str, cid: str, field: str, value: str, quote: str, start: int,
          operator: str = "EQ") -> dict:
    return {
        "notice_id": nid, "condition_id": cid, "condition_type": "ELIGIBILITY",
        "category_id": field, "field": field, "operator": operator, "value": value,
        "value_type": "STRING", "unit": None, "reference_date": None,
        "applicability_scope": "applicant", "decision_eligible": False,
        "source": {"source_field": "eligibility",
                   "location": {"start_char": start, "end_char": start + len(quote)},
                   "evidence_text": quote},
    }


def _ref(cid: str) -> dict:
    return {"node_type": "CONDITION_REF", "condition_id": cid}


def _group(operator: str, *children: dict) -> dict:
    return {"node_type": "LOGICAL_GROUP", "group_id": f"G-{operator}",
            "operator": operator, "children": list(children)}


class ConditionExtractionDiagnosticTests(unittest.TestCase):
    def test_technical_failures_stay_in_overall_f1_and_valid_f1_is_secondary(self):
        gold = [
            {"notice_id": "N1", "source_system": "BIZINFO",
             "gold_conditions": [_gold("G11", "BUSINESS_TYPE", "SME", "a", 0),
                                 _gold("G12", "REVENUE", "10", "b", 2)],
             "missed_condition_candidates": []},
            {"notice_id": "N2", "source_system": "BIZINFO",
             "gold_conditions": [_gold("G21", "BUSINESS_TYPE", "SME", "c", 0),
                                 _gold("G22", "REGION", "Seoul", "d", 2)],
             "missed_condition_candidates": []},
            {"notice_id": "N3", "source_system": "BIZINFO",
             "gold_conditions": [], "missed_condition_candidates": []},
            {"notice_id": "N4", "source_system": "BIZINFO",
             "gold_conditions": [_gold("G41", "LICENSE_STATUS", "ACTIVE", "e", 0)],
             "missed_condition_candidates": []},
            {"notice_id": "N5", "source_system": "BIZINFO",
             "gold_conditions": [_gold("G51", "BUSINESS_AGE", "2", "f", 0)],
             "missed_condition_candidates": []},
        ]
        predictions = [
            _pred("N1", "P11", "BUSINESS_TYPE", "SME", "a", 0),
            _pred("N1", "P12", "REVENUE", "10", "b", 2),
            _pred("N2", "P21", "BUSINESS_TYPE", "SME", "c", 0),
            _pred("N2", "P22", "REGION", "Seoul", "d", 2, operator="NEQ"),
        ]
        executions = [
            {"notice_id": "N1", "failure_type": "NONE", "outcome_type": "CONDITIONS_RETURNED",
             "json_parse_status": "PASS", "schema_validation_status": "PASS",
             "output_truncated": False, "proposed_condition_count": 2,
             "evidence_not_in_source_count": 0, "attempts": 1, "attempt_failure_types": []},
            {"notice_id": "N2", "failure_type": "NONE", "outcome_type": "CONDITIONS_RETURNED",
             "json_parse_status": "PASS", "schema_validation_status": "PASS",
             "output_truncated": False, "proposed_condition_count": 3,
             "evidence_not_in_source_count": 1, "attempts": 2,
             "attempt_failure_types": ["SCHEMA_VALIDATION_ERROR"]},
            {"notice_id": "N3", "failure_type": "NONE", "outcome_type": "EMPTY_CONDITIONS",
             "json_parse_status": "PASS", "schema_validation_status": "PASS",
             "output_truncated": False, "proposed_condition_count": 0,
             "evidence_not_in_source_count": 0, "attempts": 1, "attempt_failure_types": []},
            {"notice_id": "N4", "failure_type": "JSON_PARSE_ERROR", "outcome_type": "FAILED",
             "json_parse_status": "FAIL", "schema_validation_status": "NOT_EVALUATED",
             "output_truncated": False, "proposed_condition_count": 0,
             "evidence_not_in_source_count": 0, "attempts": 2,
             "attempt_failure_types": ["JSON_PARSE_ERROR", "JSON_PARSE_ERROR"]},
            {"notice_id": "N5", "failure_type": "OUTPUT_TRUNCATED", "outcome_type": "FAILED",
             "json_parse_status": "NOT_EVALUATED", "schema_validation_status": "NOT_EVALUATED",
             "output_truncated": True, "proposed_condition_count": 0,
             "evidence_not_in_source_count": 0, "attempts": 1,
             "attempt_failure_types": ["OUTPUT_TRUNCATED"]},
        ]
        logic_gold = [
            {"notice_id": "N1", "gold_logic_roots": [_group("AND", _ref("G11"), _ref("G12"))],
             "gold_exceptions": [], "gold_benefits": [], "unresolved_relations": []},
            {"notice_id": "N2", "gold_logic_roots": [_group("OR", _ref("G21"), _ref("G22"))],
             "gold_exceptions": [], "gold_benefits": [], "unresolved_relations": []},
            *[{"notice_id": nid, "gold_logic_roots": [], "gold_exceptions": [],
               "gold_benefits": [], "unresolved_relations": []} for nid in ("N3", "N4", "N5")],
        ]
        logic_predictions = [
            {"notice_id": "N1", "logical_roots": [_group("AND", _ref("P11"), _ref("P12"))]},
            {"notice_id": "N2", "logical_roots": [_group("OR", _ref("P21"), _ref("P22"))]},
            {"notice_id": "N3", "logical_roots": []},
        ]

        result = evaluate_condition_extraction(
            gold, predictions, executions,
            logic_gold_rows=logic_gold, logic_prediction_rows=logic_predictions)

        overall = result["condition_extraction"]["overall_v1_1_strict_micro"]
        valid = result["condition_extraction"]["valid_response_v1_1_strict_micro"]
        self.assertEqual((overall["tp"], overall["fp"], overall["fn"]), (3, 1, 3))
        self.assertAlmostEqual(overall["f1"], 0.6)
        self.assertEqual((valid["tp"], valid["fp"], valid["fn"]), (3, 1, 1))
        self.assertAlmostEqual(valid["f1"], 0.75)

        tech = result["technical"]
        self.assertEqual(tech["json_parse_success_rate"]["denominator"], 4)
        self.assertAlmostEqual(tech["json_parse_success_rate"]["value"], 0.75)
        self.assertAlmostEqual(tech["schema_validation_success_rate"]["value"], 1.0)
        self.assertAlmostEqual(tech["output_truncation_rate"]["value"], 0.2)
        self.assertEqual(tech["failure_type_cases"], {"JSON_PARSE_ERROR": 1, "OUTPUT_TRUNCATED": 1})
        self.assertEqual(tech["attempt_failure_counts"]["SCHEMA_VALIDATION_ERROR"], 1)

        quality = result["condition_extraction"]
        self.assertAlmostEqual(quality["ungrounded_condition_rate"]["value"], 0.2)
        self.assertAlmostEqual(quality["empty_condition_accuracy"]["value"], 1.0)
        fields = quality["field_accuracy_on_aligned_pairs"]
        self.assertAlmostEqual(fields["attribute"]["accuracy"], 1.0)
        self.assertAlmostEqual(fields["operator"]["accuracy"], 0.75)
        self.assertAlmostEqual(fields["value"]["accuracy"], 1.0)
        self.assertAlmostEqual(result["logic"]["and_or_group_accuracy"]["accuracy"], 1.0)

    def test_legacy_unavailable_metrics_are_null_not_zero(self):
        result = evaluate_condition_extraction(
            [{"notice_id": "N1", "source_system": "BIZINFO", "gold_conditions": [],
              "missed_condition_candidates": []}],
            [],
            [{"notice_id": "N1", "status": "COMPLETED"}],
        )
        self.assertIsNone(result["technical"]["output_truncation_rate"]["value"])
        self.assertEqual(result["technical"]["output_truncation_rate"]["status"],
                         "NOT_MEASURED_LEGACY_TELEMETRY")
        self.assertIsNone(result["condition_extraction"]["ungrounded_condition_rate"]["value"])
        self.assertIsNone(result["condition_extraction"]["empty_condition_accuracy"]["value"])
        self.assertEqual(result["logic"]["and_or_group_accuracy"]["status"], "NOT_MEASURED_INPUTS_MISSING")

    def test_failed_case_cannot_be_dropped_from_gold_coverage(self):
        with self.assertRaisesRegex(ValueError, "exactly cover"):
            evaluate_condition_extraction(
                [{"notice_id": "N1", "source_system": "BIZINFO", "gold_conditions": [],
                  "missed_condition_candidates": []}],
                [],
                [],
            )


def _legacy_source(text, *, complete="COMPLETE", nid="TEST:1"):
    return {"notice_id": nid, "source_system": "BIZINFO", "raw_text": text,
            "completeness_status": complete, "evidence": [{"source_kind": "NOTICE_FIELD",
            "path": "condition_texts.eligibility.text", "chunk_ids": []}]}


class LegacyExtractorDiagnosticsTests(unittest.TestCase):
    def test_optional_extract_one_diagnostics_do_not_change_predictions(self):
        row = _legacy_source("以묒냼湲곗뾽, 李쎌뾽 ??3???대궡")
        normal = extract_one(row)
        stages = {}
        observed = extract_one(row, diagnostics=stages)
        self.assertEqual(normal, observed)
        self.assertEqual(stages["final_candidate_count"], len(normal))
        self.assertEqual(stages["filtering_dropped_count"], 0)

    def test_empty_incomplete_and_no_rule_match_causes_are_observed(self):
        rows = [_legacy_source("", complete="PARTIAL", nid="TEST:EMPTY"),
                _legacy_source("지원 대상 상세 내용", complete="PARTIAL", nid="TEST:NOMATCH")]
        diag, preds = diagnose_rows(rows, [], root=ROOT)
        self.assertEqual(preds, [])
        self.assertIn("INPUT_EMPTY", diag[0]["diagnostic_cause_codes"])
        self.assertIn("INPUT_INCOMPLETE", diag[0]["diagnostic_cause_codes"])
        self.assertIn("NO_RULE_MATCH", diag[1]["diagnostic_cause_codes"])

    def test_unclassified_marker_and_duplicate_count_are_observed(self):
        rows = [_legacy_source(extractor.PATTERNS[0][2].pattern.split("|")[0], nid="TEST:UNCLASSIFIED"),
                _legacy_source(extractor.PATTERNS[6][2].pattern.split("|")[0], nid="TEST:DUP")]
        with patch.object(extractor, "PATTERNS", extractor.PATTERNS + [extractor.PATTERNS[6]]):
            diag, _ = diagnose_rows(rows, [], root=ROOT)
        self.assertIn("ATTRIBUTE_UNRESOLVED", diag[0]["diagnostic_cause_codes"])
        self.assertGreaterEqual(diag[1]["duplicate_removed_count"], 1)
        self.assertIn("DUPLICATE_REMOVED", diag[1]["diagnostic_cause_codes"])

    def test_diagnostic_artifacts_are_sidecars_with_aggregates(self):
        diag, _ = diagnose_rows([_legacy_source("지원 대상 상세 내용", nid="TEST:NOMATCH")], [], root=ROOT)
        with tempfile.TemporaryDirectory() as directory:
            jsonl_path, csv_path = write_diagnostics(diag, directory)
            self.assertEqual(len(jsonl_path.read_text(encoding="utf-8").splitlines()), 1)
            with csv_path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertTrue(any(row["stage_or_cause"] == "NO_RULE_MATCH" and int(row["count"]) == 1
                                for row in rows))

    def test_schema_evidence_and_normalization_failures_are_reported(self):
        text = extractor.PATTERNS[6][2].pattern.split("|")[0]
        row = _legacy_source(text, nid="TEST:INVALID")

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
