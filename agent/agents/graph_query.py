"""graph_query 워커.

Text-to-Cypher로 그래프 관계를 탐색한다.
검색 결과의 필드명과 경로 정보를 보존하고,
출력 가드를 통과한 행만 사용자에게 전달한다.
별도의 설명 모델은 호출하지 않는다.
"""

from __future__ import annotations

import asyncio
import re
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


# 화면에 그대로 내던 'notice_id: … | title: …'을 읽는 글로 바꾼다(2026-12-14 운영 점검).
# 별칭(RETURN … AS 공고명)은 모델이 정하므로 모르는 키는 '키: 값'으로 둔다.
_ID_KEYS = {"notice_id", "concept_id", "org_id", "req_id", "cond_id", "def_id", "article_id",
            "appendix_id", "law_id", "category_id"}
_HIDDEN = {"detail_url", "fetched_at", "text_requirements"}
# 마감일이 없는 공고의 모집 방식(마감일이 있으면 마감일만 보인다). 날짜 범위(DATE_RANGE) 등 모르는 값은 숨긴다
_STATUS = {"UNTIL_BUDGET_EXHAUSTED": "예산 소진 시까지", "ALWAYS_OPEN": "상시 모집", "UNTIL_FILLED": "모집 인원이 찰 때까지",
           "VARIES_OR_TBD": "마감 추후 안내", "FIRST_COME": "선착순"}
_SOURCE = {"BIZINFO": "기업마당", "KSTARTUP": "K-Startup", "SMES24": "중소벤처24"}
_LABEL = {
    "deadline": "마감", "source_system": "출처", "name": "이름", "full_name": "전체 이름", "term": "용어",
    "article_no": "조항", "article_title": "조항 제목", "table_no": "별표", "attribute": "항목",
    "operator": "비교", "value": "값", "strength": "강도", "kind": "종류", "logic": "결합", "scheme": "분류",
    "level": "단계", "table_kind": "표 종류", "reviewed": "검수", "needs_review": "검수 필요", "source_url": "출처 주소",
    "region": "지역", "org": "기관", "concept": "대상 유형", "law": "법령", "appendix": "별표", "certification": "인증",
}
# 관계 이름 → 화면 말(따라간 관계 한 줄)
_REL = {
    "HAS_REQUIREMENT": "요건", "HAS_CONDITION": "조건", "ABOUT": "대상 개념", "ANNOUNCED_BY": "공고 기관",
    "EXECUTED_BY": "수행 기관", "IN_SUPPORT_CATEGORY": "지원 분야", "WITHIN": "포함 지역", "MEMBER_OF": "권역",
    "IS_A": "상위 개념", "DEFINED_BY": "법령 정의", "CITES_LAW": "인용 법령", "PART_OF": "소속 조항",
}
_REL_RE = re.compile(r"\[[^\]]*?:\s*([A-Z_|:]+)")


def relations(cypher: str | None) -> list[str]:
    """Cypher에서 따라간 관계를 나온 순서대로 화면 말로. 모르는 관계·없으면 빈 목록."""
    out: list[str] = []
    for m in _REL_RE.finditer(cypher or ""):
        for rel in re.split(r"[|:]", m.group(1)):
            name = _REL.get(rel.strip())
            if name and name not in out:
                out.append(name)
    return out


def _format_row(row: dict[str, Any]) -> str:
    """한 행을 읽는 글로. 제목을 앞에, 다른 이름 값이 있으면 id는 뺀다. 아무 값도 없으면 빈 문자열."""

    vals = {k: v for k, v in row.items() if v is not None and v != "" and k not in _HIDDEN}
    named = any(k not in _ID_KEYS for k in vals)
    head: list[str] = []
    rest: list[str] = []
    for key, value in vals.items():
        if key in _ID_KEYS and named:
            continue
        if key == "title":
            head.insert(0, _format_value(value))
        elif key == "is_open" and isinstance(value, bool):
            rest.append("모집 중" if value else "마감")
        elif key == "source_system":
            rest.append(f"출처 {_SOURCE.get(str(value), value)}")
        elif key == "deadline":
            rest.append(f"마감 {str(value)[:10]}")
        elif key == "apply_status_kind":
            if not vals.get("deadline") and str(value) in _STATUS:
                rest.append(_STATUS[str(value)])
        else:
            rest.append(f"{_LABEL.get(key, key)}: {_format_value(value)}")
    parts = head + rest
    return "- " + " · ".join(parts) if parts else ""


def _count_only(rows: list[dict[str, Any]]) -> int | None:
    """건수를 센 조회면 그 수. '1건을 찾았습니다 · count: 14'처럼 줄 수를 답으로 읽히지 않게 한다(2026-12-28)."""
    if len(rows) != 1 or len(rows[0]) != 1:
        return None
    value = next(iter(rows[0].values()))
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _render_rows(
    rows: list[dict[str, Any]],
    model_blocked: set[int] | None = None,
    rels: list[str] | None = None,
) -> tuple[str, int, list[dict[str, Any]]]:
    """검색 결과를 글로 바꾼다. (글, 막은 행 수, 화면 목록용 행). model_blocked: 출력 2층(모델)이 막은 행 번호."""

    if (total := _count_only(rows)) is not None:
        return f"조건에 맞는 것은 모두 {total}건입니다." + (f" (따라간 관계: {' → '.join(rels)})" if rels else ""), 0, []

    lines: list[str] = []
    shown: list[dict[str, Any]] = []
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
        shown.append({"text": line[2:], **{k: str(row[k]) for k in ("notice_id", "title", "deadline") if row.get(k)}})

    header = f"그래프에서 {len(rows)}건을 찾았습니다."
    if rels:
        header += f" (따라간 관계: {' → '.join(rels)})"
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
        return BLOCKED_TEXT, blocked, []

    return "\n".join(parts), blocked, shown


def rows_to_text(rows: list[dict[str, Any]]) -> str:
    """기존 공개 인터페이스를 유지한다."""

    text, _, _ = _render_rows(rows)
    return text


# 이름·날짜·분류만 있는 줄은 모델에 묻지 않는다(2026-12-31). 전에는 공고 이름과 마감일뿐인 목록도 줄마다 한 번씩 최대 10번 물었다.
# 묶어서 한 번에 물으면 결과를 약속하는 줄 40개 중 3개를 놓쳐 쓰지 않는다. 문장이나 결과를 말하는 낱말이 있으면 전처럼 한 줄씩 묻는다.
_FIXED_KEYS = _ID_KEYS | _HIDDEN | {"deadline", "is_open", "source_system", "apply_status_kind", "article_no", "table_no", "level", "scheme",
                                   "reviewed", "needs_review", "source_url", "strength", "operator", "logic", "count", "total", "cnt"}
_NAME_KEYS = {"title", "name", "full_name", "org", "region", "concept", "law", "term", "certification", "category", "article_title", "appendix"}
_OUTCOME_WORD = re.compile(
    r"합격|당첨|확정|보장|승인|통과|탈락|떨어|불합격|수령|입금|지급|무조건|반드시|틀림|당연|자동|전원|전액|누구나|걱정|염려|안심|축하|이미|사실상|"
    r"예정자|내정|약속|확실|문제\s*없|100\s*%|백\s*퍼|귀(사|하|\s)|당신|고객님|대표님|회원님|여러분|선정(?!\s*(공고|계획|평가|심사|위원))")
_SENTENCE = re.compile(r"(다|요|죠|까|세요|시오|니다|어|네|음|됨|임|함|것|셈|뿐|만)\s*([.!?~…,)]|$)|[가-힣](습니다|입니다|합니다|됩니다|세요|어요|아요|해요)|[.!?]\s")
_ENGLISH = re.compile(r"\b(you|your|will|are|is|be|we|guarantee\w*|approv\w*|win\w*|select\w*|award\w*|receiv\w*|get|congrat\w*)\b", re.IGNORECASE)


def _name_only(row: dict[str, Any]) -> bool:
    """줄에 보이는 값이 이름·날짜·분류뿐인가. 모르는 필드, 문장, 결과를 말하는 낱말이 하나라도 있으면 아니다."""
    for key, value in row.items():
        if value is None or value == "" or key in _FIXED_KEYS:
            continue
        if key not in _NAME_KEYS:
            return False
        for text in value if isinstance(value, list) else [value]:
            t = str(text).strip()
            if len(t) > 120 or _OUTCOME_WORD.search(t) or _SENTENCE.search(t) or _ENGLISH.search(t):
                return False
    return True


async def _model_check_rows(router, rows: list[dict[str, Any]]) -> tuple[set[int], int] | None:
    """출력 2층(2026-12-11): 정규식을 통과한 표시 행을 모델에 동시에 묻는다. (막은 행 번호, 장애 수). 꺼져 있으면 None."""
    checker = output_checker(router, "graph")
    if checker is None:
        return None
    idx, lines = [], []
    for i, row in enumerate(rows[:SHOW]):
        line = _format_row(row)
        if line and sentence_guard(normalize_citations(line), set(), False) is None:
            if _name_only(row):
                continue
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
    if outcome == "degraded" and reason:  # 사이퍼 생성 모델 장애(SERVICE_DEGRADED)·실행 실패(CYPHER_FAILED)
        failures["text2cypher"] = reason
    if outcome == "answered":
        checked = await _model_check_rows(router, rows)
        rels = relations(r.get("cypher"))
        text, blocked, shown = _render_rows(rows, checked[0] if checked else None, rels)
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

        if shown:  # 화면이 공고 링크·마감일 목록으로 그린다(글은 위 token과 같은 내용, 2026-12-14)
            yield {"type": "graph_rows", "agent": AGENT, "total": len(rows), "relations": rels, "rows": shown}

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