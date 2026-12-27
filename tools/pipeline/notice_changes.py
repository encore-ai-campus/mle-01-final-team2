"""정정 공고의 '바뀌기 전 판'을 남긴다(요구 FR-N11). 화면 /admin/changes가 읽는다.

정리층 스냅숏은 서버에 5개만 남아(daily.py RETAIN) 며칠 지나면 예전 문구를 볼 수 없다. 그래서 새 스냅숏으로 바꾸기 직전에
지금 스냅숏(LATEST)과 새 스냅숏을 견주어 내용이 바뀐 공고의 예전 판만 따로 남긴다. 바뀐 뒤의 판은 남기지 않는다(다음 판이나 지금 데이터가 그것이다).

- 남기는 것: 예전 자격 원문, 접수 기간처럼 바뀐 항목의 전·후 글, 판정 엔진이 쓰던 조건(검수 조건 포함), 네 구분 자동 판정이 읽은 표
- 보는 공고: 두 스냅숏에 모두 있고 새 스냅숏에서 모집 중인 공고. 마감된 뒤의 변경은 신청 자격에 쓰이지 않아 남기지 않는다
- 우리 처리가 바뀐 것은 정정이 아니다. 기관이 준 항목은 그대로인데 자격 원문만 달라진 공고가 한 번에 TEXT_LIMIT건을 넘으면
  첨부 추출이나 정리 방법이 바뀐 것으로 보고 그 공고들은 남기지 않는다(건수만 알린다)
- 크기: 공고마다 최근 MAX_PER_NOTICE판, 모두 MAX_RECORDS판까지. gzip 한 파일이며 오래된 것부터 지운다
- 같은 스냅숏으로 다시 돌려도 결과가 같다(멱등). 네트워크·모델·Supabase를 쓰지 않는다

첨부에서 읽은 글이 들어 있어 저장소에 커밋하지 않는다(.gitignore).

실행: python tools/pipeline/notice_changes.py --new 20261228 [--old 20261227] [--dry-run]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tools.graphrag import cleaned, gold_bridge  # noqa: E402
from tools.pipeline.archive import closed_reason  # noqa: E402
from tools.requirement_review_queue import SECTIONS, compose_source, source_hash  # noqa: E402

STORE = REPO / "data" / "archive" / "changes" / "versions.jsonl.gz"
AUTO_TABLES = REPO / "data" / "reviews" / "requirements" / "service" / "auto_tables.jsonl"
KST = timezone(timedelta(hours=9))
MAX_PER_NOTICE, MAX_RECORDS = 3, 2000
TEXT_LIMIT, SOURCE_LIMIT = 200, 1000
CLIP, LEAD = 1500, 150
# 기관이 준 항목. 화면 이름은 api/services/notice_changes.py가 붙인다
SHOWN = ("title", "application_start", "application_end", "category_major", "eligibility_text", "exclusion_text", "support_text",
         "apply_method_text", "body_text", "evaluation_text")
COMPARED = (*SHOWN, "region_concept_ids", "structured")  # 뒤의 둘은 조건 비교로 보인다
KEEP_OUT = ("contact_text", "contact_phone_raw")  # 비교에 쓰지 않는 연락처
_KINDS = {kind for kind, _, _ in SECTIONS}


def read_lines(p: Path) -> Iterator[dict]:
    if p.exists():
        with p.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def read_store(path: Path = STORE) -> Iterator[dict]:
    """남긴 판을 오래된 순으로 하나씩."""
    if path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def write_store(rows: list[dict], path: Path = STORE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=9) as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def _eligibility_chunks(files: list[tuple[Path, set[str]]]) -> dict[str, list[dict]]:
    """공고별 자격·제외 구역 청크. files: (청크 파일, 읽을 공고 ID)."""
    by: dict[str, list[dict]] = defaultdict(list)
    for p, ids in files:
        for c in read_lines(p):
            if c["notice_id"] in ids and c["section"].split("@")[0] in _KINDS:
                by[c["notice_id"]].append(c)
    return by


def changed_fields(old: dict, new: dict) -> list[str]:
    """기관이 준 항목 가운데 달라진 것. 빈 값끼리는 같다고 본다."""
    return [k for k in COMPARED if (old.get(k) or None) != (new.get(k) or None)]


def field_diffs(old: dict, new: dict, changed: list[str]) -> list[dict]:
    """바뀐 항목의 전·후 글. 긴 글은 처음 달라지는 곳 둘레만 남긴다."""
    out = []
    for k in changed:
        if k not in SHOWN:
            continue
        a, b = str(old.get(k) or ""), str(new.get(k) or "")
        at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        start = max(0, at - LEAD) if max(len(a), len(b)) > CLIP else 0

        def clip(s: str) -> str | None:
            return ("…" * (start > 0) + s[start:start + CLIP] + "…" * (len(s) > start + CLIP)) if s else None
        out.append({"field": k, "old": clip(a), "new": clip(b)})
    return out


def engine_notices(rows: list[dict], chunks: list[dict]) -> dict[str, dict]:
    """공고 행을 판정 엔진 입력으로 바꾼다. 엔진이 쓰는 함수(load_cleaned)를 그대로 부르도록 이 공고만 담은 임시 폴더를 준다."""
    if not rows:
        return {}
    with tempfile.TemporaryDirectory() as d:
        snap = Path(d) / "snap"
        snap.mkdir()
        for name, items in (("notices.jsonl", rows), ("chunks.jsonl", chunks)):
            (snap / name).write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")
        (Path(d) / "LATEST").write_text("snap", encoding="utf-8")
        before, cleaned.CLEANED = cleaned.CLEANED, Path(d)
        try:
            notices = cleaned.load_cleaned(archive=Path(d) / "no-archive")["notices"]
        finally:
            cleaned.CLEANED = before
    return {n["notice_id"]: n for n in notices}


def _version_hash(row: dict, text: str) -> str:
    body = json.dumps([{k: row.get(k) or None for k in COMPARED}, source_hash(text)], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def find(old_dir: Path, new_dir: Path, today: str, archive: Path | None = None) -> dict:
    """{"source": [...], "text": [...]}. 항목마다 {notice_id, old(행), fields, changed, chunks, text}."""
    new = {r["notice_id"]: r for r in read_lines(new_dir / "notices.jsonl") if closed_reason(r, today) is None}
    old = {r["notice_id"]: r for r in read_lines(old_dir / "notices.jsonl") if r["notice_id"] in new}
    archive = archive or cleaned.ARCHIVE
    back = {r["notice_id"]: r for r in read_lines(archive / "notices.jsonl") if r["notice_id"] in new and r["notice_id"] not in old}  # 다시 열린 공고
    before = _eligibility_chunks([(old_dir / "chunks.jsonl", set(old)), (archive / "chunks.jsonl", set(back))])
    old.update(back)
    after = _eligibility_chunks([(new_dir / "chunks.jsonl", set(old))])
    out: dict[str, list[dict]] = {"source": [], "text": []}
    for nid, row in old.items():
        text, now = compose_source(before.get(nid, []))[0], compose_source(after.get(nid, []))[0]
        fields = changed_fields(row, new[nid])
        if fields or source_hash(text) != source_hash(now):
            out["source" if fields else "text"].append({"notice_id": nid, "old": row, "fields": field_diffs(row, new[nid], fields),
                                                        "changed": fields + ["source_text"] * (source_hash(text) != source_hash(now)),
                                                        "chunks": before.get(nid, []), "text": text})
    return out


def build_records(items: list[dict], *, old_name: str, new_name: str, detected_at: str, gold: dict | None = None,
                  tables: Path = AUTO_TABLES) -> list[dict]:
    notices = engine_notices([x["old"] for x in items], [c for x in items for c in x["chunks"]])
    chunks = [c for x in items for c in x["chunks"]]
    gold_bridge.attach(list(notices.values()), gold_bridge.load_service() if gold is None else gold, chunks)
    hashes = {x["notice_id"]: source_hash(x["text"]) for x in items}
    read = {r["notice_id"]: r for r in read_lines(tables) if hashes.get(r["notice_id"]) == r.get("source_hash")}
    out = []
    for x in items:
        nid, row = x["notice_id"], x["old"]
        h = _version_hash(row, x["text"])
        out.append({"version_id": f"{h}-{detected_at[:19]}", "hash": h, "notice_id": nid, "source_system": row["source_system"], "title": row["title"],
                    "detected_at": detected_at, "old_snapshot": old_name, "new_snapshot": new_name, "changed": x["changed"],
                    "fields": x["fields"], "source_text": x["text"],
                    "notice": {k: v for k, v in notices[nid].items() if k not in KEEP_OUT}, "table": read.get(nid)})
    return out


def merge(stored: list[dict], new: list[dict]) -> tuple[list[dict], int]:
    """(합친 목록, 새로 더한 수). 같은 공고의 마지막 판과 내용이 같거나(교체 전에 끊긴 실행을 다시 돌린 경우)
    같은 스냅숏에서 이미 남긴 판이면 더하지 않는다. 지난 스냅숏으로 채워도 확인한 때 순서를 지킨다."""
    def key(r: dict) -> tuple:
        return r["notice_id"], r["hash"], r.get("old_snapshot")

    last, seen = {r["notice_id"]: r["hash"] for r in stored}, {key(r) for r in stored if r.get("old_snapshot")}
    fresh = [r for r in new if last.get(r["notice_id"]) != r["hash"] and key(r) not in seen]
    kept, count = [], defaultdict(int)
    for r in reversed(sorted(stored + fresh, key=lambda r: r.get("detected_at") or "")):
        count[r["notice_id"]] += 1
        if count[r["notice_id"]] <= MAX_PER_NOTICE and len(kept) < MAX_RECORDS:
            kept.append(r)
    return kept[::-1], len(fresh)


def run(old_dir: Path, new_dir: Path, today: str, store: Path = STORE, archive: Path | None = None, dry_run: bool = False,
        gold: dict | None = None, tables: Path = AUTO_TABLES, detected_at: str | None = None) -> dict:
    found = find(old_dir, new_dir, today, archive)
    skipped = {k: len(found[k]) for k, limit in (("source", SOURCE_LIMIT), ("text", TEXT_LIMIT)) if len(found[k]) > limit}
    items = [x for k, v in found.items() if k not in skipped for x in v]
    summary = {"old": old_dir.name, "new": new_dir.name, "source_changed": len(found["source"]), "text_only": len(found["text"]),
               "skipped_as_processing_change": skipped, "recorded": 0}
    if items and not dry_run:
        records = build_records(items, old_name=old_dir.name, new_name=new_dir.name,
                                detected_at=detected_at or datetime.now(KST).isoformat(timespec="seconds"), gold=gold, tables=tables)
        rows, summary["recorded"] = merge(list(read_store(store)), records)
        if summary["recorded"]:
            write_store(rows, store)
        summary["stored"] = len(rows)
    if store.exists():
        summary["bytes"] = store.stat().st_size
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--new", required=True, help="새 스냅숏 이름(data/cleaned/<이름>)")
    ap.add_argument("--old", help="예전 스냅숏 이름. 없으면 LATEST")
    ap.add_argument("--today", help="기준일 YYYY-MM-DD(기본: 새 스냅숏 날짜)")
    ap.add_argument("--dry-run", action="store_true", help="세기만 하고 쓰지 않는다")
    a = ap.parse_args(argv)
    old = a.old or (cleaned.CLEANED / "LATEST").read_text(encoding="utf-8").strip()
    if old == a.new:
        ap.error("예전 스냅숏과 새 스냅숏이 같다")
    dirs = [cleaned.CLEANED / x for x in (old, a.new)]
    for d in dirs:
        if not (d / "notices.jsonl").exists():
            ap.error(f"스냅숏이 없다: {d.name}")
    today = a.today or f"{a.new[:4]}-{a.new[4:6]}-{a.new[6:8]}"
    past = today < datetime.now(KST).date().isoformat()  # 지난 스냅숏으로 채우면 확인한 때도 그날로 적는다
    print(json.dumps(run(*dirs, today, dry_run=a.dry_run, detected_at=f"{today}T00:00:00+09:00" if past else None), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
