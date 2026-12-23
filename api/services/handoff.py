"""채팅의 판단 유보·복구 실패를 사람 검수로 넘긴다(12-22 강사 피드백, 2026-12-23 팀장 결정).

- 받는 곳: 오류 제보와 같은 저장소와 화면(/admin/reports). 종류는 AUTO_HANDOFF다.
- 남기는 것은 공고 ID와 사유 코드뿐이다. 질문 글, 기업 조건, 사용자 ID는 남기지 않는다.
- 같은 공고·같은 사유가 아직 처리되지 않았으면 다시 넣지 않는다(장애가 길어도 목록이 넘치지 않게).
- 넘기지 못해도 답은 그대로 나간다. CHAT_HANDOFF=0이면 끈다.
"""
from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

log = logging.getLogger("jiwongak.handoff")
KIND = "AUTO_HANDOFF"
OPEN = {"NEW", "IN_REVIEW"}
REASONS = {
    "RECOVERY_FAILED": "모델이나 저장소 장애에서 복구하지 못해 답을 다 하지 못했습니다.",
    "OUTPUT_BLOCKED": "만든 답이 판정이나 근거와 어긋나 막혔습니다.",
    "NO_EVIDENCE": "공고 원문에서 근거를 찾지 못해 답을 유보했습니다. 원문이 빠졌는지 확인이 필요합니다.",
    "VERDICT_HELD": "본문 검수가 끝나지 않아 자격 판정을 유보했습니다.",
}
_lock = threading.Lock()


def enabled() -> bool:
    return os.getenv("CHAT_HANDOFF", "1") != "0"


class Watcher:
    """한 채팅 요청의 이벤트를 보고 넘길 사유를 고른다. 공고를 지목하지 않은 질문은 장애만 넘긴다."""

    def __init__(self, notice_id: str | None):
        self.notice_id = notice_id or ""
        self.verdict_held = False

    def see(self, ev: dict) -> None:
        if (ev.get("type") == "verdict" and self.notice_id and ev.get("notice_id") == self.notice_id
                and ev.get("verdict") == "NEEDS_CHECK" and "REQ_UNPARSED" in (ev.get("reasons") or [])):
            self.verdict_held = True

    def reasons(self, done: dict) -> list[str]:
        runs = done.get("runs") or []
        codes = {r.get("reason_code") for r in runs}
        out = []
        if done.get("outcome") in ("failed", "degraded"):
            out.append("RECOVERY_FAILED")
        if "OUTPUT_BLOCKED" in codes:
            out.append("OUTPUT_BLOCKED")
        # 다른 단계가 답했으면 근거 없음은 남은 문제가 아니다
        if self.notice_id and "NO_EVIDENCE" in codes and done.get("outcome") == "held" and not out:
            out.append("NO_EVIDENCE")
        if self.verdict_held:
            out.append("VERDICT_HELD")
        return out


def hand_off(store, notice_id: str, reasons: list[str], known: Callable[[str], bool]) -> bool:
    """남겼거나 이미 남아 있으면 True. 모르는 공고 ID는 남기지 않는다(사용자가 보낸 값이다)."""
    if not reasons or (notice_id and (len(notice_id) > 80 or not known(notice_id))):
        return False
    with _lock:
        have = {c for r in store.rows() if r.get("kind") == KIND and r.get("status", "NEW") in OPEN and r.get("notice_id") == notice_id
                for c in r.get("reason_codes") or []}
        new = [c for c in reasons if c not in have]
        if new:
            store.add(notice_id=notice_id, user_id=None, kind=KIND, message=" ".join(REASONS[c] for c in new), evaluation_id=None,
                      reason_codes=new)
    return True
