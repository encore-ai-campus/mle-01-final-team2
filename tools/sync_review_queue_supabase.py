#!/usr/bin/env python3
"""요건 검수 큐 파일(data/reviews/requirements/queue.jsonl)을 Supabase `review_queue` 표에 맞춘다(2026-11-30 사용자 결정·팀 검토 전).

`requirement_review_queue.py build`가 큐 파일을 다시 만든 뒤에 돌린다. 검수한 내용은 지우지 않는다.
- 표에 없는 공고: 새로 넣는다
- 표에 있고 아직 손대지 않은 공고(UNREVIEWED): 파일 내용으로 바꾼다(원문·구역·사전 채움·우선순위)
- 표에 있고 작업 중·검수 완료(NEEDS_REVIEW·VERIFIED): 검수 내용은 두고 화면 정보·우선순위만 바꾼다.
  원문 해시가 달라졌으면 `stale_source=true`로 표시한다(원문이 바뀌어 다시 봐야 함)
- 파일에 없는 공고는 표에서 지우지 않는다(검수 기록 보존). 건수만 알려 준다
- `--changed`(월요일 매일 실행만 빼고 모두): 지난번에 쓴 내용과 같은 행은 건너뛴다(2026-12-27). 쓴 내용의 해시를 `notice_meta.sync_sha`에 둔다.
  순위(priority_rank)는 공고 하나만 늘어도 모두 밀리므로 비교에서 뺀다. 월요일 05:30 실행만 전체를 다시 써서 순위까지 맞춘다(2026-12-29. tools/pipeline/daily.py full_sync_day)

사용:
  python tools/sync_review_queue_supabase.py           # 바꿀 건수만 보여 준다(쓰지 않음)
  python tools/sync_review_queue_supabase.py --push    # .env의 SUPABASE_URL·SUPABASE_SECRET_KEY로 쓴다
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.repositories.review_queue_supabase import TABLE, to_db
from api.repositories.supabase_rest import SupabaseRest, chunks
from tools.requirement_review_queue import QUEUE, read_jsonl

BATCH = 200


def _signed(vals: dict) -> dict:
    """쓸 값에 내용 해시를 붙인다. 순위는 뺀다."""
    body = json.dumps({k: v for k, v in vals.items() if k != "priority_rank"}, ensure_ascii=False, sort_keys=True, default=str)
    return {**vals, "notice_meta": {**vals["notice_meta"], "sync_sha": hashlib.sha256(body.encode()).hexdigest()[:16]}}


def plan(file_rows: list[dict], existing: list[dict], changed_only: bool = False) -> dict:
    have = {r["notice_id"]: r for r in existing}
    insert, replace, touch, same = [], [], [], 0
    for r in file_rows:
        cur = have.get(r["notice_id"])
        if cur is None:
            insert.append(_signed(to_db(r)))
            continue
        if cur.get("review_status", "UNREVIEWED") == "UNREVIEWED":
            out, vals = replace, to_db(r)
        else:
            d = to_db(r)
            out, vals = touch, {"notice_id": r["notice_id"], "notice_meta": d["notice_meta"], "priority_rank": d["priority_rank"],
                                "priority_reasons": d["priority_reasons"],
                                "stale_source": bool(cur.get("stale_source")) or cur.get("source_hash") != d["source_hash"]}
        vals = _signed(vals)
        if changed_only and cur.get("sync_sha") == vals["notice_meta"]["sync_sha"]:
            same += 1
        else:
            out.append(vals)
    in_file = {r["notice_id"] for r in file_rows}
    return {"insert": insert, "replace": replace, "touch": touch, "same": same, "only_in_table": sum(1 for k in have if k not in in_file)}


def apply(p: dict, db) -> dict:
    for part in chunks(p["insert"], BATCH):
        db.insert(TABLE, part)
    for part, extra in ((p["replace"], {"review_status": "eq.UNREVIEWED"}), (p["touch"], {})):
        # replace는 비교한 뒤 그 사이에 사람이 검수한 행을 덮어쓰지 않게 쓰는 순간에도 UNREVIEWED인 행만 바꾼다(2026-12-22)
        for r in part:
            vals = {k: v for k, v in r.items() if k != "notice_id"}
            db.update(TABLE, {"notice_id": f"eq.{r['notice_id']}", **extra}, vals, returning=False)
    return {k: (len(v) if isinstance(v, list) else v) for k, v in p.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--queue", type=Path, default=QUEUE)
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--changed", action="store_true", help="지난번에 쓴 내용과 같은 행은 건너뛴다")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    from dotenv import dotenv_values

    db = SupabaseRest.from_env({**dotenv_values(ROOT / ".env"), **os.environ})
    if db is None:
        print("SUPABASE_URL·SUPABASE_SECRET_KEY가 없다")
        return 1
    rows = read_jsonl(a.queue)
    existing = db.select(TABLE, "notice_id,review_status,source_hash,stale_source,notice_meta->>sync_sha",
                         order="notice_id.asc")  # 정렬이 없으면 1,000행씩 나눠 읽을 때 행이 빠진다
    p = plan(rows, existing, a.changed)
    summary = {"file_rows": len(rows), "table_rows": len(existing), **{k: (len(v) if isinstance(v, list) else v) for k, v in p.items()}}
    print(json.dumps(summary, ensure_ascii=False))
    if not a.push:
        print("비교만 했다. 쓰려면 --push")
        return 0
    print(json.dumps(apply(p, db), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
