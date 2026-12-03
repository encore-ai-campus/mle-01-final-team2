"""graph_query 워커.

Text-to-Cypher로 그래프 관계를 탐색한다.
검색 결과의 필드명과 경로 정보를 보존하고,
출력 가드를 통과한 행만 사용자에게 전달한다.
별도의 설명 모델은 호출하지 않는다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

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
) -> tuple[str, int]:
    """검색 결과를 변환하고 차단된 행의 개수를 반환한다."""

    lines: list[str] = []
    blocked = 0
    empty = 0

    for row in rows[:SHOW]:
        line = _format_row(row)

        if not line:
            empty += 1
            continue

        line = normalize_citations(line)

        if sentence_guard(line, set(), False) is not None:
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


async def run_graph_query(
    app: Any,
    request: dict[str, Any],
) -> AsyncIterator[dict[str, Any]]:
    """그래프 검색을 실행하고 기존 이벤트 계약에 맞춰 반환한다."""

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

    yield {
        "type": "retrieval",
        "agent": AGENT,
        "mode": "graph",
        "count": len(rows),
    }

    if outcome == "answered":
        text, blocked = _render_rows(rows)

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
        "tools_used": r["tools_used"] or [],
        "provider": r["provider"],
        "fallback_depth": None,
        "prompt_version": PROMPT_VERSION,
    }