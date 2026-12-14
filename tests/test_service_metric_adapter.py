from datetime import date
from types import SimpleNamespace

from jsonschema import Draft202012Validator

from api.schemas.eligibility import ApplicantProfile
from api.services.eligibility import EngineEligibilityService
from tools.evaluate_metric_contract import evaluate
from tools.service_metric_adapter import service_response_case


def _service(profile):
    from tools.graphrag.gold_bridge import to_condition
    from tools.graphrag.regions import RegionGraph

    condition = to_condition({
        "gold_condition_id": "cert", "condition_type": "ELIGIBILITY",
        "field": "CERTIFICATION", "operator": "IN", "value": ["SYNTH_CERT"],
        "review_status": "VERIFIED", "source_field": "synthetic_test",
        "raw_text": "synthetic certification required", "strength": "hard",
        "strength_evidence": "synthetic certification required",
    }, "SYN:SERVICE-ADAPTER", lambda _: (None, []))
    notice = {"notice_id": "SYN:SERVICE-ADAPTER", "conditions": [],
              "text_requirements": "synthetic reviewed requirement",
              "gold_requirements": [{"req_id": "R", "logic_basis": "explicit",
                                     "conditions": [condition],
                                     "logic_tree": {"node_type": "CONDITION_REF",
                                                    "condition_id": "cert"}}]}
    service = EngineEligibilityService.__new__(EngineEligibilityService)
    service._engine = SimpleNamespace(by_id={notice["notice_id"]: notice}, notices=[notice],
                                      rg=RegionGraph(), chunks=[], input_layer="synthetic",
                                      reference_date=date(2026, 12, 14))
    service._chunks_by, service.retriever = None, None
    return service.judge_notice(notice["notice_id"], profile)


def test_real_service_response_maps_to_contract_without_copying_reference():
    response = _service(ApplicantProfile(certifications=["SYNTH_CERT"]))
    response_data = response.model_dump(mode="json")
    response_data["results"][0]["unparsed_text"] = [{"chunk_id": "SYN-NOTICE#eligibility:0"}]
    case = service_response_case(run_id="synthetic-run-1", case_id="synthetic-case-1",
                                notice_id="SYN:SERVICE-ADAPTER", track_id=None,
                                profile_id="synthetic-profile-1", response=response_data,
                                reference_verdict="ELIGIBLE", reference_reason_codes=[],
                                reference_conditions=[{"condition_id": "cert", "status": "PASS",
                                                      "attribute_type": "CERTIFICATION"}],
                                relevance={"SYN:SERVICE-ADAPTER": 2},
                                trace_events=[
                                    {"type": "agent", "name": "eligibility", "status": "start", "step": 1},
                                    {"type": "agent", "name": "graph_query", "requested_agent": "graph_query",
                                     "runner": "notice_qa", "fallback": True,
                                     "fallback_reason": "cypher_app_unconfigured", "graph_query_executed": False,
                                     "status": "start", "step": 2},
                                    {"type": "retrieval", "agent": "notice_qa", "mode": "hybrid",
                                     "query": "synthetic query", "elapsed_ms": 4.2,
                                     "chunks": [{"chunk_id": "SYN-NOTICE#chunk:1", "notice_id": "SYN:SERVICE-ADAPTER",
                                                 "rank_bm25": 2, "rank_dense": 1, "dense": 0.8, "score": 0.03}]},
                                    {"type": "citation", "agent": "notice_qa", "chunk_ids": ["SYN-NOTICE#chunk:1"]},
                                    {"type": "path", "notice_id": "SYN:SERVICE-ADAPTER", "cond_id": "cert",
                                     "source": "neo4j", "target": "SYN:CONCEPT", "reached": True,
                                     "nodes": [{"id": "SYN:FROM"}, {"id": "SYN:MID"}, {"id": "SYN:CONCEPT"}],
                                     "rels": ["MEMBER_OF", "WITHIN"], "evidence_status": "AVAILABLE",
                                     "edge_evidence": [{"type": "MEMBER_OF", "basis": "GROUP_MEMBER", "evidence": None},
                                                       {"type": "WITHIN", "basis": "ADMIN_CODE", "evidence": None}]},
                                    {"type": "graph_rows", "total": 1, "relations": ["HAS_CONDITION", "ABOUT"],
                                     "rows": [{"notice_id": "SYN:SERVICE-ADAPTER", "title": "Synthetic notice",
                                               "deadline": "2026-12-31", "text": "Synthetic graph result"}]},
                                    {"type": "agent", "name": "eligibility", "status": "end", "step": 1,
                                     "outcome": "answered"},
                                    {"type": "token", "agent": "notice_qa", "text": "Synthetic answer [SYN-NOTICE#chunk:1]."},
                                    {"type": "done", "outcome": "answered", "agents": ["eligibility", "notice_qa"],
                                     "plan": ["eligibility", "notice_qa"], "route_method": "rule",
                                     "llm_metrics": {"logical_call_count": 1,
                                     "provider_attempt_count": 2, "fallback_count": 1,
                                     "token_usage": {"prompt_tokens": 7, "completion_tokens": None,
                                                     "total_tokens": None}}},
                                ])
    assert case["actual_verdict"] == "NEEDS_CHECK"
    assert case["reference_verdict"] == "ELIGIBLE"
    assert case["actual_conditions"][0]["status"] == "PASS"
    assert case["search_result_ids"] == [{"id": "SYN-NOTICE#chunk:1", "rank": 1}]
    assert case["actual_reason_codes"] == response.results[0].reasons
    assert case["reference_reason_codes"] == []
    assert case["qa_citation_ids"] == ["SYN-NOTICE#chunk:1"]
    assert case["eligibility_citation_ids"] == ["SYN-NOTICE#eligibility:0"]
    assert case["retrieval_modes"] == [{"agent": "notice_qa", "mode": "hybrid"}]
    assert case["retrieval_events"][0]["chunks"][0]["rank_bm25"] == 2
    assert case["graph_paths"][0]["rels"] == ["MEMBER_OF", "WITHIN"]
    assert [edge["basis"] for edge in case["graph_paths"][0]["edge_evidence"]] == ["GROUP_MEMBER", "ADMIN_CODE"]
    assert case["graph_paths"][0]["evidence_status"] == "AVAILABLE"
    assert "SYN:MID" in [node["id"] for node in case["graph_paths"][0]["nodes"]]
    assert "ADMIN_CODE" not in case["actual_citation_ids"]
    assert case["graph_results"] == [{"total": 1, "relations": ["HAS_CONDITION", "ABOUT"],
                                       "rows": [{"notice_id": "SYN:SERVICE-ADAPTER", "title": "Synthetic notice",
                                                 "deadline": "2026-12-31", "text": "Synthetic graph result"}]}]
    assert case["agent_done"][0]["agents"] == ["eligibility", "notice_qa"]
    assert case["agent_events"][1]["fallback_reason"] == "cypher_app_unconfigured"
    assert case["agent_events"][1]["graph_query_executed"] is False
    assert case["llm_metrics"]["run_id"] == "synthetic-run-1"
    assert case["llm_metrics"]["case_id"] == "synthetic-case-1"
    assert case["llm_metrics"]["token_usage"]["completion_tokens"] is None
    assert case["answer_text"] == "Synthetic answer [SYN-NOTICE#chunk:1]."
    contract = {"contract_version": "e2e-metric-contract-v2",
                "run": {"run_id": "synthetic-run-1", "mode": "synthetic", "config": {},
                        "data_version": "synthetic-v1", "data_sha256": "0" * 64},
                "cases": [case]}
    schema = __import__("json").loads(open("schemas/evaluation/e2e-metric-contract-v2.schema.json", encoding="utf-8").read())
    Draft202012Validator(schema).validate(contract)
    first, second = evaluate(contract), evaluate(contract)
    assert first["official_evaluation"] is False
    assert first["verdict"]["scored_cases"] == 1
    assert first["integrated_metrics"] == second["integrated_metrics"]


def test_failed_or_unlabelled_service_case_is_retained_and_unscored():
    case = service_response_case(run_id="r", case_id="c", notice_id="SYN:N",
                                 track_id=None, profile_id="p", response=None,
                                 execution_error="SYNTHETIC_AGENT_FAILURE")
    assert case["execution_status"] == "FAILED"
    assert case["actual_verdict"] is None
    assert case["evaluation_status"] == "UNLABELLED"
    assert case["reference_verdict"] is None


def test_search_failure_event_is_separate_from_completed_verdict_execution():
    response = _service(ApplicantProfile())
    case = service_response_case(run_id="r", case_id="search-failed", notice_id="SYN:SERVICE-ADAPTER",
                                 track_id=None, profile_id="p", response=response,
                                 trace_events=[{"type": "retrieval", "agent": "notice_qa", "mode": "error",
                                                "elapsed_ms": 10, "error": "TimeoutError", "chunks": []}])
    assert case["retrieval_status"] == "FAILED"
    assert case["execution_status"] == "COMPLETED"
    assert case["retrieval_events"][0]["error"] == "TimeoutError"
