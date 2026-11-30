#!/usr/bin/env python3
"""수집 실행 기록을 Supabase `ingest_runs`에 남긴다(X-6 표, 2026-11-30 사용자 결정·팀 검토 전).

수집기(`collect_bizinfo.py`·`collect_kstartup_full.py`)가 남긴 원천 폴더의 `manifest.json`과 원본 행을 읽어
실행마다 한 줄을 만든다. 같은 출처의 바로 앞 실행과 공고 ID를 비교해 새로·바뀜·빠짐 건수를 센다.

- 기업마당: `data/bizinfo/raw/<실행>/page_*.json`의 `pblancId`. 바뀜 = 같은 ID의 `updtPnttm`(수정 시각)이 다름
- K-Startup: `data/kstartup/raw/<실행>/announcements_1y.jsonl`(서비스 범위 1년)의 `pbanc_sn`. 바뀜 = 같은 ID의 행 내용(해시)이 다름
- 상태: manifest `complete`가 참이면 SUCCESS, 아니면 PARTIAL. 실패 건수 = 보고된 총수 - 받은 행 수(0 미만이면 0)
- 이미 올린 실행(steps.run_id가 같은 행)은 다시 넣지 않는다. 원문·인증키·URL은 넣지 않는다(건수와 실행 이름만)

사용:
  python tools/record_ingest_runs.py              # 만들 기록만 보여 준다(쓰지 않음)
  python tools/record_ingest_runs.py --push       # .env의 SUPABASE_URL·SUPABASE_SECRET_KEY로 없는 실행만 넣는다
수집을 새로 돌린 뒤 `--push`를 한 번 더 하면 그 실행이 운영 화면(출처별 수집 상태)에 나온다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = {"BIZINFO": ROOT / "data" / "bizinfo" / "raw", "KSTARTUP": ROOT / "data" / "kstartup" / "raw"}
TABLE = "ingest_runs"


def _h(obj: dict) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def read_items(source: str, run_dir: Path) -> dict[str, str] | None:
    """실행 폴더의 공고 ID → 바뀜 비교용 값. 원본이 없으면 None."""
    if source == "BIZINFO":
        pages = sorted(run_dir.glob("page_*.json"))
        if not pages:
            return None
        out = {}
        for p in pages:
            for it in (json.loads(p.read_text(encoding="utf-8")).get("jsonArray") or []):
                if it.get("pblancId"):
                    out[str(it["pblancId"])] = str(it.get("updtPnttm") or "")
        return out
    f = run_dir / "announcements_1y.jsonl"
    if not f.exists():
        return None
    out = {}
    for line in f.read_text(encoding="utf-8").split("\n"):  # splitlines는 본문 속 U+2028 등에서도 끊는다
        if line.strip():
            it = json.loads(line)
            if it.get("pbanc_sn") is not None:
                out[str(it["pbanc_sn"])] = _h(it)
    return out


def runs(source: str, root: Path | None = None) -> list[Path]:
    root = root or RAW[source]
    return sorted(d for d in root.iterdir() if d.is_dir() and (d / "manifest.json").exists()) if root.exists() else []


def make_record(source: str, run_dir: Path, items: dict[str, str] | None, prev: dict[str, str] | None, prev_run: str | None) -> dict:
    m = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    reported = m.get("totCnt_reported", m.get("totalCount_reported"))
    received = m.get("rows_retrieved", m.get("rows_received"))
    counts = {"fetched": len(items) if items is not None else received, "reported": reported, "received": received,
              "failed": max(0, reported - received) if isinstance(reported, int) and isinstance(received, int) else None,
              "new": None, "changed": None, "removed": None, "compared_with": prev_run,
              "scope": "열린 공고(공식 API 범위)" if source == "BIZINFO" else "접수 시작일 1년 이내"}
    if items is not None and prev is not None:
        counts["new"] = sum(1 for k in items if k not in prev)
        counts["changed"] = sum(1 for k, v in items.items() if k in prev and prev[k] != v)
        counts["removed"] = sum(1 for k in prev if k not in items)
    started = m.get("collected_at")
    if started and len(started) == 10:  # 날짜만 있는 예전 manifest
        started += "T00:00:00+09:00"
    return {"source": source, "status": "SUCCESS" if m.get("complete") is True else "PARTIAL",
            "started_at": started, "finished_at": m.get("finished_at"), "counts": counts,
            "steps": {"run_id": run_dir.name, "stage": "FETCH", "raw_dir": f"data/{source.lower()}/raw/{run_dir.name}"},
            "error": None if m.get("complete") is True else "manifest complete가 참이 아님(부분 수집이거나 예전 형식)"}


def build_records(roots: dict[str, Path] | None = None) -> list[dict]:
    out = []
    for source in ("BIZINFO", "KSTARTUP"):
        prev, prev_run = None, None
        for d in runs(source, (roots or {}).get(source)):
            items = read_items(source, d)
            out.append(make_record(source, d, items, prev, prev_run))
            if items is not None:
                prev, prev_run = items, d.name
    return out


def push(records: list[dict], db) -> dict:
    have = {(r.get("source"), (r.get("run_id") or "")) for r in db.select(TABLE, "source,run_id:steps->>run_id")}
    new = [r for r in records if (r["source"], r["steps"]["run_id"]) not in have]
    db.insert(TABLE, new)
    return {"existing": len(records) - len(new), "inserted": len(new), "runs": [f"{r['source']}:{r['steps']['run_id']}" for r in new]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--push", action="store_true", help="Supabase에 없는 실행만 넣는다")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    recs = build_records()
    for r in recs:
        c = r["counts"]
        print(f"{r['source']:8} {r['steps']['run_id']:18} {r['status']:7} 받음 {c['fetched']} 새로 {c['new']} 바뀜 {c['changed']} 빠짐 {c['removed']} 실패 {c['failed']}")
    if not a.push:
        print("비교만 했다. 넣으려면 --push")
        return 0
    import os

    from dotenv import dotenv_values

    sys.path.insert(0, str(ROOT))
    from api.repositories.supabase_rest import SupabaseRest

    env = {**dotenv_values(ROOT / ".env"), **os.environ}
    db = SupabaseRest.from_env(env)
    if db is None:
        print("SUPABASE_URL·SUPABASE_SECRET_KEY가 없다")
        return 1
    print(json.dumps(push(recs, db), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
