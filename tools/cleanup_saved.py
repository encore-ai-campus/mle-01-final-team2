#!/usr/bin/env python3
"""마감이 지난 관심 공고를 정리한다(2026-12-16 사용자 결정, 팀 검토 전).

지우는 것: 신청 단계가 '저장'(stage NULL·saved) 또는 '준비 중'(preparing)이고, 마감일이 오늘(KST)보다 GRACE_DAYS일 넘게 지난 관심 공고.
지우지 않는 것:
- 제출 완료·선정·미선정(submitted·selected·rejected): 결과 기록이라 사용자가 직접 뺀다
- 마감일이 없는 공고(상시·미정), 공고 데이터에 없는 공고(마감일을 모름)
- 마감 연장을 생각해 마감 당일이 아니라 GRACE_DAYS(30일) 뒤에 지운다

saved_notices 행만 지운다(user_id·notice_id로 한 행씩). 다른 표·컬럼은 건드리지 않는다.
공고 마감일은 정리층(data/cleaned/LATEST + 마감 보관, tools/graphrag/cleaned.py)에서 읽는다.

사용:
  python tools/cleanup_saved.py            # 기본 --dry-run: 지울 건수만 보여 준다(아무것도 지우지 않음)
  python tools/cleanup_saved.py --apply    # 실제로 지운다
화면에는 건수만 찍는다. 사용자 ID·공고 ID·키 값은 찍지 않는다.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.repositories.supabase_rest import SupabaseRest  # noqa: E402

KST = timezone(timedelta(hours=9))
GRACE_DAYS = 30
CLEANABLE = {None, "saved", "preparing"}  # 이 단계만 자동으로 지운다
MIN_NOTICES = 100  # 공고 데이터가 이보다 적으면 마감일을 믿지 않고 멈춘다(데이터가 덜 깔린 환경에서 잘못 지우지 않게)


def _deadline(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def plan_cleanup(rows: list[dict], deadlines: dict[str, date | None], today: date, grace: int = GRACE_DAYS) -> tuple[list[dict], Counter]:
    """지울 행과 이유별 건수. rows = saved_notices 행(user_id·notice_id·stage)"""
    drop, why = [], Counter()
    cut = today - timedelta(days=grace)
    for r in rows:
        stage = r.get("stage")
        if stage not in CLEANABLE:
            why["keep_result"] += 1
            continue
        if r["notice_id"] not in deadlines:
            why["keep_unknown_notice"] += 1
            continue
        d = deadlines[r["notice_id"]]
        if d is None:
            why["keep_no_deadline"] += 1
        elif d < cut:
            drop.append(r)
            why["drop"] += 1
        else:
            why["keep_not_yet"] += 1
    return drop, why


def load_deadlines() -> dict[str, date | None]:
    from tools.graphrag import cleaned

    if not cleaned.available():
        raise SystemExit("정리층 공고(data/cleaned/LATEST)가 없다")
    return {r["notice_id"]: _deadline(r.get("application_end")) for r in cleaned.raw_rows()}


def read_saved(db: SupabaseRest) -> list[dict]:
    return db.select("saved_notices", "user_id,notice_id,stage", order="created_at.asc")  # select가 1000행씩 나눠 읽는다


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="지울 건수만 보여 준다(기본)")
    g.add_argument("--apply", action="store_true", help="실제로 지운다")
    ap.add_argument("--grace-days", type=int, default=GRACE_DAYS, help=f"마감 뒤 며칠 지나면 지울지(기본 {GRACE_DAYS})")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.grace_days < 7:
        print("--grace-days는 7 이상이어야 한다(마감 연장 공고를 지우지 않게)")
        return 1
    from dotenv import dotenv_values

    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    db = SupabaseRest.from_env(env)
    if db is None:
        print("SUPABASE_URL·SUPABASE_SECRET_KEY가 없다")
        return 1
    deadlines = load_deadlines()
    if len(deadlines) < MIN_NOTICES:
        print(f"공고 데이터가 {len(deadlines)}건뿐이라 멈춘다(마감일을 믿을 수 없다)")
        return 1
    today = datetime.now(KST).date()
    rows = read_saved(db)
    drop, why = plan_cleanup(rows, deadlines, today, a.grace_days)
    print(f"== 관심 공고 {len(rows)}행 · 마감 {a.grace_days}일 지난 저장·준비 중 {len(drop)}행", dict(why))
    if not a.apply:
        print("== --dry-run: 지우지 않았다")
        return 0
    failed = 0
    for r in drop:
        try:
            db.delete("saved_notices", {"user_id": f"eq.{r['user_id']}", "notice_id": f"eq.{r['notice_id']}"})
        except Exception:  # noqa: BLE001 - 한 행 실패는 세고 다음 행으로
            failed += 1
    print(f"== 지움 {len(drop) - failed}행, 실패 {failed}행")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
