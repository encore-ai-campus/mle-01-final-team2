"""공고 한 줄 요약(지원 규모·대상·신청 방법). 마감 알림 메일(tools/send_alerts.py)이 쓴다.

웹 공고 상세 '한눈에 보기'(web/lib/summary.ts)와 같은 규칙이다: 모델 없이 정리층 글에서 뽑고, 못 찾으면 비운다(지어내지 않는다).
2026-12-03 사용자 결정(팀 검토 전).
"""
from __future__ import annotations

import re

UNIT = {"억": 100_000_000, "천만": 10_000_000, "백만": 1_000_000, "만": 10_000, "": 1}
MONEY = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(억|천만|백만|만)?\s*(?:(\d[\d,]*)\s*(천만|백만|만))?\s*원")


def max_amount(text: str | None) -> str | None:
    """글에서 가장 큰 금액 표기. 1만 원 미만(수수료·단가)과 1조 원 이상(총예산 오인)은 버린다."""
    best: tuple[float, str] | None = None
    for m in MONEY.finditer(text or ""):
        won = float(m[1].replace(",", "")) * UNIT[m[2] or ""]
        if m[3]:
            won += float(m[3].replace(",", "")) * UNIT[m[4] or ""]
        if 10_000 <= won < 1e12 and (best is None or won > best[0]):
            best = (won, re.sub(r"\s+", " ", m[0]).strip())
    return best[1] if best else None


def first_line(text: str | None, n: int = 70) -> str | None:
    """첫 의미 있는 줄(머리 기호·번호를 떼고 최대 n자). 표 줄(|)은 건너뛴다."""
    for raw in (text or "").splitlines():
        line = re.sub(r"^[\s\-–•·※☞○●□■▶>#*]+", "", raw)
        line = re.sub(r"^(\d{1,2}|[가-하])\s*[.)]\s*", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) >= 6 and not line.startswith("|"):
            return line if len(line) <= n else line[:n] + "…"
    return None


def summary_lines(n: dict) -> list[str]:
    """메일용 요약 줄. 정리층 공고 행(support_text·eligibility_text·apply_method_text)에서 뽑는다."""
    out = []
    amount = max_amount(n.get("support_text"))
    support = f"최대 {amount}(원문 확인)" if amount else first_line(n.get("support_text"))
    if support:
        out.append(f"지원: {support}")
    if target := first_line(n.get("eligibility_text")):
        out.append(f"대상: {target}")
    if method := first_line(n.get("apply_method_text")):
        out.append(f"신청: {method}")
    return out
