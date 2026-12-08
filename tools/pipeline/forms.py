#!/usr/bin/env python3
"""신청 양식만 한 번 동기화한다(2026-12-08 사용자 결정, 팀 검토 전). 서버에 양식 원본이 아직 없을 때(첫 배포·시연 전) 쓴다.

매일 파이프라인(tools/pipeline/daily.py)의 양식 단계와 같다: 첨부 분류 → 새 양식만 받기 → 항목 뽑기 → 마감 공고 양식 지우기.
수집은 하지 않고 지금 있는 기업마당 원본(data/bizinfo/raw/LATEST)으로 한다. 끝나면 API를 다시 띄워야 새 양식 목록이 보인다
(deploy/aws/forms_sync.sh가 한다).

  python -m tools.pipeline.forms
종료 코드: 0 성공, 1 양식 단계 실패(어제 양식 목록 그대로)
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

from tools.pipeline.daily import BIZ, KST, RUNS, Run, _read, update_forms


def main() -> int:
    run = Run(RUNS / f"{datetime.now(KST):%Y%m%d_%H%M%S}_forms")
    raw = _read(BIZ / "raw" / "LATEST")
    if not raw:
        run.step("forms", "fail", reason="기업마당 원본(data/bizinfo/raw/LATEST)이 없다")
        return 1
    update_forms(run, raw)
    try:
        from tools.prune_form_files import prune

        r = prune(apply=True)
        run.step("form_files_prune", "ok", **{k: r[k] for k in ("closed_notices_with_forms", "removed", "bytes")})
    except Exception as e:  # noqa: BLE001
        run.step("form_files_prune", "warn", error=type(e).__name__)
    ok = all(s["status"] == "ok" for s in run.steps if s["step"].startswith("forms_")) and len(run.steps) >= 3
    (run.out / "report.json").write_text(json.dumps({"steps": run.steps, "ok": ok}, ensure_ascii=False, indent=1), encoding="utf-8")
    run.say("양식 동기화 " + ("완료" if ok else "실패(어제 양식 목록 그대로)"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
