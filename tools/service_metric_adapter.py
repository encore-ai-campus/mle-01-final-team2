"""Convert actual eligibility service responses into Metric Contract v2 cases.

References are supplied independently by the caller and are never inferred from
the service prediction. This adapter is for synthetic/development execution;
official evaluation remains subject to evaluate_metric_contract's input guard.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_STATUS = {"SATISFIED": "PASS", "UNSATISFIED": "FAIL", "UNKNOWN": "UNKNOWN"}


def _dump(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError("service response must be a mapping or Pydantic model")


def service_response_case(*, run_id: str, case_id: str, notice_id: str,
                          track_id: str | None, profile_id: str,
                          response: Any | None,
                          reference_verdict: str | None = None,
                          reference_reason_codes: list[str] | None = None,
                          reference_conditions: list[dict] | None = None,
                          relevance: dict[str, int | None] | None = None,
                          reference_citation_ids: list[str] | None = None,
                          reference_citation_status: str = "UNAVAILABLE",
                          retrieval_status: str = "SUCCESS",
                          retrieved_ids: list[str] | None = None,
                          known_citation_ids: list[str] | None = None,
                          execution_error: str | None = None,
                          trace_events: list[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Build one case. `None` references mean unlabelled, never a prediction copy."""
    if not all(isinstance(v, str) and v for v in (run_id, case_id, notice_id, profile_id)):
        raise ValueError("run_id, case_id, notice_id and profile_id are required")
    if reference_verdict is not None and reference_verdict not in {
        "ELIGIBLE", "NOT_ELIGIBLE", "HOLD", "UNKNOWN", "NEEDS_CHECK"
    }:
        raise ValueError("invalid reference_verdict")
    if execution_error is None and response is None:
        raise ValueError("response is required unless execution_error is supplied")
    response_dict = _dump(response) if response is not None else {}
    rows = response_dict.get("results") or []
    selected = next((row for row in rows if row.get("notice_id") == notice_id), None)
    if response is not None and selected is None:
        execution_error = execution_error or "NOTICE_RESULT_MISSING"
    actual_conditions = []
    eligibility_citations = []
    qa_citations = []
    actual_reasons = []
    actual_verdict = None
    hold_reasons: list[str] = []
    unknown_reasons: list[str] = []
    if selected is not None:
        actual_verdict = selected.get("verdict")
        actual_reasons = list(selected.get("reasons") or [])
        for row in selected.get("conditions") or []:
            status = _STATUS.get(row.get("status"))
            if status is None:
                raise ValueError(f"unmapped service condition status: {row.get('status')!r}")
            condition = {"condition_id": row["cond_id"], "status": status,
                         "attribute_type": row.get("attribute") or "UNSPECIFIED",
                         "notice_id": notice_id, "profile_id": profile_id,
                         "reason": row.get("reason"), "evidence": row.get("evidence"),
                         "path": row.get("path")}
            if track_id is not None:
                condition["track_id"] = track_id
            actual_conditions.append(condition)
            if status == "UNKNOWN":
                unknown_reasons.append(row.get("reason") or "UNKNOWN_CONDITION")
        for excerpt in selected.get("unparsed_text") or []:
            cid = excerpt.get("chunk_id")
            if cid:
                eligibility_citations.append(cid)
        if actual_verdict in {"NEEDS_CHECK", "UNKNOWN"}:
            hold_reasons.extend(actual_reasons or ["NEEDS_CHECK"])
    retrieval_events = []
    graph_paths = []
    graph_results = []
    agent_events = []
    agent_done = []
    llm_metrics = []
    definition_events = []
    requirement_events = []
    banners = []
    answer_tokens = []
    trace_retrieval_modes = []
    for event in trace_events or []:
        kind = event.get("type")
        agent = event.get("agent")
        if kind == "retrieval":
            mode = event.get("mode")
            if mode:
                trace_retrieval_modes.append({"agent": agent, "mode": mode})
            chunks = []
            for rank, chunk in enumerate(event.get("chunks") or [], 1):
                if not isinstance(chunk, Mapping) or not chunk.get("chunk_id"):
                    continue
                chunks.append({key: chunk.get(key) for key in
                               ("chunk_id", "notice_id", "rank_bm25", "rank_dense", "dense", "score", "text")
                               if chunk.get(key) is not None} | {"rank": rank})
            notice_ids = [{"id": nid, "rank": rank} for rank, nid in
                          enumerate(event.get("notice_ids") or [], 1) if isinstance(nid, str) and nid]
            retrieval_events.append({"agent": agent, "mode": mode, "query": event.get("query"),
                                     "elapsed_ms": event.get("elapsed_ms"), "chunks": chunks,
                                     "notice_result_ids": notice_ids, "count": event.get("count"),
                                     "error": event.get("error")})
        elif kind == "citation":
            ids = event.get("chunk_ids") or []
            if agent == "notice_qa":
                qa_citations.extend(cid for cid in ids if isinstance(cid, str) and cid)
            elif agent in {"eligibility", "graph"}:
                eligibility_citations.extend(cid for cid in ids if isinstance(cid, str) and cid)
        elif kind == "path":
            graph_paths.append({key: event[key] for key in
                                ("notice_id", "cond_id", "source", "target", "reached", "nodes", "rels",
                                 "edge_evidence", "evidence_status")
                                if key in event})
        elif kind == "graph_rows":
            rows = []
            for row in event.get("rows") or []:
                if isinstance(row, Mapping):
                    rows.append({key: row[key] for key in ("notice_id", "title", "deadline", "text") if key in row})
            graph_results.append({"total": event.get("total"), "relations": list(event.get("relations") or []),
                                  "rows": rows})
        elif kind == "definition":
            definition_events.append({key: event[key] for key in
                                      ("notice_id", "cond_id", "term", "concept", "law", "article_no",
                                       "article_title", "law_url", "needs_review", "broken") if key in event})
        elif kind == "requirement":
            requirement_events.append({key: event[key] for key in
                                       ("notice_id", "cond_id", "attribute", "status", "strength", "reason",
                                        "evidence", "flags") if key in event})
        elif kind == "banner":
            banners.append({key: event[key] for key in ("code", "notice_ids", "text") if key in event})
        elif kind == "agent":
            agent_events.append({key: event[key] for key in
                                 ("name", "requested_agent", "runner", "fallback", "fallback_reason",
                                  "graph_query_executed", "status", "step", "outcome", "reason_code") if key in event})
        elif kind == "error":
            execution_error = execution_error or str(event.get("code") or "TRACE_ERROR")
        elif kind == "done":
            for key, expected in (("run_id", run_id), ("case_id", case_id)):
                if event.get(key) not in (None, "", expected):
                    raise ValueError(f"trace {key} mismatch")
            if event.get("outcome") == "failed":
                execution_error = execution_error or str(event.get("reason_code") or "TRACE_FAILED")
            agent_done.append({key: event[key] for key in
                               ("outcome", "reason_code", "agents", "plan", "route_method", "runs", "failures", "timing",
                                "run_id", "case_id")
                               if key in event})
            if isinstance(event.get("llm_metrics"), Mapping):
                metric = dict(event["llm_metrics"])
                for key, expected in (("run_id", run_id), ("case_id", case_id)):
                    if metric.get(key) not in (None, "", expected):
                        raise ValueError(f"llm_metrics {key} mismatch")
                metric["run_id"] = metric.get("run_id") or run_id
                metric["case_id"] = metric.get("case_id") or case_id
                llm_metrics.append(metric)
        elif kind == "token" and event.get("text"):
            answer_tokens.append(str(event["text"]))
    retrieval_failed = any(event.get("mode") == "error" for event in retrieval_events)
    status = "FAILED" if execution_error or retrieval_failed else retrieval_status
    actual_citations = list(dict.fromkeys([*eligibility_citations, *qa_citations]))
    if retrieved_ids is None and len(retrieval_events) == 1:
        sole = retrieval_events[0]
        if sole["chunks"]:
            retrieved_ids = [item["chunk_id"] for item in sole["chunks"]]
        elif sole["notice_result_ids"]:
            retrieved_ids = [item["id"] for item in sole["notice_result_ids"]]
    elif retrieved_ids is None:
        retrieved_ids = []
    return {
        "case_id": case_id, "run_id": run_id, "notice_id": notice_id,
        "track_id": track_id, "profile_id": profile_id,
        "reference_verdict": reference_verdict,
        "actual_verdict": actual_verdict,
        "reference_reason_codes": reference_reason_codes,
        "actual_reason_codes": actual_reasons,
        "reference_conditions": reference_conditions,
        "actual_conditions": actual_conditions,
        "condition_search_status": "FAILED" if execution_error else "COMPLETED",
        "search_result_ids": [{"id": value, "rank": rank}
                              for rank, value in enumerate(retrieved_ids or [], 1)],
        "relevance": relevance,
        "retrieval_status": status,
        "reference_citation_ids": reference_citation_ids,
        "reference_citation_status": reference_citation_status,
        "actual_citation_ids": actual_citations,
        "qa_citation_ids": list(dict.fromkeys(qa_citations)),
        "eligibility_citation_ids": list(dict.fromkeys(eligibility_citations)),
        "known_citation_ids": known_citation_ids or [],
        "retrieval_modes": trace_retrieval_modes,
        "retrieval_events": retrieval_events,
        "graph_paths": graph_paths,
        "graph_results": graph_results,
        "definition_events": definition_events,
        "requirement_events": requirement_events,
        "agent_events": agent_events,
        "agent_done": agent_done,
        "llm_metrics": llm_metrics[-1] if llm_metrics else None,
        "banners": banners,
        "answer_text": "".join(answer_tokens) if answer_tokens else None,
        "hold_reasons": hold_reasons, "unknown_reasons": unknown_reasons,
        "evaluation_status": "UNLABELLED" if reference_verdict is None else "SCORABLE",
        "execution_status": "FAILED" if execution_error else "COMPLETED",
        "execution_error": execution_error,
    }
