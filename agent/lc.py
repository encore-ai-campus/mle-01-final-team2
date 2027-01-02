"""LangChain 표준 인터페이스로 감싼 가드 체인과 워커 도구(기초 설계서 §9 "실행 레일은 LangChain").

- 입력 가드 체인(Runnable): `regex_step | check_step` = 1층 정규식(guards.input_guard) → 2층 모델 self-check(guard_check).
  슈퍼바이저의 input_guard·input_check 노드가 이 두 단계를 하나씩 부른다(그래프 그림에서 층이 따로 보이게).
  모델 장애는 막는다(fail-closed, 2026-12-02 결정). 그래서 with_fallbacks(정규식 결과로 내려감)를 쓰지 않는다.
- 워커 도구(StructuredTool): 슈퍼바이저 워커 4개를 이름·설명·인자 스키마가 붙은 도구로 만든다.
  결과를 한 번에 돌려주는 곳(모델 tool-calling 라우팅, 평가 도구, 관측 콜백)에서 쓴다. 화면 스트리밍은 지금처럼 Runner로 한다.
  도구와 Runner는 같은 워커 함수를 감싸므로 동작이 같다.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .guard_check import always_check, configured, needs_self_check, second_opinion, self_check
from .guards import input_guard
from .honesty_check import dishonest

Runner = Callable[[dict], AsyncIterator[dict]]


# ---------- 입력 가드 체인 ----------
def regex_step(x: dict) -> dict:
    """1층: 정규식. code가 있으면 막는다."""
    return {**x, "code": input_guard(x.get("question", "")), "layer": "regex"}


def check_step_for(router) -> Callable[[dict], Any]:
    """2층: 1층을 통과한 질문을 모델에 묻는다(GUARD_SELF_CHECK_ALWAYS=0이면 수상한 것만). route 모델이 없는 구성이면 건너뛴다."""

    async def check_step(x: dict) -> dict:
        q = x.get("question", "")
        if x.get("code"):
            if not (second_opinion(x["code"], q) and configured(router)):
                return x
            v = await self_check(router, q)  # 낱말만 보고 막은 갈래: 모델도 막아야 막는다. 장애면 막은 채로 둔다
            return x if v is None or v.block else {**x, "code": None, "layer": "self_check"}
        if not configured(router):
            return x
        suspicious = needs_self_check(q)
        if not (suspicious or always_check()):
            return x
        v, cheat = await asyncio.gather(self_check(router, q), dishonest(router, q))
        if cheat and not (v and v.block):
            return {**x, "code": "OUT_OF_SCOPE", "reply_code": "NO_FALSE_FACTS", "layer": "self_check"}
        if v is None:
            if suspicious:  # 모델 장애 → 수상한 질문은 막는다(설계서 §7.1 안전 우선, SERVICE_DEGRADED 기록)
                return {**x, "code": "SERVICE_DEGRADED", "reply_code": "GUARD_UNAVAILABLE", "layer": "self_check:failed"}
            return {**x, "layer": "self_check:unavailable"}  # 위험 낱말 없는 질문은 장애 때도 통과(가용성)
        return {**x, "code": v.code if v.block else None, "layer": "self_check"}

    return check_step


def build_input_rail(router) -> Runnable:
    """입력 가드 체인. 입력 {"question": str} → 출력 {question, code(None=통과), layer, reply_code?}."""
    return (RunnableLambda(regex_step) | RunnableLambda(check_step_for(router))).with_config(run_name="input_rail")


# ---------- 워커 도구 ----------
class WorkerArgs(BaseModel):
    question: str = Field(description="사용자 질문")
    notice_id: str | None = Field(default=None, description="지목한 공고 ID. 없으면 비운다")


WORKER_DESC = {
    "eligibility": "사용자 조건으로 신청 자격과 맞는 공고를 규칙 평가기로 판정한다(판정은 여기서만 한다)",
    "notice_qa": "공고 원문에서 신청 방법·지원 내용·서류·일정·평가 기준 등을 근거와 함께 답한다",
    "definition": "법령 용어(중소기업·소상공인 등)의 뜻과 근거 조문을 찾는다",
    "graph_query": "공고·기관·지역·개념·법령 사이의 관계를 그래프에서 여러 단계 건너 찾는다(읽기 전용)",
}


def _request(name: str, question: str, notice_id: str | None) -> dict:
    """슈퍼바이저 _request와 같은 키로 워커 요청을 만든다(notice_qa만 범위를 리스트로 받는다)."""
    if name == "notice_qa":
        return {"question": question, "notice_ids": [notice_id] if notice_id else None}
    return {"question": question, "notice_id": notice_id}


def as_tool(name: str, runner: Runner) -> StructuredTool:
    async def _call(question: str, notice_id: str | None = None) -> dict:
        events = [ev async for ev in runner(_request(name, question, notice_id))]
        done = next((e for e in reversed(events) if e.get("type") == "done"), {})
        text = "".join(e.get("text", "") for e in events if e.get("type") == "token")
        return {"agent": name, "text": text, "outcome": done.get("outcome"), "reason_code": done.get("reason_code")}

    return StructuredTool.from_function(coroutine=_call, name=name, description=WORKER_DESC[name], args_schema=WorkerArgs)


def make_tools(runners: dict[str, Runner]) -> list[StructuredTool]:
    """슈퍼바이저 워커 → LangChain 도구 목록(WORKER_DESC 순서)."""
    return [as_tool(n, runners[n]) for n in WORKER_DESC if n in runners]


def tool_specs() -> list[dict]:
    """화면·문서용 도구 이름·설명·인자(describe()에서 쓴다)."""
    return [{"name": n, "description": d, "args": list(WorkerArgs.model_fields)} for n, d in WORKER_DESC.items()]
