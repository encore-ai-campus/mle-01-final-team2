"""POST /api/chat이 내보내는 이벤트와 에이전트 사이 데이터의 약속(2026-12-23).

이 파일이 기준이다. 문서 docs/api/CHAT_EVENTS.md는 여기서 만든다(`python tools/export_contracts.py`).
이벤트를 새로 내거나 필드를 더하면 여기에 먼저 적는다. 안 적으면 tests/test_contracts.py가 실패한다.
실행 중에는 쓰지 않는다. 답변 흐름을 바꾸거나 막지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    sender: str                 # 보내는 곳
    about: str                  # 뜻
    required: dict[str, str]    # 늘 있는 필드 → 설명
    optional: dict[str, str]    # 때에 따라 있는 필드 → 설명
    web: bool = True            # 웹(web/lib/chat.ts)이 받아 쓰나. False면 평가·관측용


_AGENT = {"agent": "보낸 에이전트. 하위 에이전트가 비우면 오케스트레이터가 채운다"}
_RUN = {
    "requested_agent": "계획에 있던 에이전트", "runner": "실제로 돈 에이전트", "fallback": "다른 에이전트가 대신했나",
    "fallback_reason": "대신한 까닭", "graph_query_executed": "그래프 질의가 실제로 돌았나",
}

EVENTS: dict[str, Event] = {
    "route": Event("오케스트레이터", "실행 계획. 도중에 바뀌면 `method=replan`으로 다시 나간다",
                   {"plan": "에이전트 이름 순서. 범위 밖이면 빈 목록",
                    "method": "`rule`·`llm`·`default`·`forced`·`replan`·`scope`·`llm_scope`",
                    "intent": "의도 이름", "reason": "그렇게 정한 까닭"},
                   {"resolved_notice_ids": "\"그 공고\"를 푼 공고 id", "reference": "후보가 여럿일 때 고른 방식",
                    "missing": "답에서 빠져 다시 찾는 항목"}),
    "agent": Event("오케스트레이터", "하위 에이전트의 시작과 끝",
                   {"name": "에이전트 이름", "status": "`start`·`end`", "step": "몇 번째 단계(1부터)"},
                   {"outcome": "끝일 때 결과", "reason_code": "끝일 때 사유 코드", "elapsed_ms": "걸린 시간(ms)", **_RUN}),
    "ask": Event("자격 판정", "조건이 하나도 없어 되묻는다(최대 2회)",
                 {"fields": "물어볼 항목 이름", "ask_count": "지금까지 되물은 횟수", "text": "사용자에게 보일 글"}, {}),
    "verdict": Event("자격 판정", "공고 하나의 판정. 판정 순위대로 나간다",
                     {"notice_id": "공고 id", "title": "공고 제목", "verdict": "`ELIGIBLE`·`NEEDS_CHECK`·`NOT_ELIGIBLE`",
                      "reasons": "판정 사유 코드", "unknown": "확인하지 못한 조건 id", "source": "수집한 포털",
                      "detail_url": "원문 주소", "fetched_at": "수집 시각", "deadline": "마감일",
                      "unparsed_text": "자동으로 해석하지 못한 요건 원문 구역", "maybe_other_region": "다른 지역 공고일 수 있음",
                      "browse": "조건 없이 둘러보는 목록인가", "basic_met": "확인 필요 중 기본 조건은 모두 충족했나"}, {}),
    "requirement": Event("자격 판정", "공고의 조건 하나를 평가한 값",
                         {"notice_id": "공고 id"},
                         {"cond_id": "조건 id", "attribute": "조건 종류", "status": "`SATISFIED`·`UNSATISFIED`·`UNKNOWN` 등",
                          "strength": "`hard`·`soft`", "reason": "사유", "evidence": "원문 근거", "flags": "주의 표시"}),
    "path": Event("자격 판정", "사용자 지역에서 조건 지역까지의 경로",
                  {"notice_id": "공고 id", "cond_id": "조건 id", "source": "`neo4j`·`evaluator`", "reached": "이어졌나",
                   "nodes": "거친 개념", "rels": "거친 관계", "edge_evidence": "관계의 근거", "evidence_status": "근거 상태"},
                  {"target": "조건 지역 id", "target_name": "조건 지역 이름"}),
    "definition": Event("자격 판정·용어 정의", "용어의 정의와 법령 조문",
                        {"notice_id": "공고 id(용어 질문이면 null)", "cond_id": "조건 id(용어 질문이면 null)", "term": "용어",
                         "concept": "개념 id", "law": "법령 이름", "article_no": "조문 번호", "article_title": "조문 제목",
                         "law_url": "법령 주소", "needs_review": "사람 확인이 필요한가", "broken": "법령 연결이 끊겼나"},
                        {**_AGENT, "text": "정의 원문(용어 질문일 때)", "review_status": "검수 상태",
                         "delegated_basis": "위임된 하위 법령"}),
    "retrieval": Event("공고 질의·그래프 질의", "검색 결과. 답보다 먼저 나간다",
                       {"agent": _AGENT["agent"], "mode": "`hybrid`·`bm25`·`graph`·`metadata`·`brief`·`intent`·`error`"},
                       {"query": "검색에 쓴 글", "rewritten": "질의를 다시 썼나", "chunks": "찾은 원문 구역", "scope": "좁힌 공고 수",
                        "elapsed_ms": "걸린 시간(ms)", "error": "실패한 예외 이름", "graph_applied": "그래프 신호가 순위에 들어갔나",
                        "graph_source": "그래프 신호의 출처", "graph_error": "그래프 신호 실패 이름", "timings_ms": "검색 단계별 시간",
                        "count": "그래프 질의 결과 수", "notice_ids": "그래프 질의가 찾은 공고"}),
    "grade": Event("공고 질의", "찾은 구역의 관련성 등급(모델 채점을 켠 모드만)",
                   {"agent": _AGENT["agent"], "method": "채점 방식", "labels": "구역별 등급"}, {}, web=False),
    "expand": Event("공고 질의", "이웃 구역까지 넓힌 묶음(넓히기를 켠 모드만)",
                    {"agent": _AGENT["agent"], "groups": "묶음"}, {}, web=False),
    "graph_rows": Event("그래프 질의", "그래프에서 찾은 공고 목록. 화면이 링크와 마감일로 그린다",
                        {"agent": _AGENT["agent"], "total": "전체 결과 수", "relations": "질의가 거친 관계", "rows": "보여 줄 행"}, {}),
    "token": Event("모든 에이전트", "답 글 조각. 출력 가드를 통과한 문장만 나간다",
                   {"text": "글"}, {**_AGENT, "source": "`template`이면 고정 문구"}),
    "citation": Event("공고 질의", "답이 인용한 구역",
                      {"agent": _AGENT["agent"], "chunk_ids": "화면에 보일 구역 id", "actual_chunk_ids": "모델이 실제로 인용한 구역",
                       "supplemental_chunk_ids": "인용이 없어 대신 붙인 구역"}, {}),
    "banner": Event("모든 에이전트", "안내 띠", {"code": "아래 배너 코드", "text": "사용자에게 보일 글"},
                    {"notice_ids": "해당 공고"}),
    "usage": Event("모든 에이전트", "모델 토큰 수", {}, {"prompt_tokens": "입력", "completion_tokens": "출력"}),
    "done": Event("오케스트레이터", "끝. 늘 마지막에 한 번만 나간다",
                  {"outcome": "아래 결과 값", "reason_code": "사유 코드. 없으면 null", "tools_used": "거친 단계", "provider": "답한 모델 제공자",
                   "fallback_depth": "몇 번째 예비 모델인가(0이면 1순위)", "prompt_version": "프롬프트 버전"},
                  {"agents": "실행한 에이전트", "plan": "마지막 계획", "route_method": "계획을 정한 방법", "intent": "의도 이름",
                   "runs": "단계별 결과", "failures": "복구한 장애", "failure_log": "장애 기록", "disclaimer": "고지 문구",
                   "limited": "질문 일부만 답했으면 `{code, note}`(막은 사유 코드, 붙인 안내 이름). 아니면 null",
                   "timing": "전체·첫 글자·단계별 시간", "llm_metrics": "모델 호출 요약", "handoff": "API가 붙인다. 유보나 복구 실패를 사람 검수 목록에 남겼나",
                   "run_id": "실행 id", "case_id": "사례 id", "own_model_only": "`우리 모델만 쓰기`를 켠 요청인가",
                   "cited": "하위: 인용 구역", "notice_ids": "하위: 다음 단계로 넘길 공고", "context": "하위: 모델에 넘긴 구역",
                   "rail_flags": "하위: 검색 레일이 뺀 문장 수", "term": "하위: 찾은 용어"}),
    "error": Event("API·웹 중계", "답을 끝내지 못했다. `done`이 오지 않는다",
                   {"code": "`SERVICE_DEGRADED`·`UPSTREAM_TIMEOUT`·`UPSTREAM_BROKEN`", "message": "사용자에게 보일 글"}, {}),
}

OUTCOMES = {
    "answered": "답했다", "degraded": "장애로 일부만 답했다", "held": "근거나 조건이 부족해 유보했다",
    "refused": "안전 규칙이나 서비스 범위 때문에 답하지 않았다", "failed": "처리하지 못했다",
}
BANNERS = {
    "SERVICE_DEGRADED": "모델이나 저장소 장애로 일부만 보인다", "OUTPUT_BLOCKED": "답 일부를 안전 문구로 바꿨다",
    "OUTPUT_REGENERATED": "설명 일부를 다시 만들었다", "EVIDENCE_MISSING": "출처나 근거 표시가 없다",
    "EVIDENCE_WEAK": "딱 맞는 원문이 없어 일부 관련된 구역으로 답한다", "GRAPH_UNAVAILABLE": "그래프 DB 대신 내장 사전을 썼다",
    "STALE_DATA": "수집이 늦었다",
}

# 오케스트레이터 → 하위 에이전트 요청(agent/orchestrator.py _request)
REQUESTS: dict[str, dict[str, str]] = {
    "공통": {"question": "질문", "include_closed": "마감 공고도 보나"},
    "eligibility": {"profile": "사용자 조건", "notice_id": "공고 하나만 판정할 때", "top": "보여 줄 공고 수", "ask_count": "되물은 횟수",
                    "released": "낱말만 보고 막은 것을 입력 점검 모델이 풀었을 때 그 사유 코드(있을 때만)",
                    "defer_content": "공고 내용은 뒤의 notice_qa가 답하나"},
    "notice_qa": {"notice_ids": "검색할 공고 범위. null이면 모집 중 전체", "eligibility_verdicts": "앞 단계 판정. 답이 이것과 어긋나면 막는다",
                  "history": "가드를 통과한 앞 대화", "assumed": "여러 공고 중 고른 방식",
                  "general": "공고를 고르지 않은 질문(답에 어느 공고 기준인지 밝힌다)"},
    "graph_query": {"notice_id": "기준 공고"},
    "definition": {},
}
