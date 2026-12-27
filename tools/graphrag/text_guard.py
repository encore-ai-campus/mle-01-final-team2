"""공고 문구 지문(fingerprint)과 '세부 사업별 상이' 표시.

- eligibility_sha256: 신청 자격 문구에서 공백을 모두 뺀 뒤 sha256. 검수한 조건(gold_bridge)은 검수 당시 원문의 지문이
  지금 공고의 지문과 같을 때만 쓴다. 다르면 공고가 바뀐 것이라 검수 조건을 쓰지 않고 review_stale로 표시한다
- scope_varies: 자격 문구·본문에 '세부 사업별 상이', '트랙별 다름', '…트랙' 같은 말이 있으면 True. 구조화 필드(업력 옵션 등)가
  세부 사업을 합친 값일 수 있어 hard 불충족이어도 바로 빼지 않고 확인 필요(NEEDS_CHECK)로 둔다(`evaluator.RuleOptions.f1_scope_varies`)
- age_mismatch: K-Startup 업력 선택지(biz_enyy)와 자격 문구·본문의 업력 문구가 어긋나 보이면 그 문구. 선택지에 없는 예비창업자 허용,
  선택지로 못 나타내는 하한("업력 1년 이상"), 선택지 최댓값보다 긴 상한("창업 10년 이내")일 때다. 이때만 검수 전 API 업력 불충족을
  확인 필요로 둔다(G-1 조건부 soft, 사용자 결정 2026-12-01, 팀 검토 전, `evaluator.RuleOptions.g1_kstartup_age_unreviewed`)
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


_AGE_CTX = r"(?:업력|창업|설립|개업|사업\s*개시(?:일)?(?:로부터)?)"
# 둘째 부정은 '예비창업자, 개인사업자 및 법인설립 예정 기업은 신청 불가'처럼 다른 대상과 함께 늘어놓은 제외 문구다
PRE_RE = re.compile(r"예비\s*창업자(?![^\n]{0,12}(?:제외|불가|신청\s*(?:불가|할\s*수\s*없)))"
                    r"(?!(?:(?!가능|포함|허용|또는|혹은|단,|다만)[^\n.()※|]){0,40}?(?:신청|지원|참여)\s*(?:이|은|을)?\s*(?:불가|할\s*수\s*없)(?![^\n]{0,40}가능))")
LOWER_RE = re.compile(_AGE_CTX + r"[^\n\d]{0,12}(\d+)\s*년\s*(?:이상|초과|경과)")
UPPER_RE = re.compile(_AGE_CTX + r"[^\n\d]{0,12}(\d+)\s*년\s*(?:이내|미만|이하|이\s*지나지\s*(?:아니|않))")


def age_mismatch_hit(options_raw: str | None, *texts: str | None) -> str | None:
    """업력 선택지와 어긋나 보이는 첫 문구. 선택지를 못 읽거나 어긋남이 없으면 None."""
    opts = [t.strip() for t in (options_raw or "").split(",") if t.strip()]
    years = [int(m.group(1)) for o in opts if (m := re.match(r"(\d+)년", o))]
    if not opts:
        return None
    for t in texts:
        t = t or ""
        if "예비창업자" not in opts and (m := PRE_RE.search(t)):
            return m.group(0)
        if m := LOWER_RE.search(t):
            return m.group(0)
        for m in UPPER_RE.finditer(t):
            if years and int(m.group(1)) > max(years):
                return m.group(0)
    return None


def varies_hit(*texts: str | None) -> str | None:
    """처음 걸린 '세부 사업별 상이' 문구. 없으면 None."""
    for t in texts:
        m = VARIES_RE.search(t or "")
        if m:
            return m.group(0)
    return None
