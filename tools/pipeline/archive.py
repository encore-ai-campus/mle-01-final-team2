"""마감 공고를 스냅숏에서 빼 보관소(data/archive/closed/)로 옮긴다(2026-11-30 사용자 결정·팀 검토 전).

- 마감 기준(엔진 `Engine.is_open`과 같다): `is_open`이 거짓이거나, 접수 기간형(DATE_RANGE)인데 마감일이 기준일보다 앞이다
- 스냅숏(data/cleaned/<날짜>/)에는 모집 중 공고와 그 청크만 남긴다. 검색·판정·그래프의 "지금" 데이터가 작아진다
- 보관소에는 공고·청크를 ID별로 하나씩 둔다. 처음 보관된 날(`archived_at`)은 유지하고 내용은 최신으로 바꾼다
- 다시 열린 공고(보관소에 있는데 오늘 모집 중)는 보관소에서 뺀다
- 지우지 않는다. 정답셋·검수·판정 기록이 가리키는 공고는 보관소에서 ID로 찾는다(tools/graphrag/cleaned.raw_rows)
- 같은 입력으로 다시 돌려도 결과가 같다(멱등). 파일은 임시 파일에 쓴 뒤 바꿔 끼운다
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ARCHIVE = REPO / "data" / "archive" / "closed"


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text(encoding="utf-8").split("\n") if line.strip()] if p.exists() else []


def _write(p: Path, rows: list[dict]) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    for i in range(20):  # Windows에서 백신·색인기가 파일을 잠깐 잡으면 바꿔 끼우기가 실패한다. 잠시 뒤 다시
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.5)


def closed_reason(n: dict, today: str) -> str | None:
    """마감이면 이유, 모집 중이면 None."""
    if not n.get("is_open"):
        return n.get("closed_reason") or ("NOT_IN_CURRENT_API" if n.get("source_system") == "BIZINFO" else "SOURCE_CLOSED")
    end = n.get("application_end")
    if n.get("apply_status_kind") == "DATE_RANGE" and end and end < today:
        return "DEADLINE_PASSED"
    return None


def split(snapshot: Path, today: str, archive: Path = ARCHIVE) -> dict:
    """snapshot의 마감 공고를 archive로 옮기고 스냅숏에는 모집 중 공고만 남긴다. 건수 요약을 돌려준다."""
    notices, chunks = _jsonl(snapshot / "notices.jsonl"), _jsonl(snapshot / "chunks.jsonl")
    archive.mkdir(parents=True, exist_ok=True)
    arch = {r["notice_id"]: r for r in _jsonl(archive / "notices.jsonl")}
    arch_chunks = _jsonl(archive / "chunks.jsonl")

    open_rows, closed = [], {}
    for n in notices:
        why = closed_reason(n, today)
        if why is None:
            open_rows.append(n)
            continue
        prev = arch.get(n["notice_id"]) or {}
        closed[n["notice_id"]] = {**n, "is_open": False, "period_status": "CLOSED", "closed_reason": why,
                                  "closed_detected_at": n.get("closed_detected_at") or prev.get("closed_detected_at") or today,
                                  "archived_at": prev.get("archived_at") or today}
    open_ids = {n["notice_id"] for n in open_rows}
    reopened = sorted(i for i in arch if i in open_ids)
    new_ids = sorted(i for i in closed if i not in arch)
    for i in reopened:
        arch.pop(i)
    arch.update(closed)

    # 청크: 오늘 스냅숏에 청크가 있는 마감 공고는 새 청크로 바꾸고, 다시 열린 공고의 청크는 뺀다
    fresh = [{**c, "is_open": False} for c in chunks if c["notice_id"] in closed]
    replaced = {c["notice_id"] for c in fresh}
    kept_chunks = [c for c in arch_chunks if c["notice_id"] not in replaced and c["notice_id"] in arch]
    open_chunks = [c for c in chunks if c["notice_id"] in open_ids]

    _write(archive / "notices.jsonl", sorted(arch.values(), key=lambda r: r["notice_id"]))
    _write(archive / "chunks.jsonl", kept_chunks + fresh)
    _write(snapshot / "notices.jsonl", open_rows)
    _write(snapshot / "chunks.jsonl", open_chunks)
    summary = {"today": today, "snapshot": snapshot.name, "open": len(open_rows), "open_chunks": len(open_chunks),
               "closed_in_snapshot": len(closed), "newly_archived": len(new_ids), "reopened": len(reopened),
               "archive_total": len(arch), "archive_chunks": len(kept_chunks) + len(fresh),
               "by_reason": {k: sum(1 for r in closed.values() if r["closed_reason"] == k) for k in sorted({r["closed_reason"] for r in closed.values()})}}
    (archive / "manifest.json").write_text(json.dumps({**summary, "updated_at": datetime.now().isoformat(timespec="seconds")},
                                                      ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def backfill(old_snapshot: Path, current: Path, today: str, archive: Path = ARCHIVE) -> dict:
    """예전 스냅숏에는 있는데 지금 스냅숏·보관소에 없는 공고를 보관소에 넣는다(한 번 쓰는 복구).

    2026-12-01: 11-30 수집에서 범위를 벗어난 K-Startup 마감 공고 45개가 어디에도 남지 않았다. 그때는 정리층이 기업마당만 이어 붙였다
    (지금은 `preprocess_notices.carry_closed`가 K-Startup도 잇는다). 지금 스냅숏은 바꾸지 않는다. 다시 돌려도 결과가 같다.
    """
    old, old_chunks = _jsonl(old_snapshot / "notices.jsonl"), _jsonl(old_snapshot / "chunks.jsonl")
    have = {r["notice_id"] for r in _jsonl(current / "notices.jsonl")}
    arch = {r["notice_id"]: r for r in _jsonl(archive / "notices.jsonl")}
    add = {}
    for r in old:
        i = r["notice_id"]
        if i in have or i in arch:
            continue
        why = "NOT_IN_CURRENT_API" if r.get("source_system") == "BIZINFO" else "OUT_OF_COLLECTION_WINDOW"
        add[i] = {**r, "is_open": False, "period_status": "CLOSED", "closed_reason": r.get("closed_reason") or why,
                  "closed_detected_at": r.get("closed_detected_at") or today, "archived_at": today, "backfilled_from": old_snapshot.name}
    if add:
        arch.update(add)
        chunks = _jsonl(archive / "chunks.jsonl") + [{**c, "is_open": False} for c in old_chunks if c["notice_id"] in add]
        _write(archive / "notices.jsonl", sorted(arch.values(), key=lambda r: r["notice_id"]))
        _write(archive / "chunks.jsonl", chunks)
    return {"from": old_snapshot.name, "current": current.name, "added": len(add), "archive_total": len(arch),
            "by_source": {s: sum(1 for r in add.values() if r.get("source_system") == s) for s in sorted({r.get("source_system") for r in add.values()})},
            "ids": sorted(add)}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("snapshot", type=Path, help="data/cleaned/<날짜> 폴더")
    ap.add_argument("--today", help="기준일 YYYY-MM-DD(기본: 폴더 이름 날짜)")
    ap.add_argument("--backfill-from", type=Path, help="예전 스냅숏 폴더. 거기만 있는 공고를 보관소에 넣는다(split은 하지 않는다)")
    a = ap.parse_args()
    t = a.today or f"{a.snapshot.name[:4]}-{a.snapshot.name[4:6]}-{a.snapshot.name[6:8]}"
    if a.backfill_from:
        print(json.dumps(backfill(a.backfill_from, a.snapshot, t), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(split(a.snapshot, t), ensure_ascii=False, indent=1))
