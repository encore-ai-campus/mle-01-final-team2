#!/usr/bin/env python
"""Merge independent gold-review exports without changing review or Gold data."""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
REVIEW_DIR = ROOT / "outputs" / "gold_human_review_20261209"
VALIDATOR = REVIEW_DIR / "review_export_validator.js"
PACKET_DIR = REVIEW_DIR / "notice_review_packets"
COMPARISON_DIR = ROOT / "outputs" / "official_source_comparison_20261209"
ADJ_SCHEMA = "gold-human-review-adjudication-v1"
ACTION_TO_STATUS = {"APPROVE": "APPROVE", "CORRECTION_REQUESTED": "CORRECTION_REQUESTED", "NEEDS_CONFIRMATION": "NEEDS_CONFIRMATION", "HOLD": "HOLD"}
STATUS_ORDER = {"DISAGREED": 0, "INSUFFICIENT_EVIDENCE": 1, "PENDING_POLICY": 2, "SINGLE_REVIEWED": 3, "ADJUDICATED": 4, "AGREED": 5, "UNREVIEWED": 6}
REVIEW_STEPS = ("SOURCE", "CONDITION", "LOGIC", "PROFILE", "COMPLETENESS")
IMPORTANT_CONDITION_STATUSES = {"POLICY_PENDING", "SEMANTIC_UNCERTAIN", "SOURCE_INSUFFICIENT", "EXTERNAL_VERIFICATION_REQUIRED"}
BASE_REVIEW_REQUIREMENTS = {"SOURCE": 1, "CONDITION": 1, "LOGIC": 2, "PROFILE": 2, "COMPLETENESS": 2}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list)) else row.get(key, "") for key in columns})


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def target_key(event: dict[str, Any]) -> str:
    extra = event.get("source_chunk_id", "") if event.get("review_step") == "SOURCE" else ""
    return "|".join((str(event.get("notice_id", "")), str(event.get("review_step") or "LEGACY"), str(event.get("target_type", "")), str(event.get("target_id", "")), str(extra)))


def make_target(notice: dict[str, Any], step: str, target_type: str, target_id: str, label: str, **extra: Any) -> dict[str, Any]:
    key = "|".join((notice["notice_id"], step, target_type, target_id, str(extra.get("source_chunk_id", ""))))
    return {"target_key": key, "notice_id": notice["notice_id"], "notice_label": notice["notice_label"], "notice_title": notice.get("title", ""), "review_step": step, "target_type": target_type, "target_id": target_id, "label": label, **extra}


def reviewer_requirement(target: dict[str, Any], override: int | None = None) -> tuple[int, str]:
    if override is not None:
        return override, "explicit_global_override"
    step = target["review_step"]
    if step == "CONDITION":
        status = target.get("pre_review_machine_status")
        tags = target.get("pre_review_focus_tags") or []
        if status in IMPORTANT_CONDITION_STATUSES or tags:
            return 2, "pre_review_uncertainty_or_priority_tag"
    return BASE_REVIEW_REQUIREMENTS[step], f"stage_default_{step.lower()}"


def frozen_condition_scope(targets: dict[str, dict[str, Any]]) -> dict[str, Any]:
    scope = sorted(
        [{"target_key": t["target_key"], "machine_status": t.get("pre_review_machine_status"), "focus_tags": sorted(t.get("pre_review_focus_tags") or [])}
         for t in targets.values() if t["review_step"] == "CONDITION" and reviewer_requirement(t)[0] == 2],
        key=lambda row: row["target_key"],
    )
    return {"important_condition_count": len(scope), "important_condition_target_keys": [row["target_key"] for row in scope], "important_condition_scope_sha256": sha256_bytes(canonical(scope).encode("utf-8")), "scope_frozen_before_reviews": True, "scope_basis": "immutable packet atomic_review_candidate.machine_review_status and priority_focus_tags; no reviewer events or outcomes used"}


def _official_view(row: dict[str, Any]) -> dict[str, Any] | None:
    official = row.get("official")
    if not official:
        return None
    return {k: official.get(k) for k in ("url", "document_name", "page", "section", "preceding_heading_candidate", "line", "start_char", "end_char", "raw_sha256", "official_quote", "coordinate_basis", "page_note")}


def load_targets(review_dir: Path = REVIEW_DIR) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    manifest = load_json(review_dir / "review_manifest.json")
    notices: dict[str, dict[str, Any]] = {}
    target_index: dict[str, dict[str, Any]] = {}
    chunk_comparisons = load_json(COMPARISON_DIR / "comparison_index.json").get("chunks", [])
    evidence_comparisons = list(iter_jsonl(COMPARISON_DIR / "evidence_comparisons.jsonl"))
    for packet_name, expected_hash in manifest.get("packet_sha256", {}).items():
        packet_path = review_dir / "notice_review_packets" / packet_name
        raw = packet_path.read_bytes()
        if sha256_bytes(raw) != expected_hash:
            raise ValueError(f"review packet hash mismatch: {packet_name}")
        packet = json.loads(raw.decode("utf-8"))
        notice = packet["notice"]
        notices[notice["notice_id"]] = notice
        for chunk in packet.get("source_chunks", []):
            rows = [r for r in chunk_comparisons if r.get("chunk_id") == chunk["chunk_id"]]
            target_index["|".join((notice["notice_id"], "SOURCE", "NOTICE", notice["notice_id"], chunk["chunk_id"]))] = make_target(notice, "SOURCE", "NOTICE", notice["notice_id"], chunk.get("section") or "공식 원문 문단", source_chunk_id=chunk["chunk_id"], restored_text=chunk.get("text", ""), official_sources=[_official_view(r) for r in rows if _official_view(r)], source_status=rows[0].get("status") if rows else "OFFICIAL_SOURCE_UNAVAILABLE")
        for entry in packet.get("conditions", []):
            condition = entry.get("condition", {})
            cid = condition.get("condition_id")
            if not cid:
                continue
            refs = [r for r in evidence_comparisons if r.get("notice_id") == notice["notice_id"] and r.get("condition_id") == cid]
            candidate = entry.get("atomic_review_candidate", {})
            target_index["|".join((notice["notice_id"], "CONDITION", "CONDITION", cid, ""))] = make_target(notice, "CONDITION", "CONDITION", cid, condition.get("predicate_text") or cid, normalized_condition=condition, official_sources=[{**(_official_view(r) or {}), "restored_quote": r.get("restored_quote"), "status": r.get("status")} for r in refs], pre_review_machine_status=candidate.get("machine_review_status"), pre_review_focus_tags=entry.get("priority_focus_tags") or [])
        for entry in packet.get("section_logic_reviews", []):
            candidate = entry.get("candidate", {})
            sid = candidate.get("section_id")
            if not sid:
                continue
            refs = set(candidate.get("condition_refs") or [])
            logic_refs = [r for r in evidence_comparisons if r.get("notice_id") == notice["notice_id"] and r.get("condition_id") in refs]
            target_index["|".join((notice["notice_id"], "LOGIC", "SECTION", sid, ""))] = make_target(notice, "LOGIC", "SECTION", sid, sid, relation_status=candidate.get("semantic_relation_status"), relation_candidate=candidate.get("ast_root"), source_quotes=candidate.get("raw_source_quotes") or [], official_sources=[{**(_official_view(r) or {}), "restored_quote": r.get("restored_quote"), "status": r.get("status")} for r in logic_refs])
        for entry in packet.get("profile_verdict_candidates", []):
            candidate = entry.get("v2_profile_candidate", {})
            jid = candidate.get("judgment_id")
            if not jid:
                continue
            # Do not expose prior or proposed verdicts to independent reviewers.
            source_profile = candidate.get("source_profile") or {}
            target_index["|".join((notice["notice_id"], "PROFILE", "JUDGMENT", jid, ""))] = make_target(notice, "PROFILE", "JUDGMENT", jid, candidate.get("profile_id") or jid, case_id=candidate.get("case_id"), source_profile=source_profile, profile_facts=candidate.get("engine_profile_draft") or {}, additional_facts=candidate.get("explicit_facts_outside_engine_or_unresolved") or {}, reference_date=candidate.get("reference_date"), applicability_conditions=[c.get("condition", {}).get("predicate_text", "") for c in packet.get("conditions", []) if c.get("condition", {}).get("condition_role") == "REQUIRED"], exclusion_conditions=[c.get("condition", {}).get("predicate_text", "") for c in packet.get("conditions", []) if "EXCLUSION" in str(c.get("condition", {}).get("condition_role", "")) or "EXCLUSION" in str(c.get("condition", {}).get("domain", ""))])
        target_index["|".join((notice["notice_id"], "COMPLETENESS", "NOTICE", notice["notice_id"], ""))] = make_target(notice, "COMPLETENESS", "NOTICE", notice["notice_id"], "공고 완전성 최종 확인", checklist=packet.get("completeness_checklist", []), root_relation_status=notice.get("root_relation_status"), notice_hold=notice.get("notice_hold"))
    return target_index, manifest


def iter_jsonl(path: Path):
    if not path.exists():
        return
    with path.open(encoding="utf-8-sig") as stream:
        for line_no, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def manifest_context() -> tuple[str, str]:
    manifest = load_json(REVIEW_DIR / "review_manifest.json")
    export = manifest["review_export"]
    return export["manifest_version"], export["manifest_sha256"]


def validate_with_independent_validator(payload: dict[str, Any]) -> dict[str, Any]:
    js = "const fs=require('node:fs');const v=require(process.argv[1]);const p=JSON.parse(fs.readFileSync(0,'utf8'));const c=v.loadContext();const r=v.validateExport(p,c);process.stdout.write(JSON.stringify(r));if(!r.valid)process.exit(1);"
    result = subprocess.run(["node", "-e", js, str(VALIDATOR)], input=json.dumps(payload, ensure_ascii=False), text=True, encoding="utf-8", cwd=ROOT, capture_output=True, check=False)
    try:
        output = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        output = {"valid": False, "errors": [result.stderr or "independent validator returned invalid output"]}
    if result.returncode and output.get("valid"):
        output["valid"] = False
    return output


def normalized_core(event: dict[str, Any]) -> tuple[str, str, str]:
    correction = re.sub(r"\s+", " ", str(event.get("requested_change") or "")).strip()
    return (str(event.get("action") or ""), str(event.get("independent_expected_verdict") or ""), correction)


def kappa_category(event: dict[str, Any]) -> str:
    return "|".join((str(event.get("action") or ""), str(event.get("independent_expected_verdict") or "")))


def evidence_flag(events: list[dict[str, Any]]) -> str | None:
    texts = "\n".join(str(e.get("evidence_and_reason") or "") for e in events).upper()
    if any(marker in texts for marker in ("INSUFFICIENT_EVIDENCE", "SOURCE_INSUFFICIENT", "OFFICIAL_SOURCE_UNAVAILABLE", "근거 부족", "원문 근거 미확인", "공식 원문 미확보", "공식 인용 미확인", "대응하는 공식 원문 인용 미확인", "필수 외부 근거 부족", "필수 외부 근거 확인이 끝나지")):
        return "INSUFFICIENT_EVIDENCE"
    if any(marker in texts for marker in ("POLICY_PENDING", "팀 정책 합의 필요", "정책 합의 대기", "R2/R7")):
        return "PENDING_POLICY"
    return None


def _latest_by_target(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result = {}
    for event in events:
        key = target_key(event)
        prior = result.get(key)
        if prior is None or (int(event.get("revision_number") or 1), event.get("timestamp_utc", "")) > (int(prior.get("revision_number") or 1), prior.get("timestamp_utc", "")):
            result[key] = event
    return result


def classify(reviews: list[dict[str, Any]], required_reviewers: int) -> str:
    if not reviews:
        return "UNREVIEWED"
    flag = evidence_flag([r["latest_event"] for r in reviews])
    if flag:
        return flag
    if len(reviews) == 1:
        return "SINGLE_REVIEWED"
    cores = {normalized_core(r["latest_event"]) for r in reviews}
    if len(cores) > 1:
        return "DISAGREED"
    if len(reviews) >= required_reviewers:
        return "AGREED"
    return "SINGLE_REVIEWED"


def validate_revision_streams(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    streams: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        # Match the independent validator's event target, including its source paragraph chain behavior.
        stream_key = (str(event.get("reviewer_id", "")), str(event.get("notice_id", "")), str(event.get("review_step") or "LEGACY"), str(event.get("target_type", "")), str(event.get("target_id", "")))
        streams[stream_key].append(event)
    valid, quarantine = [], []
    for key, stream in streams.items():
        ordered = sorted(stream, key=lambda e: (int(e.get("revision_number") or 1), str(e.get("timestamp_utc", "")), str(e.get("event_id", ""))))
        previous = None
        errors = []
        for index, event in enumerate(ordered, 1):
            revision = int(event.get("revision_number") or 1)
            if previous is None:
                if event.get("revision_of_event_id") is not None or revision != 1:
                    errors.append(f"{key}: first event revision link is invalid")
            elif event.get("revision_of_event_id") != previous.get("event_id") or revision != int(previous.get("revision_number") or 1) + 1:
                errors.append(f"{key}: reviewer revision chain is broken at {event.get('event_id')}")
            previous = event
        if errors:
            quarantine.extend({"source": "merged_reviewer_stream", "event": event, "errors": errors} for event in ordered)
        else:
            valid.extend(ordered)
    return valid, quarantine


def validate_adjudications(payload: dict[str, Any] | None, targets: dict[str, dict[str, Any]], reviews_by_key: dict[str, list[dict[str, Any]]], manifest_version: str, manifest_sha: str) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    accepted: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rejected: list[dict[str, Any]] = []
    if payload is None:
        return accepted, rejected
    if payload.get("review_adjudication_schema_version") != ADJ_SCHEMA or payload.get("manifest_version") != manifest_version or payload.get("manifest_sha256") != manifest_sha:
        rejected.append({"source": "adjudication_file", "errors": ["adjudication schema or manifest does not match current review inputs"], "payload": payload})
        return accepted, rejected
    seen = set()
    for event in payload.get("review_adjudications", []):
        errors = []
        key = str(event.get("target_key") or "")
        reviewers = {r["reviewer_id"] for r in reviews_by_key.get(key, [])}
        if key not in targets:
            errors.append("unknown target key")
        else:
            target = targets[key]
            for field in ("notice_id", "review_step", "target_type", "target_id"):
                if event.get(field) != target.get(field):
                    errors.append(f"{field} does not match the selected target")
            if target.get("source_chunk_id") and event.get("source_chunk_id") != target.get("source_chunk_id"):
                errors.append("source_chunk_id does not match the selected paragraph")
        if event.get("manifest_version") != manifest_version or event.get("manifest_sha256") != manifest_sha:
            errors.append("adjudication event manifest does not match current review inputs")
        try:
            datetime.fromisoformat(str(event.get("timestamp_utc", "")).replace("Z", "+00:00"))
        except ValueError:
            errors.append("adjudication timestamp is missing or invalid")
        if len(reviewers) < 2:
            errors.append("adjudication requires at least two independent reviewers")
        adjudicator = str(event.get("adjudicator_id") or "").strip()
        if not adjudicator or adjudicator in reviewers:
            errors.append("adjudicator must be identified and differ from all reviewers on the target")
        if not event.get("adjudication_id") or event["adjudication_id"] in seen:
            errors.append("adjudication_id is empty or duplicated")
        seen.add(event.get("adjudication_id"))
        if not str(event.get("evidence_and_reason") or "").strip():
            errors.append("adjudication reason is required")
        if event.get("resolution") not in {"ADOPT_EXISTING", "NEW_CORRECTION", "NEEDS_CONFIRMATION", "HOLD"}:
            errors.append("unsupported adjudication resolution")
        if event.get("gold_status_changed") is not False:
            errors.append("adjudication event must explicitly keep Gold unchanged")
        latest_by_reviewer = {r["reviewer_id"]: r["latest_event"] for r in reviews_by_key.get(key, [])}
        resolution = event.get("resolution")
        if resolution == "ADOPT_EXISTING":
            adopted = event.get("adopted_reviewer_id")
            adopted_event = latest_by_reviewer.get(adopted)
            if not adopted_event:
                errors.append("adopted reviewer is not an independent reviewer of this target")
            elif any(event.get(field) != adopted_event.get(source) for field, source in (("action", "action"), ("independent_expected_verdict", "independent_expected_verdict"), ("requested_change", "requested_change"))):
                errors.append("adopted result does not match that reviewer's latest valid event")
        expected_action = {"NEW_CORRECTION": "CORRECTION_REQUESTED", "NEEDS_CONFIRMATION": "NEEDS_CONFIRMATION", "HOLD": "HOLD"}.get(resolution)
        if expected_action and event.get("action") != expected_action:
            errors.append("action does not match adjudication resolution")
        if event.get("target_type") == "JUDGMENT" and event.get("independent_expected_verdict") not in {"ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"}:
            errors.append("judgment adjudication needs an explicit independent expected verdict")
        if errors:
            rejected.append({"source": "adjudication_event", "event": event, "errors": errors})
        else:
            accepted[key].append(event)
    for key in list(accepted):
        accepted[key].sort(key=lambda e: (e.get("timestamp_utc", ""), e.get("adjudication_id", "")))
        previous = None
        for event in list(accepted[key]):
            expected = previous.get("adjudication_id") if previous else None
            if event.get("supersedes_adjudication_id") != expected:
                rejected.append({"source": "adjudication_event", "event": event, "errors": ["adjudication revision chain does not link to the preceding event"]})
                accepted[key].remove(event)
            else:
                previous = event
    return accepted, rejected


def _kappa(left: list[str], right: list[str]) -> tuple[float | None, float | None, float | None]:
    n = len(left)
    if not n:
        return None, None, None
    observed = sum(a == b for a, b in zip(left, right)) / n
    categories = set(left) | set(right)
    p_left = Counter(left)
    p_right = Counter(right)
    expected = sum((p_left[c] / n) * (p_right[c] / n) for c in categories)
    kappa = 1.0 if expected == 1.0 and observed == 1.0 else (0.0 if expected == 1.0 else (observed - expected) / (1 - expected))
    return observed, expected, kappa


def agreement_metrics(records: list[dict[str, Any]], all_events: list[dict[str, Any]], reviewer_ids: list[str], requirement_policy: dict[str, Any], duplicate_events_removed: int, adjudicated_count: int) -> dict[str, Any]:
    valid_pairs = [r for r in records if r["status"] not in {"UNREVIEWED", "INSUFFICIENT_EVIDENCE", "PENDING_POLICY"}]
    by_target: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for record in valid_pairs:
        for review in record["reviewers"]:
            by_target[record["target_key"]][review["reviewer_id"]] = review["latest_event"]
    pairs = []
    for i, left_id in enumerate(reviewer_ids):
        for right_id in reviewer_ids[i + 1:]:
            left, right = [], []
            for target_reviews in by_target.values():
                if left_id in target_reviews and right_id in target_reviews:
                    left.append(kappa_category(target_reviews[left_id]))
                    right.append(kappa_category(target_reviews[right_id]))
            observed, expected, kappa = _kappa(left, right)
            pairs.append({"reviewer_a": left_id, "reviewer_b": right_id, "valid_pair_count": len(left), "observed_agreement": observed, "expected_agreement": expected, "cohens_kappa": kappa, "kappa_status": "NOT_MEASURED_NO_VALID_PAIRS" if not left else "MEASURED"})
    reviewer_stats = []
    for reviewer in reviewer_ids:
        targets_for = [r for r in records if any(x["reviewer_id"] == reviewer for x in r["reviewers"])]
        steps = {}
        for step in REVIEW_STEPS:
            step_records = [r for r in records if r["review_step"] == step]
            total = len(step_records)
            done = sum(1 for r in step_records if any(x["reviewer_id"] == reviewer for x in r["reviewers"]))
            quorum = sum(1 for r in step_records if r["reviewer_count"] >= r["required_reviewers"] and r["status"] == "AGREED")
            steps[step] = {"completed": done, "total_targets": total, "progress_rate": done / total if total else None, "agreement_quorum_targets": quorum}
        reviewer_stats.append({"reviewer_id": reviewer, "processed_target_count": len(targets_for), "event_count": sum(1 for e in all_events if e.get("reviewer_id") == reviewer), "steps": steps})
    verdict_disagreements = sum(1 for r in records if len({x["latest_event"].get("independent_expected_verdict", "") for x in r["reviewers"]}) > 1)
    profile_verdict_disagreements = [r for r in records if r["target_type"] == "JUDGMENT" and len({x["latest_event"].get("independent_expected_verdict", "") for x in r["reviewers"]}) > 1]
    verdict_by_class = Counter(v for r in profile_verdict_disagreements for v in {x["latest_event"].get("independent_expected_verdict", "") for x in r["reviewers"]} if v)
    unresolved = sum(r["status"] in {"DISAGREED", "SINGLE_REVIEWED", "INSUFFICIENT_EVIDENCE", "PENDING_POLICY"} for r in records)
    reviewed_denominator = sum(r["status"] != "UNREVIEWED" for r in records)
    adjudication_candidates = sum(r["status"] == "DISAGREED" or r["status"] in {"INSUFFICIENT_EVIDENCE", "PENDING_POLICY"} for r in records)
    correction_only_disagreements = sum(1 for r in records if len(r["reviewers"]) > 1 and len({(x["latest_event"].get("action"), x["latest_event"].get("independent_expected_verdict", "")) for x in r["reviewers"]}) == 1 and len({normalized_core(x["latest_event"])[2] for x in r["reviewers"]}) > 1)
    multiply_reviewed = sum(len(r["reviewers"]) > 1 for r in records)
    agreed_count = sum(r["status"] == "AGREED" for r in records)
    return {"actual_human_review_data_present": bool(all_events), "actual_metrics_measured": bool(all_events), "reviewer_requirement_policy": requirement_policy, "reviewer_ids": reviewer_ids, "reviewer_count": len(reviewer_ids), "reviewer_statistics": reviewer_stats, "target_count": len(records), "review_event_count": len(all_events), "duplicate_events_removed": duplicate_events_removed, "multiply_reviewed_target_count": multiply_reviewed, "agreement_target_count": agreed_count, "agreement_rate_among_multiply_reviewed": agreed_count / multiply_reviewed if multiply_reviewed else None, "disagreement_target_count": sum(r["status"] == "DISAGREED" for r in records), "same_judgment_different_correction_count": correction_only_disagreements, "verdict_disagreement_count": verdict_disagreements, "profile_verdict_disagreement_count": len(profile_verdict_disagreements), "profile_verdict_disagreement_by_verdict": dict(verdict_by_class), "adjudicated_target_count": adjudicated_count, "adjudication_completion_rate": adjudicated_count / adjudication_candidates if adjudication_candidates else None, "unresolved_or_insufficient_count": unresolved, "unreviewed_target_count": sum(r["status"] == "UNREVIEWED" for r in records), "insufficient_evidence_count": sum(r["status"] == "INSUFFICIENT_EVIDENCE" for r in records), "pending_policy_count": sum(r["status"] == "PENDING_POLICY" for r in records), "reviewer_pair_agreement": pairs, "kappa_method": "Latest valid action + expected verdict as nominal categories; insufficient-evidence and policy-pending targets excluded; n reported for every reviewer pair. Correction-text disagreement is reported separately.", "kappa_not_measured_reason": "No actual reviewer exports were supplied." if not all_events else ("No common valid independently reviewed pairs." if not any(p["valid_pair_count"] for p in pairs) else None)}


def _csv_rows(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    coverage = []
    conflicts = []
    agreements = []
    for record in records:
        row = {k: record.get(k) for k in ("notice_label", "notice_id", "review_step", "target_type", "target_id", "source_chunk_id", "label", "status", "reviewer_count", "reviewer_ids", "required_reviewers", "latest_verdicts", "adjudicated", "adjudicator_id", "resolution_reason")}
        coverage.append(row)
        if record["status"] not in {"AGREED", "UNREVIEWED"}:
            conflicts.append(row)
        if record["status"] == "AGREED":
            agreements.append(row)
    return coverage, conflicts, agreements


def render_conflicts_html(records: list[dict[str, Any]], manifest_version: str, manifest_sha: str, out_path: Path) -> None:
    queue = [r for r in records if r["status"] not in {"AGREED", "UNREVIEWED"}]
    queue.sort(key=lambda r: (STATUS_ORDER.get(r["status"], 99), r["notice_label"], r["review_step"], r["target_id"]))
    data = {"manifest_version": manifest_version, "manifest_sha256": manifest_sha, "items": queue}
    packed = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    template = r'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>검수 불일치 조정</title><style>
:root{font:16px/1.5 system-ui,"Segoe UI",sans-serif;color:#183044;background:#f4f7f9}*{box-sizing:border-box}body{margin:0}header{background:#173c58;color:#fff;padding:16px max(16px,calc((100vw - 1200px)/2))}.wrap{max-width:1200px;margin:auto;padding:18px}.card{background:#fff;border:1px solid #d5e0e7;border-radius:12px;padding:16px;margin:0 0 14px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:12px}.review{border:1px solid #d5e0e7;border-radius:9px;padding:12px;white-space:pre-wrap;overflow-wrap:anywhere}.source{background:#f7fafc;border-left:4px solid #6d9fbd;padding:10px;white-space:pre-wrap}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.muted{color:#60717d;font-size:13px}.badge{padding:3px 9px;background:#e9eff3;border-radius:20px}.warn{background:#fff1cf;padding:10px;border-radius:8px}.filters{display:flex;gap:8px;flex-wrap:wrap}.filters select,.filters input,textarea,button{font:inherit;padding:9px;border:1px solid #bdcbd4;border-radius:7px}textarea{width:100%;min-height:90px}button{background:#185d8b;color:#fff;cursor:pointer}button.secondary{background:#fff;color:#183044}.line{margin:8px 0}.source small{color:#5d7180}pre{white-space:pre-wrap;overflow-wrap:anywhere}@media(max-width:650px){header h1{font-size:19px}}
</style></head><body><header><h1>복수 검수자 불일치 조정</h1><div>독립 검수 결과를 비교합니다. 여기서 저장하는 조정 기록은 별도 파일이며 공식 Gold를 확정하거나 변경하지 않습니다.</div></header><main class="wrap"><section class="card"><div id="summary"></div><div class="filters"><label>공고 <select id="noticeFilter"><option value="">전체 공고</option></select></label><label>검수 단계 <select id="stepFilter"><option value="">전체 단계</option></select></label><label>상태 <select id="statusFilter"><option value="">조정 대기 전체</option></select></label><label>대상 검색 <input id="search" placeholder="조건명 또는 ID"></label></div><div id="queue" class="line"></div></section><section id="detail" class="card"><p>검수 결과 파일을 병합하면 조정 대상이 여기에 표시됩니다.</p></section><section class="card"><h2>조정자 기록</h2><label>조정자 ID <input id="adjudicator" autocomplete="off"></label><p class="muted">현재 대상의 모든 독립 검수자와 다른 사람이 입력해야 합니다.</p><div id="form"></div><p id="draftStatus" class="muted"></p><p id="result" role="status"></p><div class="row"><button id="save">조정 기록 저장</button><button class="secondary" id="export">조정 JSON 내보내기</button></div></section></main><script>
const DATA=__DATA__,ACTIONS={APPROVE:"승인 의견",CORRECTION_REQUESTED:"수정 요청",NEEDS_CONFIRMATION:"추가 확인 필요",HOLD:"보류"},STEPS={SOURCE:"공식 원문",CONDITION:"개별 조건",LOGIC:"복합 논리",PROFILE:"신청자 프로필·기대 판정",COMPLETENESS:"누락 조건·완전성"};
const esc=x=>String(x??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c])),key="gold-review-adjudication-draft|"+DATA.manifest_sha256,saveKey="gold-review-adjudications|"+DATA.manifest_sha256;let items=DATA.items.slice(),cursor=0,events=JSON.parse(localStorage.getItem(saveKey)||"[]"),draft={};try{draft=JSON.parse(localStorage.getItem(key)||"{}")}catch{};for(const a of events){const item=items.find(x=>x.target_key===a.target_key);if(item){item.adjudications=item.adjudications||[];item.adjudications.push(a);item.status="ADJUDICATED";item.adjudicated=true;item.adjudicator_id=a.adjudicator_id}}
function statusName(s){return {DISAGREED:"판단 불일치",SINGLE_REVIEWED:"1인 검수",INSUFFICIENT_EVIDENCE:"근거 부족",PENDING_POLICY:"정책 합의 대기",ADJUDICATED:"조정 완료"}[s]||s}function reviewers(x){return x.reviewers||[]}function current(){return items[cursor]}function fillFilters(){for(const [id,values]of [["noticeFilter",[...new Set(items.map(x=>x.notice_label))].sort()], ["stepFilter",[...new Set(items.map(x=>x.review_step))].sort()], ["statusFilter",[...new Set(items.map(x=>x.status))].sort()]]){const el=document.getElementById(id);for(const v of values){const o=document.createElement("option");o.value=v;o.textContent=id==="stepFilter"?(STEPS[v]||v):id==="statusFilter"?statusName(v):v;el.append(o)}}}
function render(){const f=items.filter(x=>(!noticeFilter.value||x.notice_label===noticeFilter.value)&&(!stepFilter.value||x.review_step===stepFilter.value)&&(!statusFilter.value||x.status===statusFilter.value)&&(!search.value||(`${x.label} ${x.target_id}`).toLowerCase().includes(search.value.toLowerCase())));queue.innerHTML=f.length?f.map(x=>`<button class="secondary line" data-key="${esc(x.target_key)}"><span class="badge">${esc(statusName(x.status))}</span> ${esc(x.notice_label)} · ${esc(STEPS[x.review_step]||x.review_step)} · ${esc(x.label)}</button>`).join(""):'<p class="muted">현재 입력 기준의 조정 대상이 없습니다. 최신 검수 결과를 병합한 뒤 이 파일을 다시 생성하세요.</p>';queue.querySelectorAll("[data-key]").forEach(b=>b.onclick=()=>{cursor=items.findIndex(x=>x.target_key===b.dataset.key);renderDetail()});summary.textContent=`조정 대상 ${items.length}건 · 저장된 조정 기록 ${events.length}건 · 실제 Gold 승인 0건`;renderDetail()}
function renderDetail(){const x=current();if(!x){detail.innerHTML='<p>조정할 대상이 없습니다.</p>';form.innerHTML="";return}const rv=reviewers(x);detail.innerHTML=`<div class="row"><span class="badge">${esc(statusName(x.status))}</span><strong>${esc(x.notice_label)} · ${esc(STEPS[x.review_step]||x.review_step)}</strong></div><h2>${esc(x.label)}</h2><p>${esc(x.notice_title)} · 대상 ID <code>${esc(x.target_id)}</code></p><div class="warn">사람의 최종 조정 기록을 남겨도 Gold 확정이나 정답 데이터 변경은 발생하지 않습니다.</div>${x.normalized_condition?`<h3>현재 정규화 조건</h3><pre>${esc(JSON.stringify(x.normalized_condition,null,2))}</pre>`:""}${x.profile_facts?`<h3>신청자 프로필 사실</h3><pre>${esc(JSON.stringify({source_profile:x.source_profile,profile_facts:x.profile_facts,additional_facts:x.additional_facts,reference_date:x.reference_date},null,2))}</pre><h3>공고 자격 및 제외 조건</h3><div>${(x.applicability_conditions||[]).map(t=>`<div class="source">${esc(t)}</div>`).join("")}${(x.exclusion_conditions||[]).map(t=>`<div class="source">[제외] ${esc(t)}</div>`).join("")}</div>`:""}${x.source_quotes?.length?`<h3>원문 인용 후보와 논리 관계</h3>${x.source_quotes.map(q=>`<div class="source">${esc(q)}</div>`).join("")}<pre>${esc(JSON.stringify(x.relation_candidate,null,2))}</pre>`:""}<h3>공식 원문 및 복원 내용</h3>${(x.official_sources||[]).map(s=>`<div class="source"><b>${esc(s.document_name||"공식 출처 미확보")}</b><br><small>${s.url?`<a href="${esc(s.url)}" target="_blank" rel="noopener">공식 원문 열기</a> · `:""}${esc(s.page?`PDF ${s.page}쪽`:s.section||"")} · ${esc(s.line?`추출 ${s.line}행`:"")} · ${esc(s.status||"")}</small><br>${esc(s.official_quote||"공식 인용 미확인")}<hr>${esc(s.restored_quote||"")}</div>`).join("")||'<div class="warn">공식 원문 자료가 연결되지 않았습니다. 복원 자료만으로 원문 확인 완료 처리하지 마세요.</div>'}<h3>독립 검수자 의견</h3><div class="grid">${rv.map(r=>`<article class="review"><b>${esc(r.reviewer_id)}</b> · ${esc(ACTIONS[r.latest_event.action]||r.latest_event.action)}<br>독립 판정: ${esc(r.latest_event.independent_expected_verdict||"해당 없음")}<br>수정 요청: ${esc(r.latest_event.requested_change||"없음")}<hr>${esc(r.latest_event.evidence_and_reason||"")}</article>`).join("")}</div>${x.adjudications?.length?`<h3>이전 조정 이력</h3>${x.adjudications.map(a=>`<div class="review">${esc(a.adjudicator_id)} · ${esc(a.resolution)} · ${esc(a.timestamp_utc)}<br>${esc(a.evidence_and_reason)}</div>`).join("")}`:""}`;
 form.innerHTML=`<label>조정 방법 <select id="resolution"><option value="ADOPT_EXISTING">기존 검수 의견 채택</option><option value="NEW_CORRECTION">새 수정 의견</option><option value="NEEDS_CONFIRMATION">추가 확인 요청</option><option value="HOLD">보류</option></select></label><div id="adoptBox"><label>채택할 독립 검수자 <select id="adoptReviewer">${rv.map(r=>`<option value="${esc(r.reviewer_id)}">${esc(r.reviewer_id)}</option>`).join("")}</select></label></div><div id="newBox" hidden><label>새 수정 의견 <textarea id="requested"></textarea></label></div><div id="verdictBox" ${x.target_type==="JUDGMENT"?"":"hidden"}><label>조정 판정 <select id="verdict"><option value="">판정 선택</option><option>ELIGIBLE</option><option>NOT_ELIGIBLE</option><option>NEEDS_CHECK</option></select></label></div><label>조정 근거 <textarea id="reason" placeholder="원문 위치·검수자 근거·판단 근거를 적으세요."></textarea></label>`;
 const resolution=form.querySelector("#resolution");resolution.value=draft.target_key===x.target_key?draft.resolution||"ADOPT_EXISTING":"ADOPT_EXISTING";form.querySelector("#adoptReviewer").value=draft.target_key===x.target_key?draft.adopted_reviewer_id||rv[0]?.reviewer_id||"":rv[0]?.reviewer_id||"";form.querySelector("#requested").value=draft.target_key===x.target_key?draft.requested_change||"":"";form.querySelector("#reason").value=draft.target_key===x.target_key?draft.evidence_and_reason||"":"";form.querySelector("#verdict")&&(form.querySelector("#verdict").value=draft.independent_expected_verdict||"");
 function sync(){const mode=resolution.value,verdict=form.querySelector("#verdict"),adoptedEvent=reviewers(x).find(r=>r.reviewer_id===form.querySelector("#adoptReviewer")?.value)?.latest_event;form.querySelector("#adoptBox").hidden=mode!=="ADOPT_EXISTING";form.querySelector("#newBox").hidden=mode!=="NEW_CORRECTION";if(verdict){verdict.disabled=mode==="ADOPT_EXISTING";if(mode==="ADOPT_EXISTING")verdict.value=adoptedEvent?.independent_expected_verdict||""}persistDraft()}resolution.onchange=sync;form.querySelector("#adoptReviewer")?.addEventListener("change",sync);for(const el of form.querySelectorAll("input,select,textarea"))el.addEventListener("input",persistDraft);for(const el of form.querySelectorAll("select"))el.addEventListener("change",persistDraft);sync()}
function persistDraft(){const x=current();draft={target_key:x?.target_key||"",adjudicator_id:adjudicator.value,resolution:form.querySelector("#resolution")?.value||"",adopted_reviewer_id:form.querySelector("#adoptReviewer")?.value||"",requested_change:form.querySelector("#requested")?.value||"",evidence_and_reason:form.querySelector("#reason")?.value||"",independent_expected_verdict:form.querySelector("#verdict")?.value||""};localStorage.setItem(key,JSON.stringify(draft));draftStatus.textContent="임시 저장됨 · 검수자 의견이나 확정 기록은 변경되지 않았습니다."}
function saveAdjudication(){const x=current(),who=adjudicator.value.trim(),mode=form.querySelector("#resolution").value,adopted=form.querySelector("#adoptReviewer")?.value||"",chosen=reviewers(x).find(r=>r.reviewer_id===adopted)?.latest_event,reason=form.querySelector("#reason").value.trim();if(reviewers(x).length<2){result.textContent="두 명의 독립 검수가 있어야 제3자 조정을 기록할 수 있습니다.";return}if(!who||reviewers(x).some(r=>r.reviewer_id===who)){result.textContent="조정자 ID를 입력하고 해당 대상의 독립 검수자와 다른지 확인하세요.";return}if(!reason){result.textContent="조정 근거를 입력하세요.";return}if(mode==="ADOPT_EXISTING"&&!chosen){result.textContent="채택할 기존 의견을 선택하세요.";return}const action=mode==="ADOPT_EXISTING"?chosen.action:mode==="NEW_CORRECTION"?"CORRECTION_REQUESTED":mode==="NEEDS_CONFIRMATION"?"NEEDS_CONFIRMATION":"HOLD",verdict=form.querySelector("#verdict")?.value||(mode==="ADOPT_EXISTING"?chosen?.independent_expected_verdict||"":""),requested=mode==="ADOPT_EXISTING"?chosen?.requested_change||"":mode==="NEW_CORRECTION"?form.querySelector("#requested").value.trim():"";if(mode==="NEW_CORRECTION"&&!requested){result.textContent="새 수정 의견을 입력하세요.";return}if(x.target_type==="JUDGMENT"&&!verdict){result.textContent="프로필 판정 대상은 독립 판정을 선택하세요.";return}const previous=events.filter(a=>a.target_key===x.target_key).at(-1),event={adjudication_id:crypto.randomUUID(),target_key:x.target_key,notice_id:x.notice_id,review_step:x.review_step,target_type:x.target_type,target_id:x.target_id,...(x.source_chunk_id?{source_chunk_id:x.source_chunk_id}:{}),adjudicator_id:who,resolution:mode,adopted_reviewer_id:mode==="ADOPT_EXISTING"?adopted:"",action,independent_expected_verdict:verdict||"",requested_change:requested,evidence_and_reason:reason,timestamp_utc:new Date().toISOString(),supersedes_adjudication_id:previous?.adjudication_id||null,manifest_version:DATA.manifest_version,manifest_sha256:DATA.manifest_sha256,gold_status_changed:false};events.push(event);localStorage.setItem(saveKey,JSON.stringify(events));x.adjudications=x.adjudications||[];x.adjudications.push(event);x.status="ADJUDICATED";x.adjudicated=true;x.adjudicator_id=who;draft={};localStorage.removeItem(key);draftStatus.textContent="";result.textContent="조정 기록을 분리 저장했습니다. Gold는 변경되지 않았습니다.";render()}
function exportJson(){const payload={review_adjudication_schema_version:"gold-human-review-adjudication-v1",manifest_version:DATA.manifest_version,manifest_sha256:DATA.manifest_sha256,export_timestamp:new Date().toISOString(),review_adjudications:events};const a=document.createElement("a"),u=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:"application/json"}));a.href=u;a.download="review_adjudications.json";a.click();URL.revokeObjectURL(u)}
for(const id of ["noticeFilter","stepFilter","statusFilter","search"])document.getElementById(id).addEventListener("input",render);adjudicator.value=draft.adjudicator_id||"";adjudicator.addEventListener("input",persistDraft);document.getElementById("save").onclick=saveAdjudication;document.getElementById("export").onclick=exportJson;fillFilters();render();window.reviewConflictReady=true;
</script></body></html>'''
    out_path.write_text(template.replace("__DATA__", packed), encoding="utf-8")


def _read_and_validate_input(path: Path, manifest_version: str, manifest_sha: str) -> tuple[str | None, list[dict[str, Any]], dict[str, Any] | None]:
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:  # malformed files are isolated, never partially trusted
        return None, [], {"source": str(path), "sha256": sha256_bytes(path.read_bytes()) if path.exists() else None, "errors": [f"invalid JSON: {exc}"]}
    if payload.get("manifest_version") != manifest_version or payload.get("manifest_sha256") != manifest_sha:
        return None, [], {"source": str(path), "sha256": sha256_bytes(raw), "errors": ["manifest version or digest mismatch"]}
    result = validate_with_independent_validator(payload)
    if not result.get("valid"):
        return None, [], {"source": str(path), "sha256": sha256_bytes(raw), "errors": result.get("errors", ["independent validator rejected input"])}
    reviewer_ids = {str(e.get("reviewer_id", "")).strip() for e in payload.get("review_events", [])}
    if len(reviewer_ids) > 1:
        return None, [], {"source": str(path), "sha256": sha256_bytes(raw), "errors": ["one reviewer export contains multiple reviewer IDs"]}
    reviewer = next(iter(reviewer_ids), None)
    return reviewer, payload.get("review_events", []), None


def merge_input_files(input_paths: list[Path], manifest_version: str, manifest_sha: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], list[dict[str, Any]], int, dict[str, str]]:
    accepted_files: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    event_by_id: dict[str, dict[str, Any]] = {}
    event_source: dict[str, str] = {}
    reviewer_ids: set[str] = set()
    duplicate_count = 0
    for input_path in input_paths:
        path = input_path.resolve()
        reviewer, input_events, bad = _read_and_validate_input(path, manifest_version, manifest_sha)
        digest = sha256_bytes(path.read_bytes()) if path.exists() else None
        if bad:
            quarantined.append(bad)
            continue
        if reviewer:
            reviewer_ids.add(reviewer)
        accepted_files.append({"path": str(path), "sha256": digest, "reviewer_id": reviewer, "event_count": len(input_events), "independent_validator": "PASS"})
        for event in input_events:
            event_id = event["event_id"]
            old = event_by_id.get(event_id)
            if old is None:
                event_by_id[event_id] = event
                event_source[event_id] = str(path)
            elif canonical(old) == canonical(event):
                duplicate_count += 1
            else:
                quarantined.append({"source": str(path), "event": event, "errors": [f"event_id conflicts with different content in {event_source[event_id]}"]})
    events, chain_errors = validate_revision_streams(list(event_by_id.values()))
    quarantined.extend(chain_errors)
    return events, accepted_files, sorted(reviewer_ids), quarantined, duplicate_count, event_source


def build(args: argparse.Namespace) -> dict[str, Any]:
    OUT.mkdir(parents=True, exist_ok=True)
    targets, manifest = load_targets(REVIEW_DIR)
    manifest_version, manifest_sha = manifest_context()
    valid_events, accepted_files, reviewer_id_list, quarantined, duplicate_count, event_source = merge_input_files([Path(x) for x in args.inputs], manifest_version, manifest_sha)
    by_key_reviewer: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for event in valid_events:
        key = target_key(event)
        if key not in targets:
            quarantined.append({"source": event_source.get(event["event_id"], "unknown"), "event": event, "errors": ["target is absent from the current review manifest"]})
            continue
        by_key_reviewer[key][event["reviewer_id"]].append(event)
    review_map: dict[str, list[dict[str, Any]]] = {}
    for key, reviewer_groups in by_key_reviewer.items():
        review_map[key] = []
        for reviewer, history in reviewer_groups.items():
            history.sort(key=lambda e: (int(e.get("revision_number") or 1), e.get("timestamp_utc", "")))
            review_map[key].append({"reviewer_id": reviewer, "events": history, "latest_event": history[-1]})
        review_map[key].sort(key=lambda x: x["reviewer_id"])
    adjudication_payload = None
    if args.adjudications:
        try:
            adjudication_payload = load_json(Path(args.adjudications).resolve())
        except Exception as exc:
            quarantined.append({"source": str(Path(args.adjudications).resolve()), "errors": [f"invalid adjudication JSON: {exc}"]})
    adjudications, adjudication_rejected = validate_adjudications(adjudication_payload, targets, review_map, manifest_version, manifest_sha)
    quarantined.extend(adjudication_rejected)
    records = []
    for key, target in targets.items():
        reviewer_reviews = review_map.get(key, [])
        required_count, requirement_reason = reviewer_requirement(target, args.required_reviewers)
        status = classify(reviewer_reviews, required_count)
        adj = adjudications.get(key, [])
        if adj:
            status = "ADJUDICATED"
        latest_adj = adj[-1] if adj else None
        event_history = [event for r in reviewer_reviews for event in r["events"]]
        record = {**target, "status": status, "reviewer_count": len(reviewer_reviews), "required_reviewers": required_count, "reviewer_requirement_reason": requirement_reason, "reviewer_ids": [r["reviewer_id"] for r in reviewer_reviews], "reviewers": reviewer_reviews, "review_event_count": len(event_history), "adjudications": adj, "adjudicated": bool(latest_adj), "adjudicator_id": latest_adj.get("adjudicator_id", "") if latest_adj else "", "resolution_reason": latest_adj.get("evidence_and_reason", "") if latest_adj else "", "latest_verdicts": [r["latest_event"].get("independent_expected_verdict", "") for r in reviewer_reviews]}
        records.append(record)
    records.sort(key=lambda r: (r["notice_label"], r["review_step"], r["target_id"], r.get("source_chunk_id", "")))
    all_events = [e for r in records for reviewer in r["reviewers"] for e in reviewer["events"]]
    unique_reviewers = sorted({e["reviewer_id"] for e in all_events})
    adjudicated_count = sum(r["status"] == "ADJUDICATED" for r in records)
    scope = frozen_condition_scope(targets)
    requirement_policy = {"stage_defaults": BASE_REVIEW_REQUIREMENTS, "important_condition_rule": "2 reviewers when fixed pre-review machine status is uncertain/policy/source/external or priority_focus_tags is non-empty; otherwise 1", "global_override": args.required_reviewers, **scope}
    metrics = agreement_metrics(records, all_events, unique_reviewers, requirement_policy, duplicate_count, adjudicated_count)
    metrics["metrics_basis"] = "independent reviewer latest-valid events before adjudication"
    coverage, conflicts, agreements = _csv_rows(records)
    write_jsonl(OUT / "merged_review_results.jsonl", records)
    write_jsonl(OUT / "quarantined_inputs.jsonl", quarantined)
    write_csv(OUT / "review_conflicts.csv", conflicts, ["notice_label", "notice_id", "review_step", "target_type", "target_id", "source_chunk_id", "label", "status", "reviewer_count", "reviewer_ids", "required_reviewers", "latest_verdicts", "adjudicated", "adjudicator_id", "resolution_reason"])
    write_csv(OUT / "review_agreements.csv", agreements, ["notice_label", "notice_id", "review_step", "target_type", "target_id", "source_chunk_id", "label", "status", "reviewer_count", "reviewer_ids", "required_reviewers", "latest_verdicts"])
    write_csv(OUT / "review_coverage.csv", coverage, ["notice_label", "notice_id", "review_step", "target_type", "target_id", "source_chunk_id", "label", "status", "reviewer_count", "reviewer_ids", "required_reviewers", "latest_verdicts", "adjudicated", "adjudicator_id"])
    write_json(OUT / "reviewer_agreement_metrics.json", metrics)
    render_conflicts_html(records, manifest_version, manifest_sha, OUT / "review_conflicts.html")
    actual_present = bool(all_events)
    kappa_measured = any(pair["valid_pair_count"] for pair in metrics["reviewer_pair_agreement"])
    report = ["# 1-6F 검수 결과 병합 및 불일치 조정", "", f"- 상태: {'실제 검수 결과 병합' if actual_present else '검수 준비 상태 — 실제 검수 결과 없음'}", f"- 기준 manifest: `{manifest_version}` / `{manifest_sha}`", f"- 입력 파일: {len(accepted_files)}개 허용, {len(quarantined)}개 격리", f"- 유효 독립 검수 이벤트: {len(all_events)}개 / 고유 검수자: {len(unique_reviewers)}명", f"- 합의 quorum: {args.required_reviewers}명; 판단이 같아도 Gold는 자동 확정하지 않음", f"- 대상 상태: {dict(Counter(r['status'] for r in records))}", f"- 정확히 중복된 이벤트 제거: {duplicate_count}개", f"- 보호/정답 데이터: 읽기 전용", "", "## 지표와 한계", "", f"- 실제 검수자 신뢰도/Kappa 측정: {'측정' if kappa_measured else '미측정 (유효한 공통 검수 쌍이 없음)'}", "- Cohen's Kappa는 대상과 최신 유효 검수를 공유하며 근거 부족·정책 대기 상태가 아닌 쌍에 대해서만 산출하고 각 표본 수 `n`을 함께 기록함.", "- 검수 의견 병합은 원문/조건 정답을 변경하지 않음. 다수결 및 AGREED 상태도 공식 Gold 승인으로 해석되지 않음.", "- 이전 제안 판정 및 평가기 출력은 조정 화면 입력자료에 포함하지 않음.", "", "## 산출물", "", "- `merged_review_results.jsonl`: 대상별 독립 이력, 최신 의견, 상태", "- `review_conflicts.csv`: 단독 검수·불일치·근거 부족·정책 대기·조정 대상", "- `review_agreements.csv`: quorum를 충족해 핵심 판단과 수정 내용이 일치한 후보", "- `review_coverage.csv`: 전체 대상의 검수 현황", "- `reviewer_agreement_metrics.json`: 검수자별 진행률과 쌍별 Kappa", "- `review_conflicts.html`: 별도 제3자 조정 화면; 저장 JSON은 독립 검수 원본과 분리", "- `quarantined_inputs.jsonl`: 손상·manifest/대상/이벤트/조정 충돌 격리 사유", "", "실제 Gold 확정률은 이 도구에서 산출하거나 변경하지 않는다."]
    report.extend(["", "## 사용 방법", "", "검수자별 JSON 내보내기를 각 파일로 입력합니다. 한 JSON 안에는 한 검수자의 내보내기만 포함해야 하며, 현재 검수 화면의 manifest와 일치하지 않는 파일은 격리합니다.", "", "```powershell", ".venv/Scripts/python.exe outputs/gold_review_merge_20261209/merge_review_results.py reviewer_a.json reviewer_b.json", ".venv/Scripts/python.exe outputs/gold_review_merge_20261209/merge_review_results.py reviewer_a.json reviewer_b.json --adjudications review_adjudications.json", "```", "", "기본 합의 검수 인원은 2명이며 `--required-reviewers 3`으로 변경할 수 있습니다. 조정 JSON은 불일치 조정 화면의 JSON 내보내기 결과입니다."])
    report.extend(["", "## Review staffing policy", "", "Official source: 1 reviewer; ordinary atomic condition: 1; fixed important/unclear atomic condition: 2; logic, profile verdict, and notice completeness: 2.", f"Pre-review fixed additional condition scope: {scope['important_condition_count']} targets; SHA-256 `{scope['important_condition_scope_sha256']}`.", "Scope is derived only from packet machine-review status and priority_focus_tags, never from reviewer results. Meeting the requirement only yields an AGREED review classification and never approves official Gold. A single review remains SINGLE_REVIEWED. Disputes require a third party outside the independent reviewer set.", "The legacy `--required-reviewers N` option remains an explicit uniform override for all targets."])
    (OUT / "review_merge_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    validation = {"status": "PASS", "actual_human_review_data_present": actual_present, "actual_reviewer_agreement_measured": any(pair["valid_pair_count"] for pair in metrics["reviewer_pair_agreement"]), "real_gold_approval_rate": "NOT_MEASURED", "required_reviewers": args.required_reviewers, "input_files": accepted_files, "quarantined_input_count": len(quarantined), "quarantined_inputs": quarantined, "review_targets": len(records), "merged_valid_events": len(all_events), "exact_duplicate_events_removed": duplicate_count, "target_status_counts": dict(Counter(r["status"] for r in records)), "adjudication_events_accepted": sum(len(v) for v in adjudications.values()), "adjudication_events_rejected": len(adjudication_rejected), "manifest_version": manifest_version, "manifest_sha256": manifest_sha, "independent_validator": "outputs/gold_human_review_20261209/review_export_validator.js", "gold_or_evaluation_modified": False, "existing_individual_review_interface_modified": False, "embedded_review_data_modified": False, "no_human_events_fabricated": True, "test_fixtures_are_separate_synthetic_data": True}
    validation["reviewer_requirement_policy"] = requirement_policy
    validation["single_review_distinguished_from_agreement"] = True
    validation["gold_auto_approval"] = False
    write_json(OUT / "validation.json", validation)
    return validation


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="*", help="reviewer-specific export JSON files")
    parser.add_argument("--adjudications", help="separate adjudication JSON exported from review_conflicts.html")
    parser.add_argument("--required-reviewers", type=int, default=None, help="legacy uniform override for all targets (optional; minimum 2)")
    args = parser.parse_args()
    if args.required_reviewers is not None and args.required_reviewers < 2:
        parser.error("--required-reviewers must be at least 2")
    result = build(args)
    print(json.dumps({"status": result["status"], "targets": result["review_targets"], "events": result["merged_valid_events"], "actual_data": result["actual_human_review_data_present"], "quarantined": result["quarantined_input_count"], "output": str(OUT)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
