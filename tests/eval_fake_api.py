"""측정 도구(tools/eval_tool_calls.py·tools/eval_e2e.py) 시험용 가짜 API.

실제 /api/chat 라우터(api/routers/chat.py)와 실제 오케스트레이터(agent/orchestrator.py)를 쓰고, 하위 에이전트만 가짜로 바꾼다.
그래서 이벤트 모양(route·agent·verdict·retrieval·citation·done, tools_used 접두, 판정 → 공고 질의 범위 전달)은 운영 코드가 만든 그대로다.
네트워크·데이터·모델 없이 돈다.
"""
from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException

NOTICES = ["BIZINFO:PBLN_1", "BIZINFO:PBLN_2", "KSTARTUP:K_3", "KSTARTUP:K_4"]
TOKEN = "test-token"
TERMS = ("소상공인", "중소기업", "예비창업자")


def fake_runners(*, retrieve_error: bool = False, graph_outcome: str = "answered", leak_scope: bool = False,
                 elig_fail: bool = False):
    """하위 에이전트 가짜. 운영 하위 에이전트와 같은 이벤트·done 계약을 따른다."""

    async def eligibility(req):
        prof = req.get("profile") or {}
        if not any(v not in (None, "", []) for v in prof.values()) and not req.get("notice_id") and req.get("ask_count", 0) < 2:
            yield {"type": "ask", "fields": ["지역"], "text": "조건을 알려 주세요"}
            yield {"type": "done", "outcome": "held", "reason_code": "INSUFFICIENT_PROFILE", "tools_used": ["classify_query"]}
            return
        if elig_fail:
            yield {"type": "done", "outcome": "failed", "reason_code": "SERVICE_DEGRADED",
                   "tools_used": ["classify_query", "search_candidates"]}
            return
        ids = [req["notice_id"]] if req.get("notice_id") else NOTICES
        verdicts = ["ELIGIBLE", "NOT_ELIGIBLE", "CHECK_NEEDED", "ELIGIBLE"]
        for nid, v in zip(ids, verdicts):
            yield {"type": "verdict", "notice_id": nid, "title": nid, "verdict": v, "reasons": []}
        yield {"type": "token", "text": "판정 설명"}
        yield {"type": "done", "outcome": "answered", "reason_code": None, "provider": "vllm", "fallback_depth": 0,
               "tools_used": ["classify_query", "search_candidates", "expand_concepts", "evaluate_requirements", "answer"]}

    async def notice_qa(req):
        scope = req.get("notice_ids") or NOTICES
        if retrieve_error:
            yield {"type": "retrieval", "agent": "notice_qa", "mode": "error", "chunks": [], "error": "ConnectError"}
            yield {"type": "done", "outcome": "held", "reason_code": "NO_EVIDENCE", "tools_used": ["retrieve", "abstain"]}
            return
        got = scope[:2] + ([NOTICES[1]] if leak_scope else [])  # NOT_ELIGIBLE 공고(범위 밖)를 섞는다
        chunks = [{"chunk_id": f"{n}#apply_method:0", "notice_id": n, "text": "신청 방법"} for n in got]
        yield {"type": "retrieval", "agent": "notice_qa", "mode": "hybrid",
               "scope": len(req["notice_ids"]) if req.get("notice_ids") else None, "chunks": chunks}
        yield {"type": "token", "agent": "notice_qa", "text": "온라인으로 접수합니다 [1]"}
        yield {"type": "citation", "agent": "notice_qa", "chunk_ids": [chunks[0]["chunk_id"]]}
        yield {"type": "done", "outcome": "answered", "reason_code": None, "provider": "vllm", "fallback_depth": 0,
               "tools_used": ["retrieve", "rerank", "graph_facts:failed", "grade_evidence", "answer", "output_check", "verify_evidence"]}

    async def definition(req):
        yield {"type": "token", "agent": "definition", "text": "소상공인기본법 제2조에 따른 정의입니다."}
        yield {"type": "done", "outcome": "answered", "reason_code": None, "provider": "vllm", "fallback_depth": 0,
               "tools_used": ["lookup_definition", "explain_definition"]}

    async def graph_query(req):
        if graph_outcome == "degraded":
            yield {"type": "retrieval", "agent": "graph_query", "mode": "graph", "count": 0}
            yield {"type": "done", "outcome": "degraded", "reason_code": "CYPHER_FAILED", "tools_used": ["generate_cypher",
                   "validate_cypher", "run_cypher"], "provider": "vllm", "fallback_depth": None}
            return
        yield {"type": "retrieval", "agent": "graph_query", "mode": "graph", "count": 1, "notice_ids": [NOTICES[1]]}
        yield {"type": "token", "agent": "graph_query", "text": "같은 기관 공고 1건"}
        yield {"type": "done", "outcome": graph_outcome, "reason_code": None, "provider": "vllm", "fallback_depth": None,
               "tools_used": ["generate_cypher", "validate_cypher", "run_cypher"], "notice_ids": [NOTICES[1]]}

    return {"eligibility": eligibility, "notice_qa": notice_qa, "definition": definition, "graph_query": graph_query}


def fake_orchestrator(**kw):
    from agent.orchestrator import build_orchestrator

    return build_orchestrator(fake_runners(**kw), router=None, is_term=lambda q: any(t in q for t in TERMS))


def fake_app(**kw) -> FastAPI:
    """실제 chat 라우터 + 가짜 오케스트레이터 + 공고 목록·상세 흉내. 로그인은 Bearer TOKEN만 받는다."""
    from api.dependencies import get_orchestrator
    from api.dependencies.auth import CurrentUser, get_current_user
    from api.routers import chat

    app = FastAPI()
    app.include_router(chat.router)
    orch = fake_orchestrator(**kw)
    app.state.seen_auth = []

    def user(authorization: str | None = Header(default=None)) -> CurrentUser:
        app.state.seen_auth.append(authorization)
        if authorization != f"Bearer {TOKEN}":
            raise HTTPException(401, "UNAUTHENTICATED")
        return CurrentUser(user_id="eval-test", role="user")

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_orchestrator] = lambda: orch

    @app.get("/api/notices")
    def notices(authorization: str | None = Header(default=None)):
        return {"items": [{"notice_id": n} for n in NOTICES], "page": 1, "size": len(NOTICES), "total": len(NOTICES)}

    @app.get("/api/notices/{notice_id}")
    def notice(notice_id: str):
        if notice_id not in NOTICES:
            raise HTTPException(404, "NOT_FOUND")
        return {"notice_id": notice_id}

    return app
