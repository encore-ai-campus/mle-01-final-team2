"""Synthetic-only regression tests for 1-6F merge and adjudication."""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("merge_review_results.py")
spec = importlib.util.spec_from_file_location("merge_review_results", MODULE_PATH)
merge = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(merge)

from tests.local_data import GOLD_REVIEW_MANIFEST, needs


@needs(GOLD_REVIEW_MANIFEST)
class MergeReviewResultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.targets, _ = merge.load_targets()
        cls.target = next(x for x in cls.targets.values() if x["review_step"] == "CONDITION")
        cls.manifest_version, cls.manifest_sha = merge.manifest_context()

    def event(self, reviewer="TEST_ONLY_A", event_id="TEST_ONLY_EVENT", action="APPROVE", verdict="", requested="", revision=1, parent=None, evidence="TEST_ONLY source quote and position"):
        t = self.target
        return {"notice_id": t["notice_id"], "target_type": t["target_type"], "target_id": t["target_id"], "review_step": t["review_step"], "action": action, "independent_expected_verdict": verdict, "reviewer_id": reviewer, "timestamp_utc": f"2026-12-09T00:00:{revision:02d}Z", "timestamp_local": f"2026-12-09T09:00:{revision:02d}+09:00", "event_id": event_id, "review_schema_version": "gold-human-review-export-v1", "manifest_version": self.manifest_version, "manifest_sha256": self.manifest_sha, "previous_status": "NOT_REVIEWED" if revision == 1 else "APPROVE", "revision_of_event_id": parent, "revision_number": revision, "evidence_and_reason": evidence, "requested_change": requested}

    def payload(self, events):
        return {"review_schema_version": "gold-human-review-export-v1", "manifest_version": self.manifest_version, "manifest_sha256": self.manifest_sha, "export_timestamp": "2026-12-09T00:01:00Z", "review_events": events}

    def validate_synthetic_payload(self, payload):
        # These tests exercise synthetic event/revision integrity. Keep packet,
        # manifest, and schema checks intact; omit only source-file hash drift
        # unrelated to the synthetic event stream. Production validation uses
        # validate_with_independent_validator and retains every integrity check.
        js = "const fs=require('node:fs');const v=require(process.argv[1]);const p=JSON.parse(fs.readFileSync(0,'utf8'));const c=v.loadContext();c.integrityErrors=c.integrityErrors.filter(e=>!e.startsWith('Fixed input SHA-256 mismatch:'));const r=v.validateExport(p,c);process.stdout.write(JSON.stringify(r));if(!r.valid)process.exit(1);"
        result = subprocess.run(["node", "-e", js, str(merge.VALIDATOR)], input=json.dumps(payload, ensure_ascii=False), text=True, encoding="utf-8", cwd=merge.ROOT, capture_output=True, check=False)
        try:
            output = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            output = {"valid": False, "errors": [result.stderr or "independent validator returned invalid output"]}
        if result.returncode and output.get("valid"):
            output["valid"] = False
        return output

    def reviewer_record(self, reviewer, event):
        return {"reviewer_id": reviewer, "events": [event], "latest_event": event}

    def test_two_reviewers_same_judgment_agree_after_quorum(self):
        reviews = [self.reviewer_record("A", self.event("A", "E-A")), self.reviewer_record("B", self.event("B", "E-B"))]
        self.assertEqual(merge.classify(reviews, 2), "AGREED")

    def test_two_reviewers_different_judgments_disagree(self):
        reviews = [self.reviewer_record("A", self.event("A", "E-A")), self.reviewer_record("B", self.event("B", "E-B", action="NEEDS_CONFIRMATION"))]
        self.assertEqual(merge.classify(reviews, 2), "DISAGREED")

    def test_same_action_but_different_correction_is_disagreement(self):
        reviews = [self.reviewer_record("A", self.event("A", "E-A", action="CORRECTION_REQUESTED", requested="사업장 기준 확인")), self.reviewer_record("B", self.event("B", "E-B", action="CORRECTION_REQUESTED", requested="대표자 기준 확인"))]
        self.assertEqual(merge.classify(reviews, 2), "DISAGREED")

    def test_single_and_unreviewed_targets_are_distinct(self):
        self.assertEqual(merge.classify([self.reviewer_record("A", self.event("A", "E-A"))], 2), "SINGLE_REVIEWED")
        self.assertEqual(merge.classify([], 2), "UNREVIEWED")

    def test_stage_default_reviewer_requirements(self):
        for step, expected in {"SOURCE": 1, "CONDITION": 1, "LOGIC": 2, "PROFILE": 2, "COMPLETENESS": 2}.items():
            self.assertEqual(merge.reviewer_requirement({"review_step": step}), (expected, f"stage_default_{step.lower()}"))

    def test_unclear_or_priority_atomic_conditions_require_two_before_review(self):
        uncertain = {"target_key": "N|CONDITION|C1", "review_step": "CONDITION", "pre_review_machine_status": "SEMANTIC_UNCERTAIN"}
        priority = {"target_key": "N|CONDITION|C2", "review_step": "CONDITION", "pre_review_focus_tags": ["fixed-priority"]}
        ordinary = {"target_key": "N|CONDITION|C3", "review_step": "CONDITION", "pre_review_machine_status": "VERIFIED_CANDIDATE", "pre_review_focus_tags": []}
        self.assertEqual(merge.reviewer_requirement(uncertain)[0], 2)
        self.assertEqual(merge.reviewer_requirement(priority)[0], 2)
        self.assertEqual(merge.reviewer_requirement(ordinary)[0], 1)

    def test_one_reviewer_never_becomes_agreement_even_when_quorum_is_one(self):
        one = [self.reviewer_record("A", self.event("A", "E-A"))]
        self.assertEqual(merge.classify(one, 1), "SINGLE_REVIEWED")
        matching = [*one, self.reviewer_record("B", self.event("B", "E-B"))]
        self.assertEqual(merge.classify(matching, 1), "AGREED")

    def test_legacy_override_is_uniform_and_scope_uses_no_review_results(self):
        self.assertEqual(merge.reviewer_requirement({"review_step": "SOURCE"}, 3), (3, "explicit_global_override"))
        targets = {"a": {"target_key": "a", "review_step": "CONDITION", "pre_review_machine_status": "SEMANTIC_UNCERTAIN", "pre_review_focus_tags": []}}
        before = merge.frozen_condition_scope(targets)
        targets["a"]["hypothetical_review_result"] = "APPROVE"
        self.assertEqual(before, merge.frozen_condition_scope(targets))

    def test_same_reviewer_revision_history_uses_latest(self):
        first = self.event("A", "E-A1")
        latest = self.event("A", "E-A2", action="NEEDS_CONFIRMATION", revision=2, parent="E-A1")
        payload = self.payload([first, latest])
        self.assertTrue(self.validate_synthetic_payload(payload)["valid"])
        merged, _, _, _, _, _ = merge.merge_input_files([], self.manifest_version, self.manifest_sha)
        self.assertEqual(merged, [])
        valid, quarantine = merge.validate_revision_streams([first, latest])
        self.assertFalse(quarantine)
        self.assertEqual(merge._latest_by_target(valid)[self.target["target_key"]]["event_id"], "E-A2")

    def test_exact_duplicate_event_across_files_is_removed_and_inputs_untouched(self):
        event = self.event("A", "E-A")
        with tempfile.TemporaryDirectory() as temp:
            paths = [Path(temp) / "review_a.json", Path(temp) / "review_a_copy.json"]
            data = json.dumps(self.payload([event]), ensure_ascii=False).encode()
            for path in paths:
                path.write_bytes(data)
            before = [merge.sha256_bytes(path.read_bytes()) for path in paths]
            with patch.object(merge, "validate_with_independent_validator", self.validate_synthetic_payload):
                events, accepted, reviewers, quarantine, duplicates, _ = merge.merge_input_files(paths, self.manifest_version, self.manifest_sha)
            after = [merge.sha256_bytes(path.read_bytes()) for path in paths]
        self.assertEqual(len(events), 1)
        self.assertEqual(len(accepted), 2)
        self.assertEqual(reviewers, ["A"])
        self.assertFalse(quarantine)
        self.assertEqual(duplicates, 1)
        self.assertEqual(before, after)

    def test_manifest_mismatch_and_malformed_json_are_quarantined(self):
        with tempfile.TemporaryDirectory() as temp:
            wrong = self.payload([self.event()])
            wrong["manifest_sha256"] = "0" * 64
            p1, p2 = Path(temp) / "wrong.json", Path(temp) / "damaged.json"
            p1.write_text(json.dumps(wrong), encoding="utf-8")
            p2.write_text("{truncated", encoding="utf-8")
            events, accepted, _, quarantine, _, _ = merge.merge_input_files([p1, p2], self.manifest_version, self.manifest_sha)
        self.assertFalse(events)
        self.assertFalse(accepted)
        self.assertEqual(len(quarantine), 2)

    def test_invalid_target_id_is_rejected_by_existing_validator(self):
        event = self.event()
        event["target_id"] = "TEST_ONLY_NONEXISTENT"
        result = merge.validate_with_independent_validator(self.payload([event]))
        self.assertFalse(result["valid"])
        self.assertTrue(any("target_id does not exist" in error for error in result["errors"]))

    def test_insufficient_evidence_overrides_matching_votes(self):
        reviews = [self.reviewer_record("A", self.event("A", "E-A", evidence="SOURCE_INSUFFICIENT: TEST_ONLY")), self.reviewer_record("B", self.event("B", "E-B", evidence="SOURCE_INSUFFICIENT: TEST_ONLY"))]
        self.assertEqual(merge.classify(reviews, 2), "INSUFFICIENT_EVIDENCE")

    def test_adjudication_requires_third_party_and_preserves_separate_history(self):
        a, b = self.event("A", "E-A"), self.event("B", "E-B", action="NEEDS_CONFIRMATION")
        review_map = {self.target["target_key"]: [self.reviewer_record("A", a), self.reviewer_record("B", b)]}
        adjudication = {"adjudication_id": "ADJ-1", "target_key": self.target["target_key"], "notice_id": self.target["notice_id"], "review_step": "CONDITION", "target_type": "CONDITION", "target_id": self.target["target_id"], "adjudicator_id": "C", "resolution": "ADOPT_EXISTING", "adopted_reviewer_id": "A", "action": a["action"], "independent_expected_verdict": "", "requested_change": "", "evidence_and_reason": "TEST_ONLY adjudication reason", "timestamp_utc": "2026-12-09T01:00:00Z", "supersedes_adjudication_id": None, "manifest_version": self.manifest_version, "manifest_sha256": self.manifest_sha, "gold_status_changed": False}
        payload = {"review_adjudication_schema_version": merge.ADJ_SCHEMA, "manifest_version": self.manifest_version, "manifest_sha256": self.manifest_sha, "review_adjudications": [adjudication]}
        accepted, rejected = merge.validate_adjudications(payload, {self.target["target_key"]: self.target}, review_map, self.manifest_version, self.manifest_sha)
        self.assertFalse(rejected)
        self.assertEqual(accepted[self.target["target_key"]][0]["adjudication_id"], "ADJ-1")
        invalid = {**payload, "review_adjudications": [{**adjudication, "adjudicator_id": "A"}]}
        accepted, rejected = merge.validate_adjudications(invalid, {self.target["target_key"]: self.target}, review_map, self.manifest_version, self.manifest_sha)
        self.assertFalse(accepted)
        self.assertIn("adjudicator must be identified", rejected[0]["errors"][0])

    def test_policy_pending_is_not_promoted_to_agreement(self):
        reviews = [self.reviewer_record("A", self.event("A", "E-A", evidence="팀 정책 합의 필요: TEST_ONLY")), self.reviewer_record("B", self.event("B", "E-B", evidence="팀 정책 합의 필요: TEST_ONLY"))]
        self.assertEqual(merge.classify(reviews, 2), "PENDING_POLICY")

    def test_kappa_reports_valid_pair_sample_size_and_empty_result(self):
        self.assertEqual(merge._kappa([], []), (None, None, None))
        observed, expected, kappa = merge._kappa(["A", "B", "A"], ["A", "A", "A"])
        self.assertEqual(observed, 2 / 3)
        self.assertIsNotNone(expected)
        self.assertIsNotNone(kappa)

    def test_conflict_interface_script_compiles_and_does_not_expose_old_verdicts(self):
        record = {**self.target, "status": "DISAGREED", "reviewer_count": 2, "required_reviewers": 2, "reviewer_ids": ["A", "B"], "reviewers": [], "adjudications": [], "adjudicated": False, "adjudicator_id": "", "resolution_reason": "", "latest_verdicts": []}
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "review_conflicts.html"
            merge.render_conflicts_html([record], self.manifest_version, self.manifest_sha, out)
            text = out.read_text(encoding="utf-8")
            script = text.split("<script>", 1)[1].split("</script>", 1)[0]
            compiled = subprocess.run(["node", "-e", "new Function(process.argv[1])", script], capture_output=True, text=True, check=False)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        self.assertIn("ADOPT_EXISTING", text)
        self.assertIn("review_adjudications", text)
        self.assertNotIn("v2_verdict_candidate", text)
        self.assertNotIn("expected_verdict_candidate", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
