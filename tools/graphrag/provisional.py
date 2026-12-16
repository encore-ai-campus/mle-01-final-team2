"""임시 통과 정책.

- 환경변수 `PROVISIONAL_PASS_UNREVIEWED=1`은 기존 호출 경로와의 호환을 위해 유지한다.
- 로컬 안전 결정에 따라 `pass` 모드의 임시 승격은 중단 상태로 유지한다.
- 원격 `label` 모드는 구조 조건이 확인된 경우 `NEEDS_CHECK`를 유지하면서 표시만 추가한다.
- `REQ_UNPARSED`는 본문 자격·제외요건 미검수 차단이며, 이를 임시 통과로 우회하지 않는다.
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
    """pass(승격 중단) 또는 label(NEEDS_CHECK를 유지하고 표시만)."""
    raw = (env if env is not None else os.environ).get(MODE_ENV, "").strip().lower()
    return "label" if raw == "label" else "pass"


def satisfied_count(r: dict) -> int:
    """사용자 입력으로 충족이 확인된 구조화 조건 수."""
    return sum(1 for c in r.get("conditions") or [] if getattr(c, "status", None) == SAT or (isinstance(c, dict) and c.get("status") == SAT))


def _condition_status(condition) -> str | None:
    value = condition.get("status") if isinstance(condition, dict) else getattr(condition, "status", None)
    return str(value).upper() if value is not None else None


def _condition_strength(condition) -> str | None:
    value = condition.get("strength") if isinstance(condition, dict) else getattr(condition, "strength", None)
    return str(value).lower() if value is not None else None


def eligible_for(r: dict, min_sat: int = 0) -> bool:
    """로컬 안전 결정에 따라 임시 승격은 허용하지 않는다."""
    del min_sat  # Retained for compatibility with callers and the environment setting.
    if r.get("verdict") != NEEDS_CHECK:
        return False
    if "REQ_UNPARSED" in list(r.get("reasons") or []):
        return False
    if any(_condition_status(c) == "UNSATISFIED" and _condition_strength(c) == "hard"
           for c in r.get("conditions") or []):
        return False
    return False


def _label_eligible_for(r: dict, min_sat: int = 0) -> bool:
    """구조 조건만 표시할 수 있는 결과인지 검사한다. 이 검사는 판정을 승격하지 않는다."""
    return (r.get("verdict") == NEEDS_CHECK
            and list(r.get("reasons") or []) == ["REQ_UNPARSED"]
            and satisfied_count(r) >= min_sat
            and not any(_condition_status(c) == "UNSATISFIED" and _condition_strength(c) == "hard"
                        for c in r.get("conditions") or []))


def apply(r: dict, env: dict | None = None) -> dict:
    """호환용 호출 인터페이스. pass에서는 승격하지 않고 label에서는 표시만 추가한다."""
    if not enabled(env):
        return r
    if mode(env) == "label":
        if not _label_eligible_for(r, min_satisfied(env)):
            return r
        return {**r, "structure_ok": True, "reasons": [*r["reasons"], LABEL_REASON]}
    if not eligible_for(r, min_satisfied(env)):
        return r
    return {**r, "verdict": ELIGIBLE, "provisional": True, "verdict_before": NEEDS_CHECK,
            "reasons": [*r["reasons"], REASON]}


def targets(engine) -> list[dict]:
    """모집 중이며 공고 전체 검수가 끝나지 않은 공고 목록을 반환한다."""
    out = []
    for n in engine.notices:
        if not engine.is_listed(n) or n.get("text_requirements") == "reviewed":
            continue
        out.append({"notice_id": n["notice_id"], "title": n.get("title"), "source": n.get("source"),
                    "deadline": n.get("deadline"), "text_requirements": n.get("text_requirements")})
    return out


def main(argv: list[str] | None = None) -> int:
    """향후 검수를 위한 미완료 공고 목록을 기록한다.

    python -m tools.graphrag.provisional --out data/reviews/provisional/targets.jsonl"""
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
