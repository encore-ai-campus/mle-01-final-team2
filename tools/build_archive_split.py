#!/usr/bin/env python3
"""마감 보관소 공고를 마감 시기로 나눠 학습·평가 후보 ID 목록을 만든다(2026-12-03 사용자 결정, 팀 검토 전).

- 입력: data/archive/closed/notices.jsonl(마감 공고, 지우지 않는 보관소). 원문은 복사하지 않고 ID·출처·마감일만 쓴다
- 나누기: 마감일(application_end)이 늦은 쪽 eval_ratio(기본 0.2)를 평가 후보, 나머지를 학습 후보로 둔다.
  같은 묶음(related_group_id: 같은 사업의 차수·재공고)은 묶음의 가장 늦은 마감일로 한쪽에만 넣는다
- 새는 것 막기: 이미 정답셋·평가·학습 파일(data/goldset*, data/goldsets, data/evaluations, data/sft, data/eval)에 나온 공고는
  used_before=true로 표시하고 평가 후보에서는 뺀다(학습 후보에만 남긴다)
- 마감일이 없는 공고는 어느 쪽에도 넣지 않고 건수만 센다
- 이용 조건(docs/meetings/MEETING_팀검토_결정표_20261203.md 'A-6'): K-Startup API는 이용허락범위 제한 없음, 기업마당은 전용 조건을 찾지 못했다.
  행마다 source_system을 남기고, --sources로 출처를 고를 수 있다
- 결과는 data/datasets/archive_split/<날짜>/ 에 쓴다(로컬 전용, git에 넣지 않는다)

사용:
  python tools/build_archive_split.py                       # 두 출처, 평가 20%
  python tools/build_archive_split.py --sources KSTARTUP --eval-ratio 0.3
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "archive" / "closed" / "notices.jsonl"
USED_DIRS = ("goldset", "goldsets", "evaluations", "sft", "eval")
OUT = ROOT / "data" / "datasets" / "archive_split"
ID_RE = re.compile(r"(?:BIZINFO:PBLN_\d+|KSTARTUP:\d+)")


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text(encoding="utf-8").split("\n") if line.strip()] if p.exists() else []


def used_ids(root: Path = ROOT / "data", dirs: tuple[str, ...] = USED_DIRS) -> set[str]:
    """정답셋·평가·학습 파일에 나온 공고 ID. 큰 파일도 글자로만 훑는다."""
    found: set[str] = set()
    for d in dirs:
        base = root / d
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix in (".json", ".jsonl", ".csv", ".tsv", ".txt"):
                try:
                    found.update(ID_RE.findall(p.read_text(encoding="utf-8", errors="ignore")))
                except OSError:
                    continue
    return found


def split(rows: list[dict], used: set[str], eval_ratio: float = 0.2, sources: tuple[str, ...] | None = None) -> dict:
    """{train: [...], eval: [...], undated: n, ...}. 같은 묶음은 한쪽에만, 쓰인 공고는 평가에서 뺀다."""
    if not 0 < eval_ratio < 1:
        raise ValueError("eval_ratio는 0과 1 사이")
    rows = [r for r in rows if not sources or r.get("source_system") in sources]
    dated = [r for r in rows if (r.get("application_end") or "")[:10]]
    undated = len(rows) - len(dated)
    group_end: dict[str, str] = {}
    for r in dated:
        g = r.get("related_group_id") or r["notice_id"]
        group_end[g] = max(group_end.get(g, ""), r["application_end"][:10])
    groups = sorted(group_end, key=lambda g: (group_end[g], g))
    n_eval = round(len(groups) * eval_ratio)
    eval_groups = set(groups[len(groups) - n_eval:]) if n_eval else set()
    cutoff = min((group_end[g] for g in eval_groups), default=None)
    train, ev, moved = [], [], 0
    for r in sorted(dated, key=lambda r: (r["application_end"][:10], r["notice_id"])):
        g = r.get("related_group_id") or r["notice_id"]
        row = {"notice_id": r["notice_id"], "source_system": r.get("source_system"), "application_end": r["application_end"][:10],
               "group": g, "used_before": r["notice_id"] in used}
        if g in eval_groups and not row["used_before"]:
            ev.append(row)
        else:
            moved += g in eval_groups
            train.append(row)
    return {"train": train, "eval": ev, "undated": undated, "eval_cutoff": cutoff, "used_moved_to_train": moved}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--eval-ratio", type=float, default=0.2)
    ap.add_argument("--sources", nargs="+", choices=["BIZINFO", "KSTARTUP"])
    ap.add_argument("--archive", type=Path, default=ARCHIVE)
    ap.add_argument("--out", type=Path, default=None, help="기본 data/datasets/archive_split/<오늘>")
    a = ap.parse_args(argv)
    res = split(_jsonl(a.archive), used_ids(), a.eval_ratio, tuple(a.sources) if a.sources else None)
    out = a.out or OUT / date.today().strftime("%Y%m%d")
    out.mkdir(parents=True, exist_ok=True)
    for k in ("train", "eval"):
        (out / f"{k}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in res[k]), encoding="utf-8")
    manifest = {"archive": a.archive.relative_to(ROOT).as_posix() if a.archive.is_relative_to(ROOT) else str(a.archive),
                "eval_ratio": a.eval_ratio, "sources": a.sources or ["BIZINFO", "KSTARTUP"], "eval_cutoff": res["eval_cutoff"],
                "counts": {k: len(res[k]) for k in ("train", "eval")}, "undated": res["undated"],
                "used_before_in_train": sum(r["used_before"] for r in res["train"]), "used_moved_to_train": res["used_moved_to_train"],
                "by_source": {k: dict(Counter(r["source_system"] for r in res[k])) for k in ("train", "eval")},
                "note": "ID 목록만 담는다. 원문은 보관소에서 ID로 읽는다. 이용 조건은 docs/meetings/MEETING_팀검토_결정표_20261203.md A-6"}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
