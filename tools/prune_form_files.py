#!/usr/bin/env python3
"""마감된 공고의 신청 양식 원본 파일을 지운다(2026-12-08 사용자 결정, 팀 검토 전).

'원본 양식으로 받기'(api/services/form_export.py)는 서버에 양식 원본(APP_FORM_FILES_DIR)이 있어야 한다.
마감 공고의 양식은 더 쓸 일이 없어 디스크만 차지하므로 매일 파이프라인(tools/pipeline/daily.py --cleanup)이 지운다.

- 마감 판단: 보관소(data/archive/closed/notices.jsonl)에 있는 공고, 또는 지금 스냅숏에서 tools/pipeline/archive.closed_reason이
  마감이라고 보는 공고. 어디에도 없는 공고(모름)는 지우지 않는다
- 지우는 것: 양식 원본 파일과 그 파일을 읽어 둔 마크다운(data/bizinfo/extracted/forms/*/<파일>.md). 항목 목록(form_fields.jsonl)은
  남긴다(작아서 두고, 초안 화면은 그대로 쓴다. 내려받기만 '원본 파일 없음'으로 안내한다)
- 다시 열린 공고는 보관소에서 빠지므로 지우지 않는다. 지운 양식이 다시 필요하면 tools/download_bizinfo_attachments.py --forms로 받는다
- 기본은 미리보기(지우지 않음). --apply를 줘야 지운다

사용
  python tools/prune_form_files.py              # 지울 파일 수·크기만 보기
  python tools/prune_form_files.py --apply      # 지우기
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from tools.pipeline.archive import ARCHIVE, closed_reason  # noqa: E402

KST = timezone(timedelta(hours=9))


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip()] if p.is_file() else []


def forms_jsonl() -> Path:
    env = os.environ.get("APP_FORMS_PATH", "").strip()
    if env:
        return Path(env)
    from api.services.application_draft import default_forms_path

    return default_forms_path()


def files_dir() -> Path:
    from api.services.form_export import form_files_dir

    return form_files_dir()


def closed_notices(today: str, archive: Path = ARCHIVE, snapshot: Path | None = None) -> set[str]:
    """마감 공고 ID. 보관소 + 지금 스냅숏에서 마감으로 보이는 공고."""
    out = {r["notice_id"] for r in _jsonl(archive / "notices.jsonl")}
    if snapshot is None:
        latest = REPO / "data" / "cleaned" / "LATEST"
        snapshot = REPO / "data" / "cleaned" / latest.read_text(encoding="utf-8").strip() if latest.is_file() else None
    open_now = set()
    for n in _jsonl(snapshot / "notices.jsonl") if snapshot else []:
        if closed_reason(n, today):
            out.add(n["notice_id"])
        else:
            open_now.add(n["notice_id"])
    return out - open_now  # 오늘 모집 중이면(다시 열림) 지우지 않는다


def plan(rows: list[dict], closed: set[str], fdir: Path, md_root: Path) -> list[Path]:
    """지울 파일 경로(있는 것만). 양식 폴더 밖을 가리키는 이름은 건너뛴다."""
    out: list[Path] = []
    root = fdir.resolve()
    for r in rows:
        name = r.get("saved_as") or ""
        if r.get("notice_id") not in closed or not name:
            continue
        p = (fdir / name).resolve()
        if root in p.parents and p.is_file():
            out.append(p)
        for md in md_root.glob(f"*/{name}.md") if md_root.is_dir() else []:
            out.append(md)
    return sorted(set(out))


def prune(apply: bool = False, today: str | None = None, rows: list[dict] | None = None, closed: set[str] | None = None,
          fdir: Path | None = None, md_root: Path | None = None) -> dict:
    today = today or datetime.now(KST).date().isoformat()
    rows = rows if rows is not None else _jsonl(forms_jsonl())
    closed = closed if closed is not None else closed_notices(today)
    fdir = fdir or files_dir()
    md_root = md_root or REPO / "data" / "bizinfo" / "extracted" / "forms"
    targets = plan(rows, closed, fdir, md_root)
    size = sum(p.stat().st_size for p in targets)
    removed = 0
    if apply:
        for p in targets:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    notices = {r["notice_id"] for r in rows if r.get("notice_id") in closed and r.get("saved_as")}
    return {"today": today, "closed_notices_with_forms": len(notices), "files": len(targets), "bytes": size,
            "removed": removed, "applied": apply}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="실제로 지운다(없으면 미리보기)")
    ap.add_argument("--today", help="기준일 YYYY-MM-DD(기본: 오늘 KST)")
    a = ap.parse_args(argv)
    print(json.dumps(prune(apply=a.apply, today=a.today), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
