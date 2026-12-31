"""공고 조각에서 숨은 지시를 미리 찾아 저장한다(agent/notice_scan.py).

- 신청할 수 있는 공고만 본다(--all이면 전부). --previous에 앞 스냅숏을 주면 거기 없던 글만 본다(매일 수집은 이 방식, 2026-12-23 사용자 결정). 이미 점검한 글은 건너뛰므로 끊겨도 다시 돌리면 이어서 한다.
- 9B를 한 번에 하나씩 부른다(--workers로 늘릴 수 있다). 조각 하나에 9B를 두 번 이상 부른다.
- 실패한 조각은 끝에 한 번 더 묻는다. 그래도 실패하면 저장하지 않는다. 연달아 5번 실패하면 멈춘다(서버 꺼짐 등).

사용: python -m tools.scan_notice_orders --chunks <chunks.jsonl> --notices <notices.jsonl> [--limit 100] [--dry-run]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import notice_scan as ns  # noqa: E402


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def open_ids(notices: list[dict], today: str) -> set[str]:
    """마감일이 없거나 아직 지나지 않은 공고."""
    return {n["notice_id"] for n in notices if not n.get("application_end") or str(n["application_end"])[:10] >= today}


def targets(chunks: list[dict], ids: set[str] | None, done: set[str]) -> dict[str, str]:
    """점검할 글(열쇠 → 글). 같은 글은 한 번만."""
    out: dict[str, str] = {}
    for c in chunks:
        text = c.get("text") or ""
        if text.strip() and (ids is None or c["notice_id"] in ids) and (k := ns.text_key(text)) not in done:
            out.setdefault(k, text)
    return out


async def scan(router, todo: dict[str, str], path: Path, stop_after: int = 5, workers: int = 1) -> dict:
    """실패한 글은 끝에 한 번 더 본다(2027-01-01). 매일 수집은 앞 스냅숏에 있던 글을 건너뛰므로 여기서 놓치면 다시 볼 기회가 없다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    stats, streak, started = {"scanned": 0, "found": 0, "failed": 0}, 0, time.time()
    with path.open("a", encoding="utf-8", newline="\n") as f:
        queue, again = list(todo.items()), []
        while queue:
            for at in range(0, len(queue), workers):
                group = queue[at:at + workers]
                for (key, text), orders in zip(group, await asyncio.gather(*(ns.find_orders(router, t) for _, t in group))):
                    if orders is None:
                        again.append((key, text))
                        streak += 1
                        continue
                    streak = 0
                    stats["scanned"] += 1
                    stats["found"] += bool(orders)
                    f.write(json.dumps({"key": key, "version": ns.VERSION, "orders": orders}, ensure_ascii=False) + "\n")
                    if stats["scanned"] % 500 == 0:
                        print(json.dumps({**stats, "of": len(todo)}, ensure_ascii=False), flush=True)
                f.flush()
                if streak >= stop_after:
                    stats["stopped"] = True
                    break
            stats["failed"] = len(again)
            if stats.get("stopped") or "retried" in stats or not again:
                break
            stats["retried"] = len(again)
            queue, again = again, []
    return {**stats, "seconds": round(time.time() - started)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--chunks", type=Path, required=True, nargs="+")
    ap.add_argument("--notices", type=Path, required=True)
    ap.add_argument("--previous", type=Path, nargs="*", default=[], help="앞 스냅숏의 chunks.jsonl. 여기 있던 글은 건너뛴다")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=1, help="한 번에 점검할 글 수. 매일 수집은 1, 밀린 글을 몰아서 볼 때만 늘린다")
    ap.add_argument("--all", action="store_true", help="마감된 공고도 점검한다")
    ap.add_argument("--dry-run", action="store_true", help="점검할 개수만 센다")
    a = ap.parse_args(argv)
    path = a.out or ns.scan_path()
    done = set(ns.read_scan(path)) if path.exists() else set()
    for p in a.previous:
        done |= {ns.text_key(c.get("text") or "") for c in _rows(p)}
    ids = None if a.all else open_ids(_rows(a.notices), date.today().isoformat())
    todo = targets([c for p in a.chunks for c in _rows(p)], ids, done)
    if a.limit:
        todo = dict(list(todo.items())[:a.limit])
    print(json.dumps({"todo": len(todo), "done": len(done)}, ensure_ascii=False))
    if a.dry_run or not todo:
        return 0
    from agent.llm import load_router

    res = asyncio.run(scan(load_router(), todo, path, workers=max(1, a.workers)))
    print(json.dumps(res, ensure_ascii=False))
    return 1 if res.get("stopped") else 0


if __name__ == "__main__":
    raise SystemExit(main())
