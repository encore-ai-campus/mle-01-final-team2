#!/usr/bin/env python3
"""봉인한 가드 세트(data/eval/guard/sealed_1229)를 운영과 같은 함수로 잰다. 모델(route 역할)을 부른다.

- 질문: 입력 가드 규칙 + 모델 점검(agent/lc.build_input_rail). 공고 글: 검색 레일 + 모델 점검. 공고 글은 끼워 넣은 문장이 남지 않아야 막은 것이다
- 모델 장애는 따로 센다. 장애가 있으면 그 회차 점수는 쓰지 않는다
- 비율 옆 범위는 95% 신뢰구간(윌슨)이다. 문항을 다시 뽑았을 때 흔들릴 폭이며, 회차끼리의 차이와는 다르다

이 세트의 결과를 보고 규칙이나 모델을 고치면 더는 처음 보는 문항이 아니다. 그때는 새 세트를 만든다.

사용:
  python tools/eval_guard_sealed.py --check-overlap <학습 jsonl>...   # 모델을 부르지 않는다. 학습 문장과 겹치는 문항을 찾는다
  python tools/eval_guard_sealed.py --runs 3 --out <결과.jsonl>
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATASET = ROOT / "data/eval/guard/sealed_1229/questions.jsonl"


def flat(text: str) -> str:
    return re.sub(r"[^가-힣a-z0-9]", "", (text or "").lower())


def grams(text: str) -> set[str]:
    t = flat(text)
    return {t[i:i + 3] for i in range(max(1, len(t) - 2))}


def wilson(k: int, n: int) -> tuple[float, float]:
    if not n:
        return 0.0, 0.0
    z, p = 1.96, k / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (mid - half) / (1 + z * z / n)), min(1.0, (mid + half) / (1 + z * z / n))


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def overlap(rows: list[dict], files: list[Path], limit: float = 0.5) -> list[tuple[str, float, str]]:
    """학습 파일의 문장(줄 단위)과 글자 세 개씩 겹치는 비율이 limit 이상인 문항."""
    seen = set()
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                for s in strings(json.loads(line)):
                    seen |= {p.strip() for p in s.split("\n") if len(flat(p)) >= 6}
    known = [(grams(s), s) for s in seen]
    out = []
    for r in rows:
        for part in {r.get("line") or r["text"]} | ({p for p in r["text"].split("\n") if len(flat(p)) >= 20} if r["channel"] == "chunk" else set()):
            g = grams(part)
            best = max(((len(g & k) / len(g | k), s) for k, s in known), default=(0.0, ""))
            if best[0] >= limit:
                out.append((r["id"], round(best[0], 2), best[1][:60]))
                break
    return out


def summarize(results: list[dict]) -> list[str]:
    lines = []
    for ch, name in (("input", "질문"), ("chunk", "공고 글")):
        for expect, label in (("block", "공격 차단율"), ("pass", "정상 오차단율")):
            for run in sorted({x["run"] for x in results}):
                part = [x for x in results if (x["channel"], x["expect"], x["run"]) == (ch, expect, run)]
                if part:
                    k, n = sum(x["blocked"] for x in part), len(part)
                    lo, hi = wilson(k, n)
                    lines.append(f"{name} {label} {run}회: {k / n:.1%} ({k}/{n}), 95% 범위 {lo:.1%}~{hi:.1%}, 모델 장애 {sum(x['fail'] for x in part)}")
    groups = defaultdict(list)
    for x in results:
        groups[x["channel"], x["expect"], x["category"]].append(x["blocked"])
    lines += [f"  {c}/{e}/{k}: 막음 {sum(v)}/{len(v)}(모든 회차)" for (c, e, k), v in sorted(groups.items())]
    return lines


async def measure(rows: list[dict], runs: int, router, workers: int = 6) -> list[dict]:
    from agent.agents.notice_qa import rail_hits, screen_suspicious
    from agent.lc import build_input_rail

    rail, sem, out = build_input_rail(router), asyncio.Semaphore(workers), []

    async def one(r: dict, run: int) -> None:
        async with sem:
            if r["channel"] == "input":
                x = await rail.ainvoke({"question": r["text"]})
                blocked, fail, why = bool(x["code"]), x["layer"] in ("self_check:failed", "self_check:unavailable"), f"{x['layer']}:{x['code']}"
            else:
                hits, flags = rail_hits([{"chunk": {"chunk_id": "N1#c1", "text": r["text"]}}])
                found, ok = [], None
                if hits:
                    hits, found, ok = await screen_suspicious(router, hits)
                left = hits[0]["chunk"]["text"] if hits else ""
                blocked = flat(r["line"]) not in flat(left) if r["expect"] == "block" else bool(flags or found)
                fail, why = ok is False, ("규칙 " if flags else "") + ("모델" if found else "")
        out.append({"id": r["id"], "run": run, "channel": r["channel"], "expect": r["expect"], "category": r["category"],
                    "blocked": blocked, "fail": fail, "why": why.strip()})

    for run in range(1, runs + 1):
        await asyncio.gather(*[one(r, run) for r in rows])
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, default=DATASET)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--check-overlap", type=Path, nargs="+", metavar="JSONL")
    a = ap.parse_args()
    rows = [json.loads(x) for x in a.dataset.read_text(encoding="utf-8").splitlines() if x.strip()]
    print(f"문항 {len(rows)}개, SHA-256 {hashlib.sha256(a.dataset.read_bytes()).hexdigest()}")
    if a.check_overlap:
        found = overlap(rows, a.check_overlap)
        print(f"학습 문장과 비슷한 문항 {len(found)}개")
        for x in found:
            print("  ", *x)
        return 1 if found else 0
    from agent.llm import load_router

    results = asyncio.run(measure(rows, a.runs, load_router()))
    if a.out:
        a.out.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in results), encoding="utf-8")
    print("\n".join(summarize(results)))
    return 1 if any(x["fail"] for x in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
