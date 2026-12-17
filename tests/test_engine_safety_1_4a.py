"""Regression fixtures for the 1-4A three-valued evaluator safety changes."""
from __future__ import annotations

import json
import csv
import tempfile
import unittest
from pathlib import Path

from tools.graphrag import gold_bridge
from tools.graphrag.evaluator import (NEEDS_CHECK, NOT_ELIGIBLE, SAT, UNK, UNSAT, Profile,
                                      apply_condition_options, evaluate_gold_condition,
                                      evaluate_notice)
from tools.graphrag.regions import RegionGraph


def ref(cid: str) -> dict:
    return {"node_type": "CONDITION_REF", "condition_id": cid}


def group(op: str, *children: dict) -> dict:
    return {"node_type": "LOGICAL_GROUP", "group_id": f"SYN:{op}", "operator": op,
            "review_status": "VERIFIED", "children": list(children)}


def condition(cid: str = "c", **updates) -> dict:
    return {"cond_id": cid, "notice_id": "N-SYN", "attribute": "business_age", "strength": "hard", "gold": True,
            "negate": False, "condition_type": "ELIGIBILITY", "condition_role": "REQUIRED", "review_status": "VERIFIED",
            "independently_required": False, "value": {"op": "LT", "value": 3, "unit": "YEAR"}, "operator": "LT", "unit": "YEAR",
            "raw_value": 3, "source_field": "body", "evidence": "업력 3년 미만", **updates}


def notice(requirements: list[dict], **updates) -> dict:
    return {"notice_id": "N-SYN", "conditions": [], "text_requirements": "reviewed",
            "gold_review": {"eligibility_gate": True, "unconverted_condition_ids": []},
            "gold_requirements": requirements, **updates}


def req(cid: str, conds: list[dict] | None = None, tree: dict | None = None, basis: str = "explicit") -> dict:
    conds = conds or [condition(cid)]
    return {"req_id": f"R:{cid}", "logic_tree": tree or ref(cid), "logic_basis": basis, "conditions": conds}


def gold_source(cid: str, ctype: str = "ELIGIBILITY") -> dict:
    return {"gold_condition_id": cid, "review_status": "VERIFIED", "condition_type": ctype, "condition_role": "REQUIRED",
            "field": "BUSINESS_AGE", "category": "BUSINESS_AGE", "operator": "LT", "value": 3,
            "unit": "YEAR", "raw_text": "업력 3년 미만", "source_field": "body"}


def write_gold(root: Path, conds: list[dict], tree: dict | None, *, include_logic: bool = True,
               missed: list[dict] | None = None, complete: bool = True) -> None:
    d = root / "development"
    d.mkdir(parents=True)
    row = {"notice_id": "N-SYN", "gold_conditions": conds, "missed_condition_candidates": missed or [], "reviewer": "test",
           "reviewed_at": "2026-12-08", "adjudication_status": "REVIEWED_COMPLETE", "source_field": "body",
           "whole_notice_conditions_complete": complete, "source_text": "공고 원문"}
    (d / "reviewed_condition_gold.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    if include_logic:
        logic = {"notice_id": "N-SYN", "gold_logic_roots": [tree] if tree is not None else []}
        (d / "reviewed_logic_gold.jsonl").write_text(json.dumps(logic, ensure_ascii=False) + "\n", encoding="utf-8")


class EngineSafety14ATest(unittest.TestCase):
    def setUp(self):
        self.rg = RegionGraph()

    def test_r1_dangling_required_ref_is_preserved_and_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_gold(Path(tmp), [gold_source("a")], group("AND", ref("a"), ref("missing")))
            loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
        req0 = loaded["requirements"][0]
        self.assertEqual(req0["logic_tree"]["children"][1], ref("missing"))
        self.assertIn("missing", loaded["review"]["unconverted_condition_ids"])
        self.assertFalse(loaded["review"]["eligibility_gate"])
        result = evaluate_notice(notice([req0], gold_review=loaded["review"]), Profile(business_age_years=1), self.rg)
        self.assertEqual(result["requirements"][0]["status"], UNK)
        self.assertNotEqual(result["verdict"], "ELIGIBLE")

    def test_unreferenced_unconverted_required_condition_is_separate_unknown_requirement(self):
        unconverted = {**gold_source("b"), "review_status": "UNREVIEWED"}
        with tempfile.TemporaryDirectory() as tmp:
            write_gold(Path(tmp), [gold_source("a")], ref("a"), missed=[unconverted])
            loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
        self.assertIn("b", loaded["review"]["unconverted_condition_ids"])
        unknown_req = next(x for x in loaded["requirements"] if x["req_id"].endswith(":b"))
        self.assertEqual(unknown_req["logic_basis"], "unresolved")
        result = evaluate_notice(notice(loaded["requirements"], gold_review=loaded["review"]), Profile(business_age_years=1), self.rg)
        self.assertEqual(result["requirements"][-1]["status"], UNK)
        self.assertEqual(result["verdict"], NEEDS_CHECK)

    def test_all_conversion_failure_empty_gold_and_missing_logic_fail_closed(self):
        failed = {**gold_source("only"), "review_status": "UNREVIEWED"}
        for tree, include_logic in ((ref("only"), True), (None, False), (None, True)):
            with tempfile.TemporaryDirectory() as tmp:
                write_gold(Path(tmp), [failed], tree, include_logic=include_logic)
                loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
            self.assertFalse(loaded["review"]["eligibility_gate"])
            result = evaluate_notice(notice(loaded["requirements"], gold_review=loaded["review"]), Profile(business_age_years=1), self.rg)
            self.assertNotEqual(result["verdict"], "ELIGIBLE")
        empty = evaluate_notice(notice([], gold_review={"eligibility_gate": False, "whole_notice_complete": True,
                                                        "logic_reviewed": True, "unconverted_condition_ids": []}),
                                Profile(business_age_years=1), self.rg)
        self.assertNotEqual(empty["verdict"], "ELIGIBLE")
        self.assertIn("GOLD_REQUIREMENTS_EMPTY", empty["reasons"])

    def test_invalid_logic_does_not_drop_branches_or_produce_eligible(self):
        malformed = group("NOT", ref("a"), ref("b"))
        with tempfile.TemporaryDirectory() as tmp:
            write_gold(Path(tmp), [gold_source("a"), gold_source("b")], malformed)
            loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
        self.assertFalse(loaded["review"]["eligibility_gate"])
        self.assertEqual(len(loaded["requirements"][0]["logic_tree"]["children"]), 2)
        result = evaluate_notice(notice(loaded["requirements"], gold_review=loaded["review"]), Profile(business_age_years=1), self.rg)
        self.assertEqual(result["requirements"][0]["status"], UNK)
        self.assertNotEqual(result["verdict"], "ELIGIBLE")

    def test_empty_not_and_invalid_child_counts_fail_closed_without_evaluation_error(self):
        for malformed in (group("NOT"), group("NOT", ref("a"), ref("b")), group("AND", ref("a"))):
            result = evaluate_notice(notice([req("a", [condition("a")], malformed)]),
                                    Profile(business_age_years=1), self.rg)
            self.assertEqual(result["requirements"][0]["status"], UNK)
            self.assertTrue(result["requirements"][0]["invalid_logic"])
            self.assertEqual(result["verdict"], NEEDS_CHECK)

    def test_r2_assumed_relations_do_not_create_hard_failure_without_independent_provenance(self):
        a, b = condition("a"), condition("b", attribute="employee_count", value={"op": "GTE", "value": 2, "unit": "PERSON"})
        assumed = req("a", [a, b], group("AND", ref("a"), ref("b")), basis="assumed")
        for profile in (Profile(business_age_years=4, employees=3), Profile(business_age_years=4),
                        Profile(business_age_years=1, employees=3)):
            result = evaluate_notice(notice([assumed]), profile, self.rg)
            self.assertEqual(result["requirements"][0]["status"], UNK)
            self.assertEqual(result["verdict"], NEEDS_CHECK)

    def test_r2_explicit_and_or_and_independently_reviewed_hard_policy(self):
        a = condition("a")
        b = condition("b", attribute="employee_count", value={"op": "GTE", "value": 2, "unit": "PERSON"})
        profile = Profile(business_age_years=4, employees=3)
        explicit_and = req("a", [a, b], group("AND", ref("a"), ref("b")))
        explicit_or = req("a", [a, b], group("OR", ref("a"), ref("b")))
        self.assertEqual(evaluate_notice(notice([explicit_and]), profile, self.rg)["verdict"], NOT_ELIGIBLE)
        self.assertEqual(evaluate_notice(notice([explicit_or]), profile, self.rg)["verdict"], "ELIGIBLE")
        independent = condition("a", independently_required=True)
        assumed = req("a", [independent, b], group("AND", ref("a"), ref("b")), basis="assumed")
        self.assertEqual(evaluate_notice(notice([assumed]), profile, self.rg)["verdict"], NOT_ELIGIBLE)
        unresolved = req("a", [independent, b], group("UNRESOLVED", ref("a"), ref("b")), basis="unresolved")
        self.assertEqual(evaluate_notice(notice([unresolved]), profile, self.rg)["verdict"], NOT_ELIGIBLE)

    def test_r3_gold_exclusion_is_inverted_once_and_ast_conflict_fails_closed(self):
        exclusion = gold_source("x", "EXCLUSION")
        converted = gold_bridge.to_condition(exclusion, "N-SYN", lambda _: (None, True))
        result = evaluate_gold_condition(converted, Profile(business_age_years=1), self.rg)
        self.assertEqual(result.status, UNSAT)
        with tempfile.TemporaryDirectory() as tmp:
            write_gold(Path(tmp), [exclusion], group("NOT", ref("x")))
            loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
        c = loaded["requirements"][0]["conditions"][0]
        self.assertEqual(c["polarity_contract"], "POLARITY_CONFLICT_UNKNOWN")
        self.assertTrue(c["value"]["unsupported"])
        self.assertFalse(loaded["review"]["eligibility_gate"])

    def test_r4_track_mismatch_and_unselected_track_are_not_evaluated_as_false(self):
        c = condition(track_id="track-a")
        source = {**gold_source("track-source"), "track": "track-a"}
        self.assertEqual(gold_bridge.to_condition(source, "N-SYN", lambda _: (None, True))["track_id"], "track-a")
        for profile in (Profile(selected_track=None), Profile(selected_track="track-b")):
            self.assertEqual(evaluate_gold_condition(c, profile, self.rg).status, UNK)

    def test_r5_completeness_gate_blocks_eligible_even_when_all_atoms_satisfy(self):
        r = evaluate_notice(notice([req("c")], gold_review={"eligibility_gate": False, "unconverted_condition_ids": []}),
                            Profile(business_age_years=1), self.rg)
        self.assertEqual(r["verdict"], NEEDS_CHECK)
        self.assertIn("GOLD_COMPLETENESS_UNCONFIRMED", r["reasons"])

    def test_r5b_single_condition_needs_no_logic_review(self):
        # 검수 화면은 자격 조건이 1개면 AND/OR를 저장하지 않는다(logic_roots가 빈 목록).
        # 공고 전체 확인까지 했으면 논리가 없어도 충족이 나와야 한다.
        for include_logic in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                write_gold(Path(tmp), [gold_source("only")], None, include_logic=include_logic)
                loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
            self.assertEqual([r["logic_basis"] for r in loaded["requirements"]], ["single_condition"])
            self.assertTrue(loaded["review"]["logic_reviewed"])
            self.assertTrue(loaded["review"]["eligibility_gate"])
            ok = evaluate_notice(notice(loaded["requirements"], gold_review=loaded["review"]), Profile(business_age_years=1), self.rg)
            self.assertEqual(ok["verdict"], "ELIGIBLE")
            no = evaluate_notice(notice(loaded["requirements"], gold_review=loaded["review"]), Profile(business_age_years=5), self.rg)
            self.assertNotEqual(no["verdict"], "ELIGIBLE")

    def test_r5c_single_condition_still_needs_whole_notice_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_gold(Path(tmp), [gold_source("only")], None, include_logic=False, complete=False)
            loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
        self.assertFalse(loaded["review"]["eligibility_gate"])

    def test_r5d_two_conditions_without_logic_stay_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_gold(Path(tmp), [gold_source("a"), gold_source("b")], None, include_logic=False)
            loaded = gold_bridge.load(Path(tmp), resolve_region=lambda _: (None, True))["N-SYN"]
        self.assertFalse(loaded["review"]["logic_reviewed"])
        self.assertFalse(loaded["review"]["eligibility_gate"])

    def test_r6_post_selection_is_guidance_and_future_feasibility_is_unknown(self):
        post = condition("post", evaluation_phase="POST_SELECTION", fulfillment_phase="POST_SELECTION",
                         requirement_kind="FULFILLMENT_OBLIGATION")
        r = evaluate_notice(notice([req("post", [post])]), Profile(business_age_years=1), self.rg)
        self.assertEqual(r["verdict"], "ELIGIBLE")
        self.assertEqual(r["n_conditions"], 0)
        self.assertEqual(r["post_selection_guidance"][0]["condition_id"], "post")
        future = evaluate_gold_condition(condition(requirement_kind="FUTURE_FEASIBILITY"), Profile(business_age_years=1), self.rg)
        self.assertEqual(future.status, UNK)

    def test_mixed_application_and_post_selection_tree_is_unknown_not_hard_fail(self):
        application = condition("application", evaluation_phase="APPLICATION")
        post = condition("post", attribute="employee_count", value={"op": "GTE", "value": 5, "unit": "PERSON"},
                         evaluation_phase="POST_SELECTION", fulfillment_phase="POST_SELECTION",
                         requirement_kind="FULFILLMENT_OBLIGATION")
        mixed = req("application", [application, post], group("AND", ref("application"), ref("post")))
        result = evaluate_notice(notice([mixed]), Profile(business_age_years=4, employees=1), self.rg)
        self.assertEqual(result["requirements"][0]["status"], UNK)
        self.assertEqual(result["verdict"], NEEDS_CHECK)
        self.assertEqual(result["post_selection_guidance"][0]["condition_id"], "post")

    def test_r7_body_priority_requires_same_full_scope(self):
        structural = {"cond_id": "api-region", "attribute": "region", "strength": "soft", "value": {"concept_id": "REGION:X"},
                      "object_scope": "factory", "track_id": "manufacturing", "evaluation_phase": "APPLICATION",
                      "applicability_scope": {"site": "factory"}, "condition_type": "ELIGIBILITY", "condition_role": "REQUIRED",
                      "source_field": "api", "evidence": "API 근거"}
        body = condition("body-region", attribute="region", value={"concept_ids": ["REGION:Y"], "labels": ["Y"], "unresolved": []},
                         object_scope="headquarters", track_id="general", evaluation_phase="APPLICATION",
                         applicability_scope={"site": "headquarters"})
        n = notice([req("body-region", [body])], conditions=[structural])
        self.assertEqual([x["cond_id"] for x in apply_condition_options(n, __import__("tools.graphrag.evaluator", fromlist=["DEFAULT_OPTIONS"]).DEFAULT_OPTIONS)], ["api-region"])
        same_scope_api = {**structural, "cond_id": "same-scope-region", "object_scope": "headquarters",
                          "track_id": "general", "applicability_scope": {"site": "headquarters"},
                          "condition_type": "ELIGIBILITY", "condition_role": "REQUIRED"}
        same_scope = notice([req("body-region", [body])], conditions=[same_scope_api])
        self.assertEqual(apply_condition_options(same_scope, __import__("tools.graphrag.evaluator", fromlist=["DEFAULT_OPTIONS"]).DEFAULT_OPTIONS), [])
        for candidate, basis, tree in (
            ({**body, "review_status": "UNREVIEWED"}, "explicit", ref("body-region")),
            ({**body, "evidence": ""}, "explicit", ref("body-region")),
            ({**body, "condition_role": None}, "explicit", ref("body-region")),
            (body, "assumed", ref("body-region")),
            (body, "explicit", group("OR", ref("body-region"), ref("other"))),
        ):
            req_row = {"req_id": "R:body", "logic_tree": tree, "logic_basis": basis, "conditions": [candidate]}
            unsafe_body = notice([req_row], conditions=[same_scope_api])
            self.assertEqual([x["cond_id"] for x in apply_condition_options(
                unsafe_body, __import__("tools.graphrag.evaluator", fromlist=["DEFAULT_OPTIONS"]).DEFAULT_OPTIONS)], ["same-scope-region"])
        body_unscoped = condition("body-age")
        structure_unscoped = {"cond_id": "api-age", "attribute": "business_age", "strength": "hard", "value": {"max_years": 3}}
        unscoped = notice([req("body-age", [body_unscoped])], conditions=[structure_unscoped])
        self.assertEqual([x["cond_id"] for x in apply_condition_options(unscoped, __import__("tools.graphrag.evaluator", fromlist=["DEFAULT_OPTIONS"]).DEFAULT_OPTIONS)], ["api-age"])

    def test_r8_repeated_exact_condition_reuses_result_and_preserves_occurrences(self):
        c = condition("same")
        n = notice([req("same", [c]), {"req_id": "R:again", "logic_tree": ref("same"), "logic_basis": "explicit", "conditions": [c]}])
        result = evaluate_notice(n, Profile(business_age_years=1), self.rg)
        self.assertEqual(result["n_conditions"], 1)
        self.assertEqual(result["condition_occurrences"]["same"], ["R:same", "R:again"])

    def test_r8_same_id_different_scope_is_not_memoized_together(self):
        a, b = condition("same", track_id="A"), condition("same", track_id="B")
        n = notice([req("same", [a]), {"req_id": "R:B", "logic_tree": ref("same"), "logic_basis": "explicit", "conditions": [b]}])
        result = evaluate_notice(n, Profile(selected_track="A", business_age_years=1), self.rg)
        self.assertEqual(result["n_conditions"], 2)
        ambiguous = req("same", [a, b], group("AND", ref("same"), ref("same")))
        same_requirement = evaluate_notice(notice([ambiguous]), Profile(selected_track="A", business_age_years=1), self.rg)
        self.assertEqual(same_requirement["requirements"][0]["status"], UNK)
        self.assertEqual(same_requirement["requirements"][0]["context_conflicts"], ["same"])
        self.assertTrue(all(result.status == UNK for result in same_requirement["conditions"]))

    def test_v4_n06_n14_track_trees_and_protected_holds_remain_diagnostic_only(self):
        root = Path(__file__).resolve().parents[1] / "outputs" / "v4_condition_integration_20261208"
        if not (root / "v4_notice_logic.jsonl").exists():
            self.skipTest("v4 integration artifacts are unavailable")
        rows = [json.loads(line) for line in (root / "v4_notice_logic.jsonl").read_text(encoding="utf-8").splitlines() if line]
        by_label = {row["notice_label"]: row for row in rows}
        for label in ("N06", "N14"):
            self.assertTrue(by_label[label]["track_roots"])
            self.assertIsNotNone(by_label[label]["application_root"])
        with (root / "notice_readiness_matrix.csv").open(encoding="utf-8-sig", newline="") as f:
            readiness = {row["notice_label"]: row for row in csv.DictReader(f)}
        self.assertEqual(readiness["N02"]["hold"], "True")
        self.assertEqual(readiness["N08"]["hold"], "True")
        self.assertEqual(readiness["N17"]["official_gold_promotion_possible"], "False")
        self.assertTrue(all(readiness[n]["actual_engine_execution_ready"] == "False" for n in ("N06", "N14")))


if __name__ == "__main__":
    unittest.main()
