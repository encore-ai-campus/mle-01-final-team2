"""임시 통과: 본문 요건을 아직 사람이 검수하지 않아서만 '확인 필요'인 공고를 '조건 충족'으로 임시로 올린다.

사용자 결정(2026-12-09, 팀 검토 전): 중간발표(2026-12-10) 동안 검수 전 공고도 판정 결과를 보이고, 발표 뒤에 검수한다.

- 평가기 규칙(`evaluator.py`)은 바꾸지 않는다. 평가 결과를 받은 뒤 여기서만 올린다. 끄면 원래 판정 그대로다
- 켜기: 환경변수 `PROVISIONAL_PASS_UNREVIEWED=1`(서버 `.env`, 바꾼 뒤 배포 재실행). 기본은 꺼짐
- 올리는 경우는 하나뿐이다. 판정이 NEEDS_CHECK이고 사유가 `REQ_UNPARSED` 하나뿐일 때다
  - 구조화 조건은 모두 충족했고, 본문을 검수하지 않았다는 것만 걸린 경우다
  - 조건 불충족·모름·검수 뒤 원문 변경(REVIEW_STALE) 같은 다른 사유가 하나라도 있으면 그대로 둔다
- 표시: `verdict=ELIGIBLE`, `provisional=true`, `verdict_before=NEEDS_CHECK`
  - 사유에는 `REQ_UNPARSED`를 남기고 `PROVISIONAL_PASS`를 더한다
  - 그래서 화면·로그·평가에서 임시 통과를 따로 골라낼 수 있다
  - 발표 뒤 검수할 대상은 요건 검수 큐의 미검수 공고와 같다
- 확인한 조건 하한(2026-12-13 추가, 팀 검토 전): `PROVISIONAL_PASS_MIN_SATISFIED=N`이면 사용자 입력으로 '충족'이 확인된
  구조화 조건이 N개 이상일 때만 올린다. 기본 0은 예전과 같다. 1로 두면 구조화 조건이 하나도 없는 공고(아무것도 확인하지 않은
  공고)는 '확인 필요'로 남는다. 영향 측정: tools/measure_provisional_impact.py
- 표시 방식(2026-12-16 추가, 사용자 결정·팀 검토 전, 동료 47건 평가 뒤 B안): `PROVISIONAL_PASS_MODE=label`이면 판정을 올리지 않는다.
  같은 대상에 `verdict=NEEDS_CHECK` 그대로 `structure_ok=true`와 사유 `STRUCTURE_OK`만 붙인다
  (화면: "구조 조건은 맞음, 본문 확인 필요"). 틀린 '신청 가능'을 만들지 않는다. 기본 `pass`는 예전과 같다
"""
from __future__ import annotations

import os

from .evaluator import ELIGIBLE, NEEDS_CHECK, SAT

ENV = "PROVISIONAL_PASS_UNREVIEWED"
MIN_ENV = "PROVISIONAL_PASS_MIN_SATISFIED"
REASON = "PROVISIONAL_PASS"
MODE_ENV = "PROVISIONAL_PASS_MODE"
LABEL_REASON = "STRUCTURE_OK"
_TRUE = ("1", "true", "yes", "on")


def enabled(env: dict | None = None) -> bool:
    return (env if env is not None else os.environ).get(ENV, "").strip().lower() in _TRUE


def min_satisfied(env: dict | None = None) -> int:
    raw = (env if env is not None else os.environ).get(MIN_ENV, "").strip()
    return int(raw) if raw.isdigit() else 0


def mode(env: dict | None = None) -> str:
    """pass(기본: 조건 충족으로 올림) 또는 label(확인 필요 그대로 두고 표시만)."""
    raw = (env if env is not None else os.environ).get(MODE_ENV, "").strip().lower()
    return "label" if raw == "label" else "pass"


def satisfied_count(r: dict) -> int:
    """사용자 입력으로 충족이 확인된 구조화 조건 수."""
    return sum(1 for c in r.get("conditions") or [] if getattr(c, "status", None) == SAT or (isinstance(c, dict) and c.get("status") == SAT))


def eligible_for(r: dict, min_sat: int = 0) -> bool:
    """켜져 있으면 임시 통과로 올릴 결과인가(사유가 본문 미검수 하나뿐인 확인 필요 + 확인한 조건이 하한 이상)."""
    return (r.get("verdict") == NEEDS_CHECK and list(r.get("reasons") or []) == ["REQ_UNPARSED"]
            and satisfied_count(r) >= min_sat)


def apply(r: dict, env: dict | None = None) -> dict:
    """평가 결과 하나에 임시 통과를 적용한다. 꺼져 있거나 대상이 아니면 그대로 돌려준다(원본은 바꾸지 않는다)."""
    if not enabled(env) or not eligible_for(r, min_satisfied(env)):
        return r
    if mode(env) == "label":
        return {**r, "structure_ok": True, "reasons": [*r["reasons"], LABEL_REASON]}
    return {**r, "verdict": ELIGIBLE, "provisional": True, "verdict_before": NEEDS_CHECK,
            "reasons": [*r["reasons"], REASON]}


def targets(engine) -> list[dict]:
    """임시 통과가 걸릴 수 있는 공고 목록(모집 중이고 공고 전체 검수가 아닌 공고). 발표 뒤 검수할 목록이다.

    실제로 올라가는지는 프로필마다 다르다(구조화 조건을 다 충족해야 한다). 여기서는 대상이 될 수 있는 공고만 모은다."""
    out = []
    for n in engine.notices:
        if not engine.is_listed(n) or n.get("text_requirements") == "reviewed":
            continue
        out.append({"notice_id": n["notice_id"], "title": n.get("title"), "source": n.get("source"),
                    "deadline": n.get("deadline"), "text_requirements": n.get("text_requirements")})
    return out


def main(argv: list[str] | None = None) -> int:
    """기록 남기기: 임시 통과를 켤 때 대상 공고 목록을 파일로 남긴다.

    python -m tools.graphrag.provisional --out data/reviews/provisional/targets_20261209.jsonl"""
    import argparse
    import json
    import time
    from pathlib import Path

    from .engine import Engine

    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rows = targets(Engine())
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    summary = {"targets": len(rows), "out": str(out), "enabled_now": enabled(), "made_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
