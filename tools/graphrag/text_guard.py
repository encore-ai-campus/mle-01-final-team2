"""공고 문구 지문(fingerprint)과 '세부 사업별 상이' 표시.

- eligibility_sha256: 신청 자격 문구에서 공백을 모두 뺀 뒤 sha256. 검수한 조건(gold_bridge)은 검수 당시 원문의 지문이
  지금 공고의 지문과 같을 때만 쓴다. 다르면 공고가 바뀐 것이라 검수 조건을 쓰지 않고 review_stale로 표시한다
- scope_varies: 자격 문구·본문에 '세부 사업별 상이', '트랙별 다름', '…트랙' 같은 말이 있으면 True. 구조화 필드(업력 옵션 등)가
  세부 사업을 합친 값일 수 있어 hard 불충족이어도 바로 빼지 않고 확인 필요(NEEDS_CHECK)로 둔다(`evaluator.RuleOptions.f1_scope_varies`)
- 사용자 결정(2026-11-29, 팀 검토 전). 참고 저장소(SKN32-FINAL-1TEAM)의 varies 표시·지문 검사를 우리 구조에 맞게 옮겼다
"""
from __future__ import annotations

import hashlib
import re

_WS = re.compile(r"\s+")
VARIES_RE = re.compile(
    r"(?:세부\s*사업|사업|트랙|유형|분야|과제|프로그램|과정|부문)\s*별\s*(?:로\s*)?(?:상이|다름|다르|별도|구분|차등)"
    r"|(?:사업|트랙|과정|분야|프로그램|부문)\s*(?:에|의\s*경우에?)\s*한(?:함|하여|해)"
    r"|(?:일반|딥테크|글로벌|[0-9①-⑨])\s*트랙")


def fingerprint(text: str | None) -> str | None:
    """공백을 뺀 문구의 sha256. 문구가 비면 None(비교하지 않는다)."""
    t = _WS.sub("", text or "")
    return hashlib.sha256(t.encode("utf-8")).hexdigest() if t else None


def varies_hit(*texts: str | None) -> str | None:
    """처음 걸린 '세부 사업별 상이' 문구. 없으면 None."""
    for t in texts:
        m = VARIES_RE.search(t or "")
        if m:
            return m.group(0)
    return None
