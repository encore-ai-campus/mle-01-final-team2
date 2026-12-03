"""graph_query 워커: 관계를 여러 단계 건너는 질문을 text2cypher로 그래프에서 찾는다(agent/rag/text2cypher.py).
결과 행을 문장으로 바꿔 내보낸다. 설명 모델은 쓰지 않는다(행을 그대로 나열)."""
from __future__ import annotations

from typing import Any

from ..guards import sentence_guard
from ..rag.text2cypher import PROMPT_VERSION, run_text2cypher

AGENT = "graph_query"
SHOW = 10   # 화면에 나열할 행 수
BLOCKED_TEXT = "공고 원문에서 직접 확인해 주세요. 신청 가능 여부와 선정은 주관 기관이 판단합니다."


def rows_to_text(rows: list[dict[str, Any]]) -> str:
    lines = []
    for r in rows[:SHOW]:
        vals = [" > ".join(map(str, v)) if isinstance(v, list) else str(v) for v in r.values() if v is not None]
        lines.append("- " + ", ".join(vals))
    more = f"\n외 {len(rows) - SHOW}건" if len(rows) > SHOW else ""
    return f"그래프에서 {len(rows)}건을 찾았습니다.\n" + "\n".join(lines) + more


async def run_graph_query(app, request: dict[str, Any]):
    r = await run_text2cypher(app, request.get("question", ""), request.get("notice_id"),
                            include_closed=bool(request.get("include_closed", False)))
    rows = r["rows"]
    reason = r["reason_code"]
    yield {"type": "retrieval", "agent": AGENT, "mode": "graph", "count": len(rows)}

    if r["outcome"] == "answered":
        text = rows_to_text(rows)
        if sentence_guard(text, set(), False) is None:      # 출력 가드: 확정 표현 등이 있으면 내보내지 않음
            yield {"type": "token", "agent": AGENT, "text": text}
        else:  # notice_qa와 같은 처리: 배너 + 안전 문구, 사유 코드 남김
            yield {"type": "banner", "code": "OUTPUT_BLOCKED", "text": "답변 일부를 안전 문구로 바꿨습니다."}
            yield {"type": "token", "agent": AGENT, "source": "template", "text": BLOCKED_TEXT}
            reason = "OUTPUT_BLOCKED"

    yield {"type": "done", "outcome": r["outcome"], "reason_code": reason,
           "tools_used": r["tools_used"] or [], "provider": r["provider"],
           "fallback_depth": None, "prompt_version": PROMPT_VERSION}
