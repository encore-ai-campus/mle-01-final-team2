"""용어 정의 에이전트. 법령 원문 정의를 근거로 답한다.

- 수집된 법령 원문만 사용한다. 뜻만 묻는 질문은 미리 써 둔 쉬운 풀이집(plain_terms)으로 모델 없이 답한다.
- 검수 전 정의는 검수 상태를 함께 전달한다.
- 특정 기업의 자격 충족 여부를 판단하지 않는다.
- 모델 장애와 출력 가드 위반을 구분한다.
"""
from __future__ import annotations

import json
import operator
import re
from collections.abc import Callable
from contextlib import aclosing
from typing import Annotated, Any, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from .. import templates
from ..guard_check import ordered_check, output_checker
from ..guards import RepeatStop, garbled, sentence_guard, split_sentences
from ..llm import LLMError, LLMRouter
from ..llm.router import llm_call_context
from . import plain_terms

PROMPT_VERSION = "definition-v0.1"

DEF_SYSTEM = """너는 정부지원사업에 나오는 법령 용어를 쉽게 풀어 주는 도우미다.
규칙:
1. <definition>의 법령 원문만 근거로 설명한다. 원문에 없는 기준·숫자를 만들지 않는다.
2. 설명 문장 끝에 [def#용어] 형태로 근거를 붙인다.
3. 법적 자문이 아니라 원문 안내임을 밝히고, 특정 기업이 해당하는지는 판단하지 않는다. 확정 표현을 쓰지 않는다.
4. 위임 규정(시행령·별표)이 있으면 "세부 기준은 ○○에 있다"고만 안내한다.
5. 한국어로 3~5문장."""

_WHITESPACE = re.compile(r"\s+")


class DefState(TypedDict, total=False):
    question: str
    term: str | None
    entry: dict | None
    laws: list[str]                    # 법령 사전의 법 이름(지어낸 법 이름을 거를 때)
    outcome: str
    reason_code: str | None
    provider: str | None
    fallback_depth: int | None
    tools_used: Annotated[list[str], operator.add]
    failures: dict


_DEF_CITE = re.compile(r"\s*\[\s*def#[^\[\]]*\]")
_LAW_NAME = re.compile(r"에\s*관한\s*(?:특별\s*)?법률|(?:기본|육성|촉진|지원|특별|보장|조합|진흥)법")
_LAW_SPACE = re.compile(r"[\sㆍ·]+")


def one_citation(sentence: str, term: str) -> str:
    """[def#…] 표시를 넘겨준 용어로 맞춘다. 모델에는 정의를 하나만 주므로 가리키는 곳은 늘 그 정의다.
    모델이 [def#소기업과 중기업의 구분]처럼 지어내면 화면에 그대로 보이거나 답이 끊겼다(2026-12-28)."""
    seen = False

    def fix(_m: re.Match) -> str:
        nonlocal seen
        first, seen = not seen, True
        return f" [def#{term}]" if first else ""

    return _DEF_CITE.sub(fix, sentence)


def unknown_law(sentence: str, laws: set[str]) -> bool:
    """원문에도 법령 사전에도 없는 법 이름을 말했는가("소상공인 육성 및 지원에 관한 법률")."""
    known = [_LAW_SPACE.sub("", n) for n in laws]
    return any(not _LAW_SPACE.sub("", sentence[:m.end()]).endswith(tuple(known)) for m in _LAW_NAME.finditer(sentence))


def _emit(kind: str, **data) -> None:
    get_stream_writer()({"type": kind, **data})


def load_terms() -> dict[str, dict]:
    """로컬 법령 및 검수 자료에서 용어 정의를 읽는다."""
    from tools.graphrag import concepts_laws as C

    terms = json.loads(
        C.TERMS.read_text(encoding="utf-8")
    )
    review = json.loads(
        C.REVIEW.read_text(encoding="utf-8")
    )

    raw = {
        **terms["law_definitions_verbatim"],
        **C.law_definitions(),
    }

    laws, _, _, _ = C.laws()

    url = {
        n["name"]: n.get("source_url")
        for n in laws
        if n.get("label") == "ExternalLaw"
        and n.get("name")
    }

    _, _, by_label = C.concepts()

    out = {}

    for term, d in raw.items():
        r = (
            review["definitions"].get(term)
            or {"status": "미검수"}
        )

        out[term] = {
            "term": term,
            "law": d["law"],
            "article": d["article"],
            "text": d["text"],
            "law_url": url.get(d["law"]),
            "needs_review": r["status"] != "확인",
            "review_status": r["status"],
            "delegated_basis": r.get("delegated_basis") or [],
            "concept": by_label.get(term),
        }

    return out


def find_term(
    question: str,
    terms: dict[str, dict],
) -> str | None:
    """공백을 제외한 기준으로 질문에 포함된 가장 긴 용어를 찾는다."""
    q = _WHITESPACE.sub("", question or "")

    if not q:
        return None

    best: str | None = None
    best_length = 0

    for term in terms:
        normalized = _WHITESPACE.sub("", term)
        length = len(normalized)

        if length <= best_length:
            continue

        if normalized in q:
            best = term
            best_length = length

    return best


def build_definition(
    router: LLMRouter | None,
    terms: Callable[[], dict[str, dict]],
):
    def emit_law(term: str, e: dict) -> None:
        _emit(
            "definition",
            agent="definition",
            notice_id=None,
            cond_id=None,
            term=term,
            concept=e.get("concept"),
            law=e["law"],
            article_no=e["article"],
            article_title=None,
            law_url=e.get("law_url"),
            needs_review=e["needs_review"],
            review_status=e["review_status"],
            delegated_basis=e["delegated_basis"],
            text=e["text"][:1500],
            broken=False,
        )

    def plain_answer(plain: list[dict]) -> dict:
        """사람이 쓴 풀이를 그대로 보인다(모델 없음)."""
        _emit("token", agent="definition", source="template", text=plain_terms.render(plain))
        return {
            "term": ", ".join(e["term"] for e in plain),
            "entry": None,
            "outcome": "answered",
            "tools_used": ["lookup_definition", "plain_term"],
        }

    async def n_lookup(s: DefState) -> dict:
        q = s.get("question", "")
        plain = plain_terms.asked(q) or plain_terms.compared(q)
        table = terms() if not plain or any(e.get("law") for e in plain) else {}
        if plain and not plain_terms.fresh(plain, table):
            plain = []  # 법령 원문이 없거나 풀이를 쓴 뒤 바뀌었다: 원문으로 설명한다
        if plain:
            for e in plain:
                if e.get("law"):
                    emit_law(e["term"], table[e["term"]])
            return plain_answer(plain)
        term = find_term(q, table)

        if term is None:
            plain = plain_terms.find(q)
            if plain:
                return plain_answer(plain)
            return {
                "term": None,
                "entry": None,
                "outcome": "held",
                "reason_code": "NO_DEFINITION",
                "tools_used": ["lookup_definition"],
            }

        e = table[term]

        emit_law(term, e)

        return {
            "term": term,
            "entry": e,
            "laws": sorted({d["law"] for d in table.values()}),
            "tools_used": ["lookup_definition"],
        }

    async def n_explain(s: DefState) -> dict:
        e = s["entry"]
        known = {f"def#{s['term']}"}
        laws = {e["law"], *s.get("laws", []), *re.findall(r"「([^」]+)」", f"{e['text']} {e['delegated_basis']}")}

        if router is None:
            _emit(
                "token",
                agent="definition",
                source="template",
                text=(
                    f"「{e['law']}」 {e['article']}의 "
                    "정의 원문을 위에 보여 드립니다. "
                    "해당 여부는 원문과 주관 기관에 "
                    "확인해 주세요."
                ),
            )

            return {
                "outcome": "degraded",
                "reason_code": "SERVICE_DEGRADED",
                "tools_used": ["explain_definition"],
            }

        ctx = {
            "용어": s["term"],
            "법령": e["law"],
            "조문": e["article"],
            "원문": e["text"][:3000],
            "위임": e["delegated_basis"],
        }

        messages = [
            {
                "role": "system",
                "content": DEF_SYSTEM,
            },
            {
                "role": "user",
                "content": (
                    f"<definition>"
                    f"{json.dumps(ctx, ensure_ascii=False)}"
                    f"</definition>\n"
                    f"질문: {s.get('question', '')}"
                ),
            },
        ]

        try:
            with llm_call_context(purpose="definition_answer_generate", agent="definition",
                                  call_site="definition.answer.open_stream"):
                h = await router.open_stream(
                    "answer",
                    messages,
                )
        except LLMError:
            h = None

        if h is None or h.degraded:
            _emit(
                "banner",
                code="SERVICE_DEGRADED",
                text=templates.render("SERVICE_DEGRADED"),
            )

            _emit(
                "token",
                agent="definition",
                source="template",
                text=(
                    f"「{e['law']}」 {e['article']}의 "
                    "정의 원문을 위에 보여 드립니다."
                ),
            )

            return {
                "outcome": "degraded",
                "reason_code": "SERVICE_DEGRADED",
                "tools_used": ["explain_definition"],
            }

        # 출력 가드: 정규식 → 출력 2층(모델 점검, 2026-12-11). 위반 문장과 그 뒤는 내보내지 않는다.
        blocked = None
        stream_error = None
        checker = output_checker(router, "definition")
        stats: dict[str, int] = {}
        shown = False

        async def sentences():
            buf, repeats = "", RepeatStop()
            async with aclosing(h.tokens()) as tokens:
                async for piece in tokens:
                    buf += piece
                    done, buf = split_sentences(buf)
                    for sent in done:
                        if repeats(sent):
                            return
                        if not unknown_law(sent, laws):  # 지어낸 법 이름은 그 문장만 뺀다
                            yield one_citation(sent, s["term"]) + " "
            if buf.strip() and not unknown_law(buf, laws):
                yield one_citation(buf, s["term"])

        try:
            async with aclosing(ordered_check(sentences(), lambda t: "garbled" if garbled(t) else sentence_guard(t, known, False), checker, stats)) as checked:
                async for sent, why in checked:
                    if why == "garbled":  # 깨진 글은 모델 장애로 보고 정의 원문만 남긴다
                        stream_error = why
                        break
                    if why:
                        blocked = why
                        break
                    _emit("token", agent="definition", text=sent)
                    shown = True
        except LLMError as e:
            stream_error = type(e).__name__

        if h.usage:
            _emit("usage", **h.usage)

        update: dict = {
            "outcome": "answered",
            "provider": h.provider,
            "fallback_depth": h.fallback_depth,
            "tools_used": ["explain_definition"],
        }
        if checker is not None:
            update["tools_used"] = ["explain_definition", "output_check:failed" if stats.get("failed") else "output_check"]
            if stats.get("failed"):
                update["failures"] = {**s.get("failures", {}), "output_check": f"unavailable:{stats['failed']}"}

        if not (shown or blocked or stream_error):  # 모든 문장이 빠졌다
            _emit("token", agent="definition", source="template",
                  text=f"「{e['law']}」 {e['article']}의 정의 원문을 위에 보여 드립니다. 해당 여부는 주관 기관에 확인해 주세요.")

        # 출력 가드 위반과 모델 장애를 구분한다.
        if blocked:
            _emit(
                "banner",
                code="OUTPUT_BLOCKED",
                text="설명 일부를 안전 문구로 바꿨습니다.",
            )

            _emit(
                "token",
                agent="definition",
                source="template",
                text=(
                    "정의 원문을 직접 확인해 주세요. "
                    "해당 여부는 주관 기관이 판단합니다."
                ),
            )

            update.update(
                reason_code="OUTPUT_BLOCKED",
                failures={
                    **s.get("failures", {}),
                    **update.get("failures", {}),
                    "output_guard": blocked,
                },
            )

        elif stream_error:
            _emit(
                "banner",
                code="SERVICE_DEGRADED",
                text=templates.render("SERVICE_DEGRADED"),
            )

            _emit(
                "token",
                agent="definition",
                source="template",
                text=(
                    "모델 설명이 중단되었습니다. "
                    "위에 표시된 정의 원문을 확인해 주세요. "
                    "해당 여부는 주관 기관에 확인해 주세요."
                ),
            )

            update.update(
                outcome="degraded",
                reason_code="SERVICE_DEGRADED",
                failures={
                    **s.get("failures", {}),
                    **update.get("failures", {}),
                    "explain": stream_error,
                },
            )

        return update

    async def n_finalize(s: DefState) -> dict:
        outcome = s.get("outcome") or "held"

        _emit(
            "done",
            outcome=outcome,
            reason_code=s.get("reason_code"),
            tools_used=s.get("tools_used", []),
            provider=s.get("provider"),
            fallback_depth=s.get("fallback_depth"),
            prompt_version=PROMPT_VERSION,
            disclaimer=templates.DISCLAIMER,
            term=s.get("term"),
            failures=s.get("failures", {}),
        )

        return {"outcome": outcome}

    g = StateGraph(DefState)

    g.add_node("lookup_definition", n_lookup)
    g.add_node("explain_definition", n_explain)
    g.add_node("finalize", n_finalize)

    g.add_edge(START, "lookup_definition")

    g.add_conditional_edges(
        "lookup_definition",
        lambda s: (
            "explain_definition"
            if s.get("entry")
            else "finalize"
        ),
    )

    g.add_edge("explain_definition", "finalize")
    g.add_edge("finalize", END)

    return g.compile()


async def run_definition(
    graph,
    request: dict[str, Any],
):
    state: DefState = {
        "question": request.get("question", ""),
        "tools_used": [],
        "failures": {},
    }

    async with aclosing(
        graph.astream(
            state,
            stream_mode="custom",
            config={"recursion_limit": 10},
        )
    ) as events:
        async for ev in events:
            yield ev
