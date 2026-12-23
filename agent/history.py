"""대화 이력(최근 몇 턴)과 지시어 해소. 규칙만 쓴다(모델 호출을 더하지 않는다).

- clean_history: 요청의 history를 정리한다. 최근 MAX_TURNS개 메시지만, 글자 수 상한, 사용자 턴에도 입력 가드를 걸어
  걸린 턴은 버린다(질문과 같은 가드). 비었으면 빈 목록.
- resolve_references: "그 공고 마감은?", "거기 신청 방법은?"처럼 앞 대화의 공고를 가리키면 그 공고 id를 돌려준다.
  화면이 보낸 last_notice_ids를 먼저 쓰고, 없으면 앞 답변의 인용 표시([공고id#구역])에서 뽑는다.
  후보가 여럿이면 첫 번째(상위) 공고 하나만 고른다(2026-12-01, 팀 검토 전: 여러 공고로 범위를 잡으면 검색 1위 청크의
  공고로 답해 사용자가 생각한 공고와 어긋났다). "두 번째 공고", "2번"처럼 순서를 말하면 그 순서의 공고를 고른다.
  reference_detail은 고른 방식(single·first·ordinal)과 후보 수를 함께 돌려준다(답변에 '어느 공고 기준인지' 밝힐 때 쓴다).
- 쓰는 곳은 셋뿐이다: 오케스트레이터 계획·경로(규칙·모델 분류 입력), 지시어 해소(notice_qa 검색 범위), notice_qa 질의 재작성.
  history가 없으면 전과 똑같이 동작한다.
설계 근거: docs/reviews/REVIEW_수업자료_적용검토_v0.1.md 1위(day18 대화 기억).
"""
from __future__ import annotations

import re

from .guards import CITATION, input_guard

MAX_TURNS = 6        # 메시지 수(사용자·도우미 한 쌍 = 1턴, 최근 3턴)
MAX_TEXT = 500       # 메시지당 글자 수 상한
MAX_REF_IDS = 3      # (예전 값, 호환용) 지금은 지시어가 공고 하나만 고른다

# 앞 대화의 공고를 가리키는 말. '해당'은 '해당하나요'(판정 말투)와 가르려고 뒤에 공고·사업이 올 때만 본다
REFERENCE = re.compile(r"(?<![가-힣])(그|이|저|위|앞|방금)\s*(공고|사업|지원\s*사업|프로그램)|해당\s*(공고|사업|지원\s*사업)|거기|그거|그것|(?<![가-힣])그\s*곳")
_REF_WITH_PARTICLE = re.compile(f"(?:{REFERENCE.pattern})(?:에서는|에서|에는|은|는|이|가|의|에|서|로)?")
# 이어 묻는 말투(지시어가 없어도 앞 질문을 이어받는다고 볼 근거). 재작성에서만 쓴다
# 순서로 가리키는 말: "두 번째 공고", "2번째", "2번 공고", "첫 공고", "마지막 공고". 숫자+'번'만 있으면 횟수일 수 있어 뒤에 공고·사업·카드나 조사가 와야 한다
_ORD_WORDS = {"첫": 1, "첫째": 1, "한": 1, "두": 2, "둘째": 2, "세": 3, "셋째": 3, "네": 4, "넷째": 4, "다섯": 5, "다섯째": 5}
ORDINAL = re.compile(r"(?<![가-힣0-9])(?:(첫째|둘째|셋째|넷째|다섯째|첫|두|세|네|다섯|[1-9])\s*번\s*째|(첫|마지막)\s*(?:공고|사업|카드|거|것)"
                     r"|([1-9])\s*번(?=\s*(?:공고|사업|카드)|\s*(?:거|것)(?![가-힣])|(?:은|는|의|에서|이|도)(?![가-힣])"
                     r"|\s+(?:마감|서류|자격|대상|기간|일정|문의)))")
FOLLOWUP = re.compile(r"^\s*(그럼|그러면|그리고|그건|그러니까|또|추가로)")


def clean_history(history: list[dict] | None) -> list[dict]:
    """[{role: user|assistant, text}] → 최근 MAX_TURNS개, 글자 수 상한, 입력 가드에 걸린 사용자 턴은 버린다."""
    out: list[dict] = []
    for t in (history or [])[-MAX_TURNS:]:
        if not isinstance(t, dict):
            continue
        role, text = t.get("role"), str(t.get("text") or "").strip()[:MAX_TEXT]
        if role not in ("user", "assistant") or not text:
            continue
        if role == "user" and input_guard(text):
            continue  # 개인정보·지시 주입 등이 섞인 앞 질문은 쓰지 않는다(사유·원문은 남기지 않음)
        out.append({"role": role, "text": text})
    return out


def last_user(history: list[dict] | None) -> str | None:
    """가장 최근 사용자 질문(정리된 history 기준)."""
    return next((t["text"] for t in reversed(history or []) if t.get("role") == "user"), None)


def ordinal_index(question: str) -> int | None:
    """순서 지시("두 번째 공고" → 1, "마지막 공고" → -1)의 0부터 세는 위치. 없으면 None."""
    m = ORDINAL.search(question or "")
    if not m:
        return None
    word = m.group(1) or m.group(2) or m.group(3)
    if word == "마지막":
        return -1
    n = int(word) if word.isdigit() else _ORD_WORDS.get(word)
    return n - 1 if n else None


def has_reference(question: str) -> bool:
    return bool(REFERENCE.search(question or "")) or ordinal_index(question) is not None


def is_followup(question: str) -> bool:
    return has_reference(question) or bool(FOLLOWUP.search(question or ""))


def strip_references(question: str) -> str:
    """검색 질의용: 지시어를 뗀다("그 공고 마감은?" → "마감은?")."""
    out = re.sub(r"\s+", " ", _REF_WITH_PARTICLE.sub(" ", question or "")).strip()
    return out if out.strip(" ?？.") else (question or "")


def cited_notice_ids(history: list[dict] | None) -> list[str]:
    """가장 최근 도우미 답변의 인용 표시([공고id#구역])에서 공고 id를 순서대로 뽑는다."""
    for t in reversed(history or []):
        if t.get("role") != "assistant":
            continue
        ids = list(dict.fromkeys(c.split("#", 1)[0] for c in CITATION.findall(t.get("text", ""))))
        if ids:
            return ids
    return []


def reference_detail(question: str, history: list[dict] | None, last_notice_ids: list[str] | None,
                     notice_id: str | None = None) -> dict | None:
    """지시어 해소 결과. {"ids": [고른 공고 하나], "how": single|first|ordinal, "position": 1부터, "candidates": 후보 수}.
    - 후보가 하나면 single, 여럿이면 첫 번째(상위) 공고를 고르고 first, 순서를 말했으면 그 순서(ordinal).
    - 순서가 후보 수를 넘으면 고르지 않는다(None). 공고를 직접 지목했거나 가리킬 게 없어도 None."""
    if notice_id or not has_reference(question):
        return None
    ids = [i for i in dict.fromkeys(x.strip() for x in (last_notice_ids or []) if isinstance(x, str)) if i]
    cands = ids or cited_notice_ids(history)
    if not cands:
        return None
    k = ordinal_index(question)
    if k is not None:
        if k >= len(cands):
            return None
        pos = len(cands) - 1 if k < 0 else k
        return {"ids": [cands[pos]], "how": "ordinal", "position": pos + 1, "candidates": len(cands)}
    return {"ids": [cands[0]], "how": "single" if len(cands) == 1 else "first", "position": 1, "candidates": len(cands)}


def resolve_references(question: str, history: list[dict] | None, last_notice_ids: list[str] | None,
                       notice_id: str | None = None) -> list[str]:
    """질문이 앞 대화의 공고를 가리키면 그 공고 id 하나를 담은 목록(후보가 여럿이면 첫 번째, 순서를 말했으면 그 순서).
    공고를 직접 지목했거나 가리킬 게 없으면 빈 목록."""
    d = reference_detail(question, history, last_notice_ids, notice_id)
    return d["ids"] if d else []


def contextual_query(question: str, history: list[dict] | None, scoped: bool) -> str:
    """질의 재작성의 입력. 지시어를 떼고, 범위가 정해지지 않은 이어 묻기면 앞 사용자 질문을 덧붙인다.
    history가 없으면 질문 그대로."""
    if not history:
        return question
    prev = last_user(history)
    base = strip_references(question) if has_reference(question) else question
    if prev and not scoped and is_followup(question):
        return f"{base} {prev}"
    return base
