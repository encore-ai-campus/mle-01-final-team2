"""Compare original and C-corrected v4 candidates without granting approval."""
import csv
import json
from collections import Counter
from datetime import date

from api.schemas.eligibility import ApplicantProfile
from api.services.eligibility import _profile_for_engine
from tools.apply_core_c_corrections import ATOM_FILE, BASE, LOGIC_FILE, OUT, ROOT, SOURCE, digest, read
from tools.graphrag.v4_notice_runner import evaluate_v4_notice
from tools.graphrag.v4_track_runner import index_atoms, load_evidence_index
from tools.run_service_eval_v2 import FIXED_INPUT_SHA256, LABELS

CASES = ROOT / "data/evaluations/core_goldset_baseline_20261215/frozen_profile_labels_47_fixed.jsonl"
AS_OF = date(2026, 12, 4)
CHUNKS = SOURCE.with_name("input_chunks.jsonl")


def shape(node):
    if not node:
        return None
    if node["node_type"] == "CONDITION_REF":
        return node["condition_id"]
    return [node["operator"], *map(shape, node["children"])]


def sections(notice):
    return {entry["section_id"]: {"domain": domain, "track": entry.get("track"),
                                   "tree": shape(entry["root"])}
            for domain, entries in notice["sections"].items() for entry in entries}


def differences(before, after):
    return {key: {"before": before.get(key), "after": after.get(key)}
            for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)}


def condition_signals(result):
    return {row["condition_id"]: {key: row.get(key) for key in
                                  ("raw_predicate_status", "status", "strength", "evaluator_executed", "reason")}
            for row in result["conditions"]}


def section_signals(result):
    return {row["section_id"]: {key: row[key] for key in
                                ("status", "hard_status", "raw_predicate_status", "condition_ids")}
            for row in result["sections"]}


def metrics(cases, results):
    pairs = [(case["reference_verdict"], result["verdict"])
             for case, result in zip(cases, results, strict=True)]
    assert all(ref in LABELS and pred in LABELS for ref, pred in pairs)
    matrix = {x: {y: pairs.count((x, y)) for y in LABELS} for x in LABELS}
    f1s = []
    for label in LABELS:
        denominator = sum(matrix[label].values()) + sum(row[label] for row in matrix.values())
        f1s.append(2 * matrix[label][label] / denominator if denominator else 0.0)
    wrong = [case["case_id"] for case, (ref, pred) in zip(cases, pairs, strict=True)
             if pred in {"ELIGIBLE", "NOT_ELIGIBLE"} and ref != pred]
    return {"accuracy": sum(ref == pred for ref, pred in pairs) / len(cases),
            "macro_f1": sum(f1s) / len(f1s), "confusion_matrix": matrix,
            "verdict_distribution": dict(Counter(pred for _, pred in pairs)),
            "wrong_definitive_count": len(wrong), "wrong_definitive_cases": wrong,
            "req_unparsed_count": None, "req_unparsed_rate": None,
            "req_unparsed_note": "The v4 runner reports gate reasons, not the API REQ_UNPARSED code.",
            "gate_failure_counts": dict(sorted(Counter(reason for result in results
                                                       for reason in result["reasons"]).items()))}


def diagnose(results):
    return {
        "executed_atom_calls": sum(len(r["integrated_executed_ids"]) for r in results),
        "unique_executed_atoms": len({cid for r in results for cid in r["integrated_executed_ids"]}),
        "atom_raw_status_counts": dict(Counter(s["raw_predicate_status"] for r in results
                                               for s in r["conditions"])),
        "section_status_counts": dict(Counter(s["status"] for r in results for s in r["sections"])),
        "application_status_counts": dict(Counter(r["application_status"] for r in results)),
    }


def main():
    paths = [CASES, CHUNKS, BASE / ATOM_FILE, BASE / LOGIC_FILE, OUT / ATOM_FILE, OUT / LOGIC_FILE,
             ROOT / "tools/graphrag/v4_notice_runner.py", ROOT / "tools/graphrag/v4_track_runner.py"]
    fingerprints = {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}
    manifest = json.loads((OUT / "candidate_manifest.json").read_text(encoding="utf-8"))
    assert all(digest(ROOT / relative) == sha for relative, sha in manifest.items())
    assert digest(CASES) == FIXED_INPUT_SHA256
    cases = read(CASES)
    assert len(cases) == len({case["case_id"] for case in cases}) == 47
    assert {case["as_of"] for case in cases} == {AS_OF.isoformat()}
    old, new = ({n["notice_id"]: n for n in read(root / LOGIC_FILE)} for root in (BASE, OUT))
    old_atoms, new_atoms = (index_atoms(read(root / ATOM_FILE)) for root in (BASE, OUT))
    assert old.keys() == new.keys()
    for dataset in (old, new):
        assert all(not row["whole_notice_completeness_confirmed"] and not row["engine_execution_allowed"]
                   for row in dataset.values())
    assert all(not row["engine_execution_allowed"] for dataset in (old_atoms, new_atoms)
               for row in dataset.values())
    evidence = load_evidence_index(CHUNKS)
    results = {"before": [], "after": []}
    for case in cases:
        nid = case["notice_id"]
        for side, dataset, atoms in (("before", old, old_atoms), ("after", new, new_atoms)):
            profile = _profile_for_engine(ApplicantProfile(**case["profile_input"]))
            results[side].append(evaluate_v4_notice(dataset[nid], atoms, evidence, profile, today=AS_OF))

    notice_diagnostics = {}
    for nid, before in old.items():
        after = new[nid]
        before_atoms = {cid: row for cid, row in old_atoms.items() if row["notice_id"] == nid}
        after_atoms = {cid: row for cid, row in new_atoms.items() if row["notice_id"] == nid}
        changed_atoms = [cid for cid in sorted(before_atoms.keys() | after_atoms.keys())
                         if before_atoms.get(cid) != after_atoms.get(cid)]
        root_changes = differences(
            {key: shape(before[key]) for key in ("application_root", "integrated_track_union_root")},
            {key: shape(after[key]) for key in ("application_root", "integrated_track_union_root")})
        track_changes = differences({k: shape(v) for k, v in before["track_roots"].items()},
                                    {k: shape(v) for k, v in after["track_roots"].items()})
        section_changes = differences(sections(before), sections(after))
        if changed_atoms or root_changes or track_changes or section_changes:
            notice_diagnostics[nid] = {"notice_label": before["notice_label"], "changed_atom_ids": changed_atoms,
                                       "changed_sections": section_changes, "changed_roots": root_changes,
                                       "changed_track_roots": track_changes}

    case_rows = []
    for case, before, after in zip(cases, results["before"], results["after"], strict=True):
        row = {key: case[key] for key in ("case_id", "notice_id", "reference_verdict")}
        row["notice_label"] = before["notice_label"]
        for name, result in (("before", before), ("after", after)):
            row[name] = {key: result[key] for key in ("verdict", "application_status", "section_eligibility_status",
                         "selected_track", "gates", "integrated_executed_ids", "unknown_ids")}
        row["gate_changes"] = differences(before["gates"], after["gates"])
        row["condition_signal_changes"] = differences(condition_signals(before), condition_signals(after))
        row["section_signal_changes"] = differences(section_signals(before), section_signals(after))
        row["changed_candidate_data_on_notice"] = case["notice_id"] in notice_diagnostics
        case_rows.append(row)

    output = {"case_count": len(cases), "reference_date": AS_OF.isoformat(), "input_sha256": fingerprints,
              "gated_metrics": {side: metrics(cases, data) for side, data in results.items()},
              "development_diagnostics": {side: diagnose(data) for side, data in results.items()},
              "changed_verdict_case_ids": [r["case_id"] for r in case_rows if r["before"]["verdict"] != r["after"]["verdict"]],
              "notice_level_structure_changes": notice_diagnostics, "case_results": case_rows}
    assert all(digest(ROOT / relative) == sha for relative, sha in fingerprints.items())
    (OUT / "offline_v4_comparison_47.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                                                       encoding="utf-8")
    with (OUT / "offline_v4_case_comparison_47.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["case_id", "notice_id", "notice_label", "reference_verdict", "before_verdict", "after_verdict",
                         "before_application_status", "after_application_status", "changed_candidate_data_on_notice",
                         "changed_gate_count", "changed_condition_signal_count", "changed_section_signal_count"])
        for r in case_rows:
            writer.writerow([r["case_id"], r["notice_id"], r["notice_label"], r["reference_verdict"],
                             r["before"]["verdict"], r["after"]["verdict"], r["before"]["application_status"],
                             r["after"]["application_status"], r["changed_candidate_data_on_notice"],
                             len(r["gate_changes"]), len(r["condition_signal_changes"]), len(r["section_signal_changes"])])
    print(json.dumps({key: output[key] for key in ("gated_metrics", "development_diagnostics",
                                                  "changed_verdict_case_ids")}, indent=2))


if __name__ == "__main__":
    main()
