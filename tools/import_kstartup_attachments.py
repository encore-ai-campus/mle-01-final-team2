#!/usr/bin/env python3
"""사람이 내려받은 K-Startup 첨부를 공고에 이어 붙이고 글을 읽는다 (표준 라이브러리만 사용).

왜 사람이 받는가
- K-Startup은 API에 첨부 칸이 없고, robots.txt가 첨부 경로(/afile*/)와 공고 화면 자동 수집을 금지한다.
  그래서 도구는 사이트에 접속하지 않는다. 사람이 공고 화면에서 '다운로드'로 받은 파일만 처리한다
  (사용자 결정 2026-12-03, 팀 검토 전).

사람이 할 일
1. `python tools/import_kstartup_attachments.py --todo` 로 접수 중 공고와 상세 주소, 이미 넣은 파일 수를 본다.
2. 공고 화면에서 첨부(공고문 HWP·HWPX·PDF)를 받아 `data/kstartup/documents/attachments/manual_inbox/<공고번호>/`에 넣는다.
   (공고번호 = 주소의 pbancSn 값. 폴더 대신 `<공고번호>_파일이름.hwp`처럼 이름 앞에 붙여 inbox에 바로 넣어도 된다)
3. `python tools/import_kstartup_attachments.py` → 새 파일만 `.../attachments/manual/`로 옮겨 적고(매니페스트),
   tools/extract_attachment_text.py로 새 파일만 읽어 `data/kstartup/attachment_extractions/manual/`에 쌓는다.
4. 다음 정리층(tools/preprocess_notices.py, 매일 파이프라인)부터 그 공고의 검색 청크·요건 후보에 들어간다.

원본·추출 텍스트는 로컬 전용(git 제외). 같은 파일(내용 해시)은 한 번만 넣는다. inbox의 파일은 지우지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KST_TZ = timezone(timedelta(hours=9))
ATT = REPO / "data" / "kstartup" / "documents" / "attachments"
INBOX = ATT / "manual_inbox"
STORE = ATT / "manual"
EXTRACTED = REPO / "data" / "kstartup" / "attachment_extractions"
TEXT_EXT = {"hwp", "hwpx", "pdf", "docx", "doc"}
_SN = re.compile(r"^(\d{5,7})(?:[_\-\s]|$)")


def notice_of(path: Path, inbox: Path) -> str | None:
    """inbox/<공고번호>/파일 또는 inbox/<공고번호>_파일 → 공고번호."""
    rel = path.relative_to(inbox).parts
    if len(rel) >= 2 and rel[0].isdigit():
        return rel[0]
    m = _SN.match(rel[-1])
    return m.group(1) if m else None


def safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name).strip()[:120]


def collect(inbox: Path, store: Path) -> dict:
    """inbox의 새 파일을 store로 복사하고 매니페스트(results[].saved_as → notice_id)를 갱신한다."""
    store.mkdir(parents=True, exist_ok=True)
    man_path = store / "manifest.json"
    man = json.loads(man_path.read_text(encoding="utf-8")) if man_path.exists() else {"source": "KSTARTUP_MANUAL", "results": []}
    known = {r["sha256"] for r in man["results"]}
    added, skipped = [], []
    for p in sorted(x for x in inbox.rglob("*") if x.is_file()) if inbox.exists() else []:
        ext = p.suffix.lower().lstrip(".")
        sn = notice_of(p, inbox)
        if not sn:
            skipped.append({"file": str(p.relative_to(inbox)), "reason": "공고번호를 모름(폴더 이름이나 파일 이름 앞에 공고번호)"})
            continue
        if ext not in TEXT_EXT:
            skipped.append({"file": str(p.relative_to(inbox)), "reason": f"읽을 수 없는 형식 .{ext}"})
            continue
        data = p.read_bytes()
        h = hashlib.sha256(data).hexdigest()
        if h in known:
            continue
        name = f"{sn}_{h[:8]}_{safe(re.sub(r'^' + sn + r'[_\- ]*', '', p.name))}"
        shutil.copyfile(p, store / name)
        rec = {"notice_id": f"KSTARTUP:{sn}", "file_name": p.name, "saved_as": name, "sha256": h, "bytes": len(data),
               "status": "OK", "added_at": datetime.now(KST_TZ).isoformat(timespec="seconds")}
        man["results"].append(rec)
        known.add(h)
        added.append(rec)
    man["updated_at"] = datetime.now(KST_TZ).isoformat(timespec="seconds")
    man["note"] = "사람이 공고 화면에서 받은 파일만(robots.txt 때문에 자동 수집하지 않음). 원본은 로컬 전용(git 제외)."
    man_path.write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"added": len(added), "total": len(man["results"]), "skipped": skipped}


def open_notices(raw_root: Path) -> list[dict]:
    fulls = sorted(raw_root.glob("*_full"))
    if not fulls:
        return []
    today = date.today().isoformat()
    out = []
    with open(fulls[-1] / "announcements_all.jsonl", encoding="utf-8", newline="\n") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            end = str(r.get("pbanc_rcpt_end_dt") or "")
            end = f"{end[:4]}-{end[4:6]}-{end[6:8]}" if re.fullmatch(r"\d{8}", end) else end[:10]
            if r.get("rcrt_prgs_yn") == "Y" and (not end or end >= today):
                out.append({"sn": str(r["pbanc_sn"]), "title": r.get("biz_pbanc_nm"), "end": end, "url": r.get("detl_pg_url")})
    return sorted(out, key=lambda x: x["end"] or "9999")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inbox", default=str(INBOX))
    ap.add_argument("--store", default=str(STORE))
    ap.add_argument("--out", default=str(EXTRACTED), help="추출 결과 상위 폴더(아래에 store 폴더 이름으로 쌓인다)")
    ap.add_argument("--todo", action="store_true", help="접수 중 공고와 넣은 파일 수만 보여 준다(사이트에 접속하지 않음)")
    ap.add_argument("--no-extract", action="store_true", help="옮기기만 하고 글은 읽지 않는다")
    a = ap.parse_args()
    inbox, store = Path(a.inbox), Path(a.store)
    if a.todo:
        man = store / "manifest.json"
        have: dict[str, int] = {}
        for r in json.loads(man.read_text(encoding="utf-8"))["results"] if man.exists() else []:
            have[r["notice_id"]] = have.get(r["notice_id"], 0) + 1
        rows = open_notices(REPO / "data" / "kstartup" / "raw")
        print(f"접수 중 K-Startup 공고 {len(rows)}건 · 첨부 넣은 공고 {sum(1 for r in rows if have.get('KSTARTUP:' + r['sn']))}건")
        print(f"넣을 곳: {inbox}\\<공고번호>\\")
        for r in rows:
            n = have.get("KSTARTUP:" + r["sn"], 0)
            print(f"{'○' if n == 0 else '●'} {r['sn']}  마감 {r['end'] or '-'}  파일 {n}  {r['title']}\n     {r['url']}")
        return
    res = collect(inbox, store)
    print(json.dumps({k: res[k] for k in ("added", "total")}, ensure_ascii=False))
    for s in res["skipped"]:
        print(f"  건너뜀: {s['file']} — {s['reason']}")
    if res["added"] and not a.no_extract:
        cmd = [sys.executable, str(REPO / "tools" / "extract_attachment_text.py"), "--files", str(store), "--out", a.out, "--incremental"]
        raise SystemExit(subprocess.call(cmd, cwd=str(REPO)))


if __name__ == "__main__":
    main()
