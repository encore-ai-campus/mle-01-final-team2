"""graph_query 워커.

Text-to-Cypher로 그래프 관계를 탐색한다.
검색 결과의 필드명과 경로 정보를 보존하고,
출력 가드를 통과한 행만 사용자에게 전달한다.
별도의 설명 모델은 호출하지 않는다.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from ..guard_check import output_checker
from ..guards import normalize_citations, sentence_guard
from ..rag.text2cypher import PROMPT_VERSION, run_text2cypher

AGENT = "graph_query"
SHOW = 10

BLOCKED_TEXT = (
    "공고 원문에서 직접 확인해 주세요. "
    "신청 가능 여부와 선정은 주관 기관이 판단합니다."
)


def _format_value(value: Any) -> str:
    if isinstance(value, list):
        return " > ".join(map(str, value))

    return str(value)


def _format_row(row: dict[str, Any]) -> str:
    """필드명과 검색 결과의 의미를 보존한다."""

    fields = [
        f"{key}: {_format_value(value)}"
        for key, value in row.items()
        if value is not None
    ]

    return "- " + " | ".join(fields) if fields else ""


def _render_rows(
    rows: list[dict[str, Any]],
    model_blocked: set[int] | None = None,
) -> tuple[str, int]:
    """검색 결과를 변환하고 차단된 행의 개수를 반환한다. model_blocked: 출력 2층(모델)이 막은 행 번호."""

    lines: list[str] = []
    blocked = 0
    empty = 0

    for i, row in enumerate(rows[:SHOW]):
        line = _format_row(row)

        if not line:
            empty += 1
            continue

        line = normalize_citations(line)

        if sentence_guard(line, set(), False) is not None or i in (model_blocked or set()):
            blocked += 1
            continue

        lines.append(line)

    header = f"그래프에서 {len(rows)}건을 찾았습니다."
    remaining = max(0, len(rows) - SHOW)

    parts = [header, *lines]

    if blocked:
        parts.append(
            f"출력 안전 검증에 따라 {blocked}건을 제외했습니다."
        )

    if empty:
        parts.append(
            f"표시할 값이 없는 결과 {empty}건을 제외했습니다."
        )

    if remaining:
        parts.append(f"외 {remaining}건")

    if not lines and blocked:
        return BLOCKED_TEXT, blocked

    return "\n".join(parts), blocked


def rows_to_text(rows: list[dict[str, Any]]) -> str:
    """기존 공개 인터페이스를 유지한다."""

    text, _ = _render_rows(rows)
    return text


async def _model_check_rows(router, rows: list[dict[str, Any]]) -> tuple[set[int], int] | None:
    """출력 2층(2026-12-11): 정규식을 통과한 표시 행을 모델에 동시에 묻는다. (막은 행 번호, 장애 수). 꺼져 있으면 None."""
    checker = output_checker(router, "graph")
    if checker is None:
        return None
    idx, lines = [], []
    for i, row in enumerate(rows[:SHOW]):
        line = _format_row(row)
        if line and sentence_guard(normalize_citations(line), set(), False) is None:
            idx.append(i)
            lines.append(normalize_citations(line))
    verdicts = await asyncio.gather(*(checker(t) for t in lines))
    return {i for i, v in zip(idx, verdicts, strict=True) if v is not None and v.block}, sum(v is None for v in verdicts)


async def run_graph_query(
    app: Any,
    request: dict[str, Any],
    router: Any = None,
) -> AsyncIterator[dict[str, Any]]:
    """그래프 검색을 실행하고 기존 이벤트 계약에 맞춰 반환한다. router가 있으면 표시 행에 출력 2층(모델 점검)을 건다."""

    r = await run_text2cypher(
        app,
        request.get("question", ""),
        request.get("notice_id"),
        include_closed=bool(
            request.get("include_closed", False)
        ),
    )

    rows = r["rows"]
    reason = r["reason_code"]
    outcome = r["outcome"]
    # 결과 행의 공고 id(있으면). 오케스트레이터가 다음 단계(공고 질의)의 검색 범위로 넘긴다(명세 G3(a), 2026-12-13)
    notice_ids = list(dict.fromkeys(str(x["notice_id"]) for x in rows if isinstance(x, dict) and x.get("notice_id")))

    yield {
        "type": "retrieval",
        "agent": AGENT,
        "mode": "graph",
        "count": len(rows),
        **({"notice_ids": notice_ids[:SHOW]} if notice_ids else {}),
    }

    tools_used = list(r["tools_used"] or [])
    failures: dict[str, Any] = {}
    if outcome == "answered":
        checked = await _model_check_rows(router, rows)
        text, blocked = _render_rows(rows, checked[0] if checked else None)
        if checked is not None:
            tools_used.append("output_check:failed" if checked[1] else "output_check")
            if checked[1]:
                failures["output_check"] = f"unavailable:{checked[1]}"

        if blocked:
            yield {
                "type": "banner",
                "code": "OUTPUT_BLOCKED",
                "text": "답변 일부를 안전 문구로 바꿨습니다.",
            }

            reason = "OUTPUT_BLOCKED"

        event: dict[str, Any] = {
            "type": "token",
            "agent": AGENT,
            "text": text,
        }

        if text == BLOCKED_TEXT:
            event["source"] = "template"

        yield event

    yield {
        "type": "done",
        "outcome": outcome,
        "reason_code": reason,
        "tools_used": tools_used,
        "provider": r["provider"],
        "fallback_depth": None,
        "prompt_version": PROMPT_VERSION,
        **({"notice_ids": notice_ids} if notice_ids and outcome == "answered" else {}),
        **({"failures": failures} if failures else {}),
    }