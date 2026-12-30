import json
import hashlib
from datetime import date
from pathlib import Path

import pytest

from tools.graphrag.evaluator import Profile, SAT, UNK, UNSAT
from tools.graphrag.regions import RegionGraph
from tools.graphrag.v4_track_runner import (evaluate_v4_track, evaluate_v4_common, load_evidence_index,
                                            index_atoms, _evidence_is_verified)
from api.schemas.eligibility import ApplicantProfile
from api.services.eligibility import _profile_for_engine
from tests.local_data import skip_unless

ROOT = Path(__file__).resolve().parents[1]
V4_DIR = ROOT / "outputs/v4_condition_integration_20261208"
CHUNKS = ROOT / "outputs/baseline_recovery_20261208/restored/data/eval/new_three_value_review_v2_20261207/input_chunks.jsonl"
TODAY = date(2026, 12, 8)


@pytest.fixture(scope="module")
def v4_data():
    skip_unless(V4_DIR / "v4_notice_logic.jsonl", V4_DIR / "v4_atomic_conditions.jsonl", CHUNKS)
    notices = [json.loads(x) for x in (V4_DIR / "v4_notice_logic.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    atoms = {x["condition_id"]: x for x in
             (json.loads(line) for line in (V4_DIR / "v4_atomic_conditions.jsonl").read_text(encoding="utf-8").splitlines())}
    return {x["notice_label"]: x for x in notices}, atoms, load_evidence_index(CHUNKS)


def profile(notice, track, **values):
    return Profile(**values, fact_contract={"facts": [], "track_selections": [
        {"notice_id": notice["notice_id"], "track_id": track, "state": "PROVIDED"}
    ]})


def run(v4_data, label, track, **values):
    notices, atoms, evidence = v4_data
    notice = notices[label]
    return evaluate_v4_track(notice, atoms, profile(notice, track, **values), RegionGraph(), track,
                             today=TODAY, evidence_index=evidence)


def test_n06_selected_track_only_runs_its_reviewed_root(v4_data):
    result = run(v4_data, "N06", "채용애로", business_types=["중견기업"])
    ids = {x["condition_id"] for x in result["condition_results"]}
    assert result["status"] == UNK
    assert "V4A:D973FA531F0DA64E8DCA42BD" in ids
    assert "V4A:20C7E5CBA1946001817D6747" not in ids  # 대체인력 track
    type_result = next(x for x in result["condition_results"] if x["condition_id"] == "V4A:D973FA531F0DA64E8DCA42BD")
    assert type_result["status"] == SAT
    assert result["common_status"] == UNK  # unresolved common recruitment relation is not merged
    assert result["whole_notice_verdict"] is None


def test_n10_individual_award_scope_uses_applicant_type_binding(v4_data):
    result = run(v4_data, "N10", "개인포상", applicant_type=["개인"])
    condition = next(x for x in result["condition_results"]
                     if x["condition_id"] == "V4A:93BF197862E93F744E2EF1BD")
    assert condition["status"] == SAT
    assert condition["reason"] == "개인 허용"


def test_n20_pre_founder_scope_uses_applicant_type_binding(v4_data):
    notices, atoms, evidence = v4_data
    notice = notices["N20"]
    result = evaluate_v4_common(notice, atoms, Profile(applicant_type=["예비창업자"]),
                                RegionGraph(), "미선택", today=TODAY, evidence_index=evidence)
    entry = next(x for x in result["COMMON_REQUIRED"]["entries"]
                 if x["section_id"] == "N20-AUDIT-002:1")
    condition = next(x for x in entry["condition_results"]
                     if x["condition_id"] == "V4A:3E894FA7FEE36ED22C450399")
    assert condition["status"] == SAT


def test_api_profile_contract_reaches_limited_v4_track_runner(v4_data):
    notices, atoms, evidence = v4_data
    notice = notices["N06"]
    request_profile = ApplicantProfile(business_types=["중견기업"], fact_contract={
        "track_selections": [{"notice_id": notice["notice_id"], "track_id": "채용애로", "state": "PROVIDED"}]
    })
    profile_for_evaluator = _profile_for_engine(request_profile)
    result = evaluate_v4_track(notice, atoms, profile_for_evaluator, RegionGraph(), "채용애로",
                               today=TODAY, evidence_index=evidence)
    assert result["status"] == UNK
    assert next(x for x in result["condition_results"]
                if x["condition_id"] == "V4A:D973FA531F0DA64E8DCA42BD")["status"] == SAT


def test_n06_other_track_root_isolated_and_required_facts_stay_unknown(v4_data):
    result = run(v4_data, "N06", "대체인력", business_types=["중견기업"])
    ids = {x["condition_id"] for x in result["condition_results"]}
    assert result["status"] == UNK
    assert "V4A:20C7E5CBA1946001817D6747" in ids
    assert "V4A:D973FA531F0DA64E8DCA42BD" not in ids
    assert all(x["status"] == UNK for x in result["condition_results"])


@pytest.mark.parametrize("track", ["민간기업", "지원기관"])
def test_n14_selected_track_executes_only_supported_v4_adapter_and_preserves_unknowns(v4_data, track):
    result = run(v4_data, "N14", track, applicant_type=["공기업"], business_types=["중소기업"])
    ids = {x["condition_id"] for x in result["condition_results"]}
    assert result["status"] == UNK
    if track == "민간기업":
        assert "V4A:7B4C7942DC6C2B473746F528" not in ids
        assert any("ROLE_OR_UNIT_SCOPE_NOT_REPRESENTABLE_WITHOUT_MAPPING" in x["reason"] for x in result["condition_results"])
    else:
        assert "V4A:5D02E1586220EF9ADEBAEC8C" not in ids
        assert all(x["status"] == UNK for x in result["condition_results"])


def test_missing_wrong_or_conflicted_track_selection_fails_closed(v4_data):
    notices, atoms, evidence = v4_data
    notice = notices["N06"]
    for selections in ([], [{"notice_id": notice["notice_id"], "track_id": "대체인력", "state": "CONFLICT"}],
                       [{"notice_id": notice["notice_id"], "track_id": "대체인력", "state": "PROVIDED"}]):
        p = Profile(fact_contract={"facts": [], "track_selections": selections})
        result = evaluate_v4_track(notice, atoms, p, RegionGraph(), "채용애로", today=TODAY, evidence_index=evidence)
        assert result["status"] == UNK
        assert result["condition_results"] == []


def test_ast_boundary_rejects_empty_not_and_unknown_nodes(v4_data):
    notices, atoms, evidence = v4_data
    notice = dict(notices["N06"], track_roots={"bad": {"node_type": "LOGICAL_GROUP", "operator": "NOT", "children": []}})
    notice["sections"] = {"TRACK_REQUIRED": [{"track": "bad", "semantic_relation_status": "REVIEW_SPECIFIED"}]}
    p = Profile(fact_contract={"track_selections": [{"notice_id": notice["notice_id"], "track_id": "bad", "state": "PROVIDED"}]})
    result = evaluate_v4_track(notice, atoms, p, RegionGraph(), "bad", today=TODAY, evidence_index=evidence)
    assert result["status"] == UNK
    assert "children must be a non-empty array" in result["reason"]
    notice["track_roots"]["bad"] = {"node_type": "LOGICAL_GROUP", "operator": [], "children": [
        {"node_type": "CONDITION_REF", "condition_id": "x"}]}
    result = evaluate_v4_track(notice, atoms, p, RegionGraph(), "bad", today=TODAY, evidence_index=evidence)
    assert result["status"] == UNK and "unsupported operator" in result["reason"]


def test_same_condition_id_under_conflicting_not_parity_is_unknown(v4_data):
    notices, atoms, evidence = v4_data
    atom = dict(atoms["V4A:D973FA531F0DA64E8DCA42BD"], track="test")
    local_atoms = {**atoms, "V4A:D973FA531F0DA64E8DCA42BD": atom}
    notice = dict(notices["N06"], track_roots={"test": {"node_type": "LOGICAL_GROUP", "operator": "OR", "children": [
        {"node_type": "CONDITION_REF", "condition_id": "V4A:D973FA531F0DA64E8DCA42BD"},
        {"node_type": "LOGICAL_GROUP", "operator": "NOT", "children": [
            {"node_type": "CONDITION_REF", "condition_id": "V4A:D973FA531F0DA64E8DCA42BD"}]}]}})
    notice["sections"] = {"TRACK_REQUIRED": [{"track": "test", "semantic_relation_status": "REVIEW_SPECIFIED"}]}
    p = profile(notice, "test", business_types=["중견기업"])
    result = evaluate_v4_track(notice, local_atoms, p, RegionGraph(), "test", today=TODAY, evidence_index=evidence)
    assert result["status"] == UNK
    assert result["condition_results"][0]["reason"] == "same condition ID occurs under conflicting logical context"


def test_v4_exclusion_polarity_is_inverted_once_after_composite_ast(v4_data):
    notices, atoms, evidence = v4_data
    atom = {"condition_id": "X:EXCLUSION", "notice_id": "N-X", "track": None, "field": "BUSINESS_TYPE",
            "operator": "EQ", "value": "\uc911\uacac\uae30\uc5c5", "domain": "COMMON_EXCLUSION", "condition_role": "EXCLUSION",
            "assessment": "EXISTING_ATTRIBUTE", "execution_blockers": [], "engine_scalar_supported": True,
            "applicability_scope": "\uae30\uc5c5", "evaluation_phase": "APPLICATION", "fulfillment_phase": "APPLICATION",
            "requirement_kind": "CURRENT_STATE", "provenance": [{"namespace": "FINAL_REVIEW"}],
            "evidence": [{"chunk_id": "C-X", "start_char": 0, "end_char": 3, "evidence_quote": "abc",
                          "coordinate_basis": "SECTION_UNICODE_CODE_POINT_END_EXCLUSIVE",
                          "text_sha256": hashlib.sha256(b"abc").hexdigest()}]}
    n = {"notice_id": "N-X", "sections": {"COMMON_EXCLUSION": [{"section_id": "x",
         "semantic_relation_status": "REVIEW_SPECIFIED",
         "root": {"node_type": "LOGICAL_GROUP", "operator": "OR", "children":[
             {"node_type": "CONDITION_REF", "condition_id": "X:EXCLUSION"},
             {"node_type": "CONDITION_REF", "condition_id": "X:EXCLUSION_2"}]}}]}}
    # Use a supported, known mismatch for the second raw exclusion predicate.
    # OTHER is intentionally UNKNOWN and is covered by the evaluator contract test.
    atom2 = dict(atom, condition_id="X:EXCLUSION_2", value="협동조합")
    p = Profile(business_types=["\uc911\uacac\uae30\uc5c5"], fact_contract={"facts": [], "track_selections": []})
    chunks = {"C-X": {"notice_id": "N-X", "text": "abc", "content_hash": hashlib.sha256(b"abc").hexdigest()}}
    result = evaluate_v4_common(n, {"X:EXCLUSION": atom, "X:EXCLUSION_2": atom2}, p, RegionGraph(), None,
                                today=TODAY, evidence_index=chunks)
    assert result["COMMON_EXCLUSION"]["status"] == UNSAT  # OR(raw-positive) then one composite inversion
    assert [x["status"] for x in result["COMMON_EXCLUSION"]["condition_results"]] == [SAT, UNSAT]
    n["sections"]["COMMON_EXCLUSION"][0]["root"] = {"node_type": "LOGICAL_GROUP", "operator": "NOT", "children": [
        {"node_type": "CONDITION_REF", "condition_id": "X:EXCLUSION"}]}
    result_not = evaluate_v4_common(n, {"X:EXCLUSION": atom}, p, RegionGraph(), None,
                                    today=TODAY, evidence_index=chunks)
    assert result_not["COMMON_EXCLUSION"]["status"] == SAT


def test_source_tampering_cannot_reach_scalar_evaluator(v4_data):
    notices, atoms, evidence = v4_data
    notice = notices["N06"]
    altered = dict(atoms)
    atom = dict(atoms["V4A:D973FA531F0DA64E8DCA42BD"])
    atom["evidence"] = [dict(atom["evidence"][0], evidence_quote="tampered")]
    altered[atom["condition_id"]] = atom
    result = evaluate_v4_track(notice, altered, profile(notice, "채용애로", business_types=["중견기업"]),
                               RegionGraph(), "채용애로", today=TODAY, evidence_index=evidence)
    row = next(x for x in result["condition_results"] if x["condition_id"] == atom["condition_id"])
    assert row["status"] == UNK
    assert row["reason"] == "unverifiable source evidence coordinates"


def _n03_common(v4_data, fact_state="PROVIDED", value="ACTIVE", *, source_kind="GOVERNMENT_VERIFICATION",
                server_verified=True, facts_override=None):
    notices, atoms, evidence = v4_data
    notice = next(json.loads(x) for x in (V4_DIR / "v4_notice_logic.jsonl").read_text(encoding="utf-8").splitlines()
                  if json.loads(x).get("notice_id") == "BIZINFO:PBLN_000000000126184")
    fact = {"fact_id": "enterprise.operating_status", "state": fact_state, "value": value if fact_state == "PROVIDED" else None,
            "notice_id": notice["notice_id"], "object_type": "ENTERPRISE", "object_id": "company-1",
            "as_of": TODAY.isoformat(), "source_kind": source_kind}
    if server_verified:
        fact["server_verified"] = True
    facts = facts_override if facts_override is not None else [fact]
    profile = Profile(fact_contract={"facts": facts, "track_selections": []})
    if server_verified:
        profile.verified_fact_hashes = frozenset(hashlib.sha256(json.dumps(f, sort_keys=True, default=str).encode()).hexdigest() for f in facts)
    return notice, atoms, evidence, profile


@pytest.mark.parametrize(("value", "expected"), [("ACTIVE", SAT), ("SUSPENDED", UNSAT), ("CLOSED", UNSAT)])
def test_actual_v4_reviewed_operating_status_exclusion(value, expected, v4_data):
    notice, atoms, evidence, p = _n03_common(v4_data, value=value)
    result = evaluate_v4_common(notice, atoms, p, RegionGraph(), None, today=TODAY, evidence_index=evidence)
    section = next(e for e in result["COMMON_EXCLUSION"]["entries"] if e["section_id"] == "N03-AUDIT-003:1")
    assert section["status"] == expected
    assert {row["condition_id"] for row in section["condition_results"]} == {
        "V4A:37C485EF55D1BEE83408A37B", "V4A:F7815EA90C7BCAC0735FEF2C"}
    assert all(row["strength"] == "soft" for row in section["condition_results"])
    assert section["reason"] == "composite exclusion inverted once"


@pytest.mark.parametrize("state", ["MISSING", "CONFLICT"])
def test_actual_v4_operating_status_missing_or_conflict_stays_unknown(state, v4_data):
    notice, atoms, evidence, p = _n03_common(v4_data, fact_state=state)
    result = evaluate_v4_common(notice, atoms, p, RegionGraph(), None, today=TODAY, evidence_index=evidence)
    assert result["COMMON_EXCLUSION"]["status"] == UNK


def test_user_provided_government_verification_label_is_not_server_trusted(v4_data):
    notice, atoms, evidence, p = _n03_common(v4_data, server_verified=False)
    result = evaluate_v4_common(notice, atoms, p, RegionGraph(), None, today=TODAY, evidence_index=evidence)
    section = next(e for e in result["COMMON_EXCLUSION"]["entries"] if e["section_id"] == "N03-AUDIT-003:1")
    rows = section["condition_results"]
    assert all(row["status"] == UNK for row in rows)
    assert all("profile_fact_invalid_or_untrusted" in row["reason_codes"] for row in rows)


def test_duplicate_and_invalid_evidence_coordinates_fail_closed(v4_data, tmp_path):
    notices, atoms, evidence = v4_data
    atom = atoms["V4A:D973FA531F0DA64E8DCA42BD"]
    for changes in ({"start_char": -1}, {"end_char": 10**8}, {"evidence_quote": ""},
                    {"text_sha256": "0" * 64}):
        altered = dict(atom)
        altered["evidence"] = [dict(atom["evidence"][0], **changes)]
        assert not _evidence_is_verified(altered, atom["notice_id"], evidence)
    source = tmp_path / "duplicate.jsonl"
    row = next(iter(evidence.values()))
    source.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate source chunk ID"):
        load_evidence_index(source)


def test_duplicate_atomic_condition_ids_are_rejected(v4_data):
    _, atoms, _ = v4_data
    row = next(iter(atoms.values()))
    with pytest.raises(ValueError, match="duplicate atomic condition ID"):
        index_atoms([row, dict(row)])


def test_cross_track_reference_is_reported_as_malformed_and_unknown(v4_data):
    notices, atoms, evidence = v4_data
    notice = dict(notices["N06"], track_roots={"bad-track": {
        "node_type": "CONDITION_REF", "condition_id": "V4A:D973FA531F0DA64E8DCA42BD"}})
    notice["sections"] = {"TRACK_REQUIRED": [{"track": "bad-track", "semantic_relation_status": "REVIEW_SPECIFIED"}]}
    selected_atom = dict(atoms["V4A:D973FA531F0DA64E8DCA42BD"], track="other-track")
    result = evaluate_v4_track(notice, {**atoms, selected_atom["condition_id"]: selected_atom},
                               profile(notice, "bad-track"), RegionGraph(), "bad-track", today=TODAY,
                               evidence_index=evidence)
    row = result["condition_results"][0]
    assert row["status"] == UNK and row["malformed_track_structure"] is True


def test_common_and_track_only_join_under_explicit_relation_and_soft_failure_is_not_hard(v4_data):
    notices, atoms, evidence = v4_data
    n = dict(notices["N06"], common_track_relation_status="REVIEW_SPECIFIED", common_track_operator="AND")
    # An explicit, one-leaf soft common root that fails; selected track has its own SAT result.
    atom = dict(atoms["V4A:D973FA531F0DA64E8DCA42BD"], track=None, domain="COMMON_REQUIRED", strength="soft")
    n["sections"] = {"TRACK_REQUIRED": [{"track": "x", "semantic_relation_status": "REVIEW_SPECIFIED"}],
                      "COMMON_REQUIRED": [{"semantic_relation_status": "REVIEW_SPECIFIED",
                                           "root": {"node_type": "CONDITION_REF", "condition_id": atom["condition_id"]}}]}
    n["track_roots"] = {"x": {"node_type": "CONDITION_REF", "condition_id": atom["condition_id"]}}
    atom["track"] = "x"  # common-root adapter accepts the same notice-wide fact atom in this synthetic fixture
    p = profile(n, "x", business_types=["OTHER"])
    result = evaluate_v4_track(n, {**atoms, atom["condition_id"]: atom}, p, RegionGraph(), "x", today=TODAY,
                               evidence_index=evidence)
    assert result["common_track_relation_applied"] is True
    assert result["common_results"]["soft_fail_condition_ids"] == ["COMMON_REQUIRED"]
    assert result["combined_status"] == UNK


def test_malformed_eq_in_and_missing_refs_fail_closed(v4_data):
    notices, atoms, evidence = v4_data
    atom = dict(atoms["V4A:D973FA531F0DA64E8DCA42BD"], track="test", value=["bad-shape"])
    local = {**atoms, atom["condition_id"]: atom}
    notice = dict(notices["N06"], track_roots={"test": {"node_type": "CONDITION_REF", "condition_id": atom["condition_id"]}})
    notice["sections"] = {"TRACK_REQUIRED": [{"track": "test", "semantic_relation_status": "REVIEW_SPECIFIED"}]}
    result = evaluate_v4_track(notice, local, profile(notice, "test"), RegionGraph(), "test", today=TODAY,
                               evidence_index=evidence)
    assert result["status"] == UNK
    notice["track_roots"]["test"] = {"node_type": "CONDITION_REF", "condition_id": "missing:id"}
    result = evaluate_v4_track(notice, local, profile(notice, "test"), RegionGraph(), "test", today=TODAY,
                               evidence_index=evidence)
    assert result["status"] == UNK
    assert result["condition_results"][0]["reason"] == "missing atom or notice ID mismatch"


def test_two_fact_orderings_with_conflicting_values_are_both_unknown(v4_data):
    results = []
    for order in (("ACTIVE", "CLOSED"), ("CLOSED", "ACTIVE")):
        notice, atoms, evidence, _ = _n03_common(v4_data)
        facts = [{"fact_id": "enterprise.operating_status", "state": "PROVIDED", "value": value,
                  "notice_id": notice["notice_id"], "object_type": "ENTERPRISE", "object_id": "company-1",
                  "as_of": TODAY.isoformat(), "source_kind": "GOVERNMENT_VERIFICATION", "server_verified": True}
                 for value in order]
        p = Profile(fact_contract={"facts": facts, "track_selections": []})
        results.append(evaluate_v4_common(notice, atoms, p, RegionGraph(), None, today=TODAY,
                                          evidence_index=evidence)["COMMON_EXCLUSION"]["status"])
    assert results == [UNK, UNK]


def test_track_a_sat_track_b_unsat_and_unselected_b_is_isolated(v4_data):
    notices, atoms, evidence = v4_data
    a = dict(atoms["V4A:D973FA531F0DA64E8DCA42BD"], condition_id="SYN:A", track="A",
             value="\\uc911\\uacac\\uae30\\uc5c5")
    b = dict(a, condition_id="SYN:B", track="B", value="\\uc911\\uc18c\\uae30\\uc5c5")
    n = dict(notices["N06"], track_roots={
        "A": {"node_type": "CONDITION_REF", "condition_id": "SYN:A"},
        "B": {"node_type": "CONDITION_REF", "condition_id": "SYN:B"}})
    n["sections"] = {"TRACK_REQUIRED": [
        {"track": "A", "semantic_relation_status": "REVIEW_SPECIFIED"},
        {"track": "B", "semantic_relation_status": "REVIEW_SPECIFIED"}]}
    p = profile(n, "A", business_types=["\\uc911\\uacac\\uae30\\uc5c5"])
    result = evaluate_v4_track(n, {**atoms, "SYN:A": a, "SYN:B": b}, p, RegionGraph(), "A",
                               today=TODAY, evidence_index=evidence)
    assert result["status"] == SAT
    assert [x["condition_id"] for x in result["condition_results"]] == ["SYN:A"]
    result_b = evaluate_v4_track(n, {**atoms, "SYN:A": a, "SYN:B": b},
                                 profile(n, "B", business_types=["\\uc911\\uacac\\uae30\\uc5c5"]),
                                 RegionGraph(), "B", today=TODAY, evidence_index=evidence)
    assert result_b["status"] == UNSAT


def test_same_track_label_is_notice_scoped_and_not_auto_selected(v4_data):
    notices, atoms, evidence = v4_data
    track = next(iter(notices["N06"]["track_roots"]))
    n = dict(notices["N06"], notice_id="OTHER:NOTICE", track_roots={track: notices["N06"]["track_roots"][track]})
    n["sections"] = {"TRACK_REQUIRED": [{"track": track, "semantic_relation_status": "REVIEW_SPECIFIED"}]}
    p = Profile(fact_contract={"facts": [], "track_selections": [
        {"notice_id": notices["N06"]["notice_id"], "track_id": track, "state": "PROVIDED"}]})
    result = evaluate_v4_track(n, atoms, p, RegionGraph(), track, today=TODAY, evidence_index=evidence)
    assert result["status"] == UNK
    assert result["condition_results"] == []


def test_common_hard_failure_is_distinguished_from_soft_failure(v4_data):
    notices, atoms, evidence = v4_data
    atom = dict(atoms["V4A:D973FA531F0DA64E8DCA42BD"], condition_id="SYN:HARD", track="x",
                strength="hard", strength_basis="REVIEWED_EXPLICIT", value="\\uc911\\uc18c\\uae30\\uc5c5")
    n = dict(notices["N06"], notice_id=atom["notice_id"],
             common_track_relation_status="REVIEW_SPECIFIED", common_track_operator="AND",
             track_roots={"x": {"node_type": "CONDITION_REF", "condition_id": "SYN:HARD"}},
             sections={"TRACK_REQUIRED": [{"track": "x", "semantic_relation_status": "REVIEW_SPECIFIED"}],
                       "COMMON_REQUIRED": [{"section_id": "hard", "semantic_relation_status": "REVIEW_SPECIFIED",
                                            "root": {"node_type": "CONDITION_REF", "condition_id": "SYN:HARD"}}]})
    p = profile(n, "x", business_types=["\\uc911\\uacac\\uae30\\uc5c5"])
    result = evaluate_v4_track(n, {**atoms, "SYN:HARD": atom}, p, RegionGraph(), "x", today=TODAY,
                               evidence_index=evidence)
    assert result["common_results"]["hard_fail_condition_ids"] == ["COMMON_REQUIRED"]
    assert result["combined_status"] == UNSAT


def test_ast_cycle_is_rejected_and_not_evaluated(v4_data):
    notices, atoms, evidence = v4_data
    root = {"node_type": "LOGICAL_GROUP", "operator": "AND", "children": []}
    root["children"].append(root)
    n = dict(notices["N06"], track_roots={"cycle": root},
             sections={"TRACK_REQUIRED": [{"track": "cycle", "semantic_relation_status": "REVIEW_SPECIFIED"}]})
    result = evaluate_v4_track(n, atoms, profile(n, "cycle"), RegionGraph(), "cycle", today=TODAY,
                               evidence_index=evidence)
    assert result["status"] == UNK and "cyclic AST" in result["reason"]
