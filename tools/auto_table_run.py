#!/usr/bin/env python3
"""새 공고를 사람 없이 읽어 네 구분 판정에 쓸 표를 만든다(ADR-0021). 매일·6시간 간격 수집(tools/pipeline/daily.py)이 검수 큐를 만든 뒤 부른다.

1. 모집 중이고 사람이 검수하지 않은 공고 가운데, 지금 원문으로 읽은 적이 없는 것만 gpt-6-luna가 세 번 읽는다(`tools/auto_table.py`).
   전화번호·이메일은 가려 보낸다. 읽은 결과는 `auto_tables/read_1~3.jsonl`에 쌓아 다시 부르지 않는다.
2. 세 번 읽은 표에 직접 확인할 조건으로 남은 문구가 업종 조건인지 한 번 더 묻는다(`tools/industry_label.py`). 결과는 `auto_tables/industry_labels.jsonl`에 쌓는다.
   업종이 일부 신청 갈래에만 적힌 공고는 나머지 갈래에도 걸리는지 또 묻는다. 결과는 `auto_tables/industry_shared.jsonl`에 쌓는다.
3. 세 번을 모두 읽은 공고만 `service/auto_tables.jsonl`에 적는다. API는 이 파일로 판정한다(`api/services/auto_table_verdict.py`).
   읽지 못한 공고, 원문이 바뀐 공고는 파일에서 빠져 예전 판정(`tools/auto_close.py`)으로 나간다.

끄는 법(예전 판정으로 돌아간다): `config/auto_review_policy.json`의 `auto_table.enabled=false`로 배포하거나, 서버 .env에 AUTO_TABLE=off.

  python -m tools.auto_table_run              # 있는 표로 판정 파일만 다시 쓴다(모델을 부르지 않음)
  python -m tools.auto_table_run --read       # 아직 읽지 않은 공고를 읽는다(OpenAI 비용)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.requirement_review_queue import QUEUE, SERVICE_SPLIT, read_jsonl, touched  # noqa: E402

READS = 3
LABEL_FILE = "industry_labels.jsonl"
SHARE_FILE = "industry_shared.jsonl"
LABEL_EFFORT = "medium"
SECONDS = 2100  # 읽기에 쓰는 시간(수집 단계 제한 2400초보다 짧게). 남은 공고는 다음 회차에 읽는다
MAX_ERRORS = 3  # 같은 원문에서 이만큼 실패하면 더 부르지 않는다(수집마다 되풀이하지 않게)
FILE = "auto_tables.jsonl"
OFF = ("off", "0", "false", "no")


def enabled(policy: dict | None = None, env: dict | None = None) -> bool:
    """정책이 켜져 있고 끄는 스위치(AUTO_TABLE=off, 자동 검수 전체는 AUTO_REVIEW=off)가 없을 때만."""
    env = os.environ if env is None else env
    if any(env.get(k, "on").strip().lower() in OFF for k in ("AUTO_TABLE", "AUTO_REVIEW")):
        return False
    if policy is None:
        from tools.auto_review import load_policy
        policy = load_policy()
    return policy.get("enabled") is not False and (policy.get("auto_table") or {}).get("enabled") is True


def labels_enabled(policy: dict, env: dict | None = None) -> bool:
    """업종 조건을 AI가 표시하는가(tools/industry_label.py). 끄면 낱말 규칙만 쓴다."""
    env = os.environ if env is None else env
    return (policy.get("auto_table") or {}).get("industry_label") is True and env.get("INDUSTRY_LABEL", "on").strip().lower() not in OFF


def mask(text: str) -> str:
    """이메일·전화번호를 같은 길이의 별표로 가린다."""
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", lambda m: "*" * len(m[0]), text)
    return re.sub(r"(?<!\d)(?:0\d{1,2}[-) .]{1,2})?\d{3,4}[-.]\d{4}(?!\d)", lambda m: "*" * len(m[0]), text)


def targets(rows: list[dict]) -> list[dict]:
    """모집 중이고 사람이 손대지 않은 공고. 급한 것(마감 가까운 순)부터 읽게 큐 순서를 지킨다."""
    return [r for r in rows if r.get("is_open") and not touched(r) and not r.get("stale_source") and r.get("source_text")]


def load_read(path: Path) -> tuple[dict, Counter]:
    """({(공고, 원문 해시): 표}, 실패 수). 같은 공고를 다시 읽었으면 마지막 것."""
    good, bad = {}, Counter()
    for r in read_jsonl(path):
        k = (r["notice_id"], r.get("source_hash"))
        if r.get("table"):
            good[k] = r["table"]
        else:
            bad[k] += 1
    return good, bad


def read_missing(rows: list[dict], folder: Path, key: str, limit: int, workers: int = 4) -> dict:
    """표가 모자란 공고만 앞에서부터 limit건 읽는다."""
    from tools import auto_table
    folder.mkdir(parents=True, exist_ok=True)
    have = [load_read(folder / f"read_{k}.jsonl") for k in range(1, READS + 1)]
    ident = lambda r: (r["notice_id"], r["source_hash"])  # noqa: E731
    todo = [r for r in rows if any(ident(r) not in g and b[ident(r)] < MAX_ERRORS for g, b in have)]

    def one(k: int) -> dict:
        good, bad = have[k]
        part = [r for r in todo[:limit] if ident(r) not in good and bad[ident(r)] < MAX_ERRORS]
        return auto_table.read(part, folder / f"read_{k + 1}.jsonl", key, mask, workers, SECONDS)
    with ThreadPoolExecutor(READS) as ex:
        stats = list(ex.map(one, range(READS)))
    total = Counter()
    for s in stats:
        total.update({k: v for k, v in s.items() if k != "seconds"})
    return {"notices": len(todo[:limit]), "left": max(0, len(todo) - limit), **total, "seconds": max((s["seconds"] for s in stats), default=0)}


def load_labels(path: Path, field: str = "labels") -> tuple[dict, Counter]:
    """({(공고, 원문 해시): {문구: 표시}}, 실패 수)."""
    good, bad = {}, Counter()
    for r in read_jsonl(path):
        k = (r["notice_id"], r.get("source_hash"))
        if r.get(field) is not None:
            good.setdefault(k, {}).update(r[field])
        else:
            bad[k] += 1
    return good, bad


def label_missing(rows: list[dict], folder: Path, key: str, limit: int, seconds: float, workers: int = 8) -> dict:
    """세 번 읽은 공고 가운데 아직 표시하지 않은 문구가 있는 것만 공고마다 한 번 묻는다. seconds가 지나면 남은 공고는 다음 회차로 넘긴다."""
    from tools import industry_label
    out = folder / LABEL_FILE
    reads = [load_read(folder / f"read_{k}.jsonl")[0] for k in range(1, READS + 1)]
    good, bad = load_labels(out)
    todo = []
    for r in rows:
        k = (r["notice_id"], r["source_hash"])
        tables = [d.get(k) for d in reads]
        if not all(tables) or bad[k] >= MAX_ERRORS:
            continue
        try:
            ask = [q for q in industry_label.quotes({**r, "notice_meta": {"title": r.get("title")}}, tables) if q not in good.get(k, {})]
        except Exception:  # noqa: BLE001 — 표가 깨진 공고는 판정에서도 빠진다
            continue
        if ask:
            todo.append((r, ask))
    client = industry_label.Labeler("luna", {"OPENAI_API_KEY": key}, effort=LABEL_EFFORT) if todo else None

    def call(r: dict, ask: list[str]) -> tuple[dict, dict]:
        return industry_label.label(client, r.get("title") or "", mask(r["source_text"]), ask)
    return _ask(todo, lambda x: len(x), call, out, "labels", limit, seconds, workers)


def share_missing(rows: list[dict], folder: Path, key: str, limit: int, seconds: float, workers: int = 8) -> dict:
    """업종이 일부 갈래에만 적힌 공고만, 나머지 갈래에도 그 업종이 걸리는지 공고마다 한 번 묻는다(`industry_label.Sharer`). `label_missing` 뒤에 부른다."""
    from tools import industry_label
    out = folder / SHARE_FILE
    reads = [load_read(folder / f"read_{k}.jsonl")[0] for k in range(1, READS + 1)]
    marks, (good, bad), todo = load_labels(folder / LABEL_FILE)[0], load_labels(out, "shared"), []
    for r in rows:
        k = (r["notice_id"], r["source_hash"])
        tables = [d.get(k) for d in reads]
        if not all(tables) or bad[k] >= MAX_ERRORS:
            continue
        try:
            trades, tracks = industry_label.gaps({**r, "notice_meta": {"title": r.get("title")}, "industry_labels": industry_label.trades(marks.get(k, {}))}, tables)
        except Exception:  # noqa: BLE001 — 표가 깨진 공고는 판정에서도 빠진다
            continue
        if any(x not in good.get(k, {}) for x in tracks):
            todo.append((r, (trades, tracks)))
    client = industry_label.Sharer("luna", {"OPENAI_API_KEY": key}, effort=LABEL_EFFORT) if todo else None

    def call(r: dict, ask: tuple[list[str], dict[str, str]]) -> tuple[dict, dict]:
        return industry_label.share(client, r.get("title") or "", mask(r["source_text"]), *ask)
    return _ask(todo, lambda x: len(x[1]), call, out, "shared", limit, seconds, workers)


def _ask(todo: list[tuple], size, call, out: Path, field: str, limit: int, seconds: float, workers: int) -> dict:
    """공고마다 한 번 물어 답을 out에 한 줄씩 쌓는다. 답이 모자라면 실패로 적는다."""
    t0, stats, lock = time.time(), Counter(), threading.Lock()

    def one(x: tuple) -> None:
        r, ask = x
        if time.time() - t0 > seconds:
            with lock:
                stats["not_started"] += 1
            return
        rec = {"notice_id": r["notice_id"], "source_hash": r["source_hash"]}
        try:
            got, u = call(r, ask)
            if len(got) < size(ask):
                raise ValueError("missing answers")
            rec.update({field: got, "usage": u})
        except Exception as ex:  # noqa: BLE001 — 한 공고가 실패해도 답 없이 판정한다
            rec["error"] = f"{type(ex).__name__}: {str(ex)[:120]}"
        with lock:
            stats["error" if rec.get("error") else "ok"] += 1
            for k in ("prompt_tokens", "completion_tokens"):
                stats[k] += (rec.get("usage") or {}).get(k, 0)
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo[:limit]))
    return {"notices": len(todo[:limit]), "left": max(0, len(todo) - limit), **stats, "seconds": round(time.time() - t0)}


def write(rows: list[dict], folder: Path, out: Path, labels: bool = False) -> dict:
    """세 번 모두 읽은 공고만 판정 파일에 적는다(임시 파일에 쓰고 바꿔 끼운다). labels면 AI의 업종 표시를 함께 적는다."""
    from tools import industry_label
    reads = [load_read(folder / f"read_{k}.jsonl")[0] for k in range(1, READS + 1)]
    marks = load_labels(folder / LABEL_FILE)[0] if labels else {}
    shares = load_labels(folder / SHARE_FILE, "shared")[0] if labels else {}
    lines, marked, spread = [], 0, 0
    for r in rows:
        tables = [d.get((r["notice_id"], r["source_hash"])) for d in reads]
        if all(tables):
            same = {k: q for k, q in shares.get((r["notice_id"], r["source_hash"]), {}).items() if q}
            lines.append(json.dumps({"notice_id": r["notice_id"], "source_hash": r["source_hash"], "source_field": r.get("source_field"),
                                     "source_text": r["source_text"], "notice_meta": {"title": r.get("title")}, "tables": tables,
                                     **({"industry_labels": t} if (t := industry_label.trades(marks.get((r["notice_id"], r["source_hash"]), {}))) else {}),
                                     **({"industry_shared": same} if same else {})}, ensure_ascii=False))
            marked += bool(t)
            spread += bool(same)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text("".join(x + "\n" for x in lines), encoding="utf-8")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return {"open": len(rows), "judged": len(lines), "old_way": len(rows) - len(lines), "industry_labeled": marked, "industry_shared": spread}


def main(argv: list[str] | None = None) -> int:
    from tools import review_draft as rd
    from tools.auto_review import load_policy
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--queue", type=Path, default=QUEUE)
    ap.add_argument("--read", action="store_true", help="아직 읽지 않은 공고를 읽는다(OpenAI 비용)")
    ap.add_argument("--limit", type=int, help="한 번에 읽을 공고 수(기본: 정책의 max_notices_per_run)")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    policy = load_policy()
    if not enabled(policy):
        print(json.dumps({"enabled": False}))
        return 0
    rows, folder, made = targets(read_jsonl(a.queue)), a.queue.parent / "auto_tables", None
    use_labels, labeled, shared, t0 = labels_enabled(policy), None, None, time.time()
    if a.read:
        e = rd.env()
        key = e.get("OPENAI_API_KEY") or e.get("OPEN_API")
        limit = a.limit if a.limit is not None else int(policy["auto_table"].get("max_notices_per_run", 200))
        try:
            made = read_missing(rows, folder, key or "", limit)
        except (Exception, SystemExit) as ex:  # noqa: BLE001 — 모델에 닿지 못해도 있는 표로 판정한다
            made = {"error": type(ex).__name__}
        if use_labels:
            try:
                labeled = label_missing(rows, folder, key or "", limit, SECONDS - (time.time() - t0))
            except (Exception, SystemExit) as ex:  # noqa: BLE001 — 표시하지 못하면 낱말 규칙으로 판정한다
                labeled = {"error": type(ex).__name__}
            try:
                shared = share_missing(rows, folder, key or "", limit, SECONDS - (time.time() - t0))
            except (Exception, SystemExit) as ex:  # noqa: BLE001 — 묻지 못하면 적힌 갈래에만 업종을 건다
                shared = {"error": type(ex).__name__}
    report = {"enabled": True, "read": made, "industry_label": labeled, "industry_share": shared, **write(rows, folder, a.queue.parent / SERVICE_SPLIT / FILE, use_labels)}
    (a.queue.parent / "auto_table_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
