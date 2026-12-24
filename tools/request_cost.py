"""요청별 비용 기록(data/reviews/request_cost.jsonl, api/core/cost.py) 요약. 읽기만 한다.

  python -m tools.request_cost                 # 전체
  python -m tools.request_cost --since 2026-12-24
서버: docker compose ... exec api python -m tools.request_cost
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "data" / "reviews" / "request_cost.jsonl"


def load(path: Path, since: str = "") -> list[dict]:
    rows = []
    for p in (path.with_name(path.name + ".1"), path):
        for line in p.read_text(encoding="utf-8").splitlines() if p.exists() else []:
            try:
                r = json.loads(line)
            except ValueError:  # 쓰다 끊긴 줄
                continue
            if r["at"] >= since:
                rows.append(r)
    return rows


def pct(values: list[float], p: float) -> float:
    s = sorted(values)
    return s[max(0, math.ceil(p / 100 * len(s)) - 1)]


def summarize(rows: list[dict]) -> list[dict]:
    """기능(채팅은 에이전트까지)마다 한 줄, 마지막은 전체. 비용을 모르는 요청(priced=false)은 평균에서 빼고 수를 따로 적는다."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[r["feature"] + (":" + "+".join(r["agents"]) if r.get("agents") else "")].append(r)
    out = []
    for name, rs in [*sorted(groups.items()), ("전체", rows)]:
        usd = [r["usd"] for r in rs if r["priced"]]
        out.append({"group": name, "requests": len(rs), "unpriced": len(rs) - len(usd), "usd_sum": sum(usd),
                    "usd_mean": sum(usd) / len(usd) if usd else None, "usd_p50": pct(usd, 50) if usd else None,
                    "usd_p95": pct(usd, 95) if usd else None, "external_requests": sum(1 for r in rs if r["usd_external"] > 0),
                    "tokens_in_mean": sum(r["tokens_in"] for r in rs) / len(rs), "tokens_out_mean": sum(r["tokens_out"] for r in rs) / len(rs)})
    return out


def table(groups: list[dict]) -> str:
    def usd(v):
        return "-" if v is None else f"{v:.6f}"

    lines = ["| 요청 | 건수 | 비용 모름 | 평균 USD | p50 | p95 | 합계 USD | 외부 모델 쓴 건 | 입력 토큰 평균 | 출력 토큰 평균 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    lines += [f"| {g['group']} | {g['requests']} | {g['unpriced']} | {usd(g['usd_mean'])} | {usd(g['usd_p50'])} | {usd(g['usd_p95'])} | "
              f"{usd(g['usd_sum'])} | {g['external_requests']} | {g['tokens_in_mean']:.0f} | {g['tokens_out_mean']:.0f} |" for g in groups]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="요청별 비용 요약")
    ap.add_argument("path", nargs="?", type=Path, default=PATH)
    ap.add_argument("--since", default="", help="이 날짜(UTC, YYYY-MM-DD)부터")
    a = ap.parse_args(argv)
    rows = load(a.path, a.since)
    print(table(summarize(rows)) if rows else "기록이 없습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
