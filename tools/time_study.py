"""기업 사용자의 시간 절감 시험: 기록표를 만들고, 채운 기록으로 결과를 낸다(2026-12-23).

한 사람이 '직접 찾기'와 '지원각'을 모두 쓴다. 익숙해지는 효과가 한쪽에 몰리지 않게 순서와 과제 묶음을 네 가지로 돌린다.
진행 방법: docs/guides/GUIDE_시간절감_사용자시험_v0.1.md

  python tools/time_study.py make --people 8 --out <기록.csv>
  python tools/time_study.py score --csv <기록.csv> --out <결과.json>
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from pathlib import Path

METHODS = ("직접 찾기", "지원각")
TASKS = ("1 신청할 공고 찾기", "2 자격 확인", "3 서류와 마감 정리")
LIMIT = 900  # 과제 하나에 15분. 못 끝내면 900초로 적고 '못 끝냄'
HEAD = ["참가자", "회차", "방법", "과제 묶음", "과제", "걸린 시간(초)", "끝냈나(예/아니오)", "정답(예/아니오)", "메모"]
MIN_PEOPLE = 5


def plan(people: int) -> list[dict]:
    rows = []
    for p in range(people):
        methods = METHODS if p % 2 == 0 else METHODS[::-1]
        sets = ("가", "나") if p % 4 < 2 else ("나", "가")
        for turn, (method, group) in enumerate(zip(methods, sets, strict=True), 1):
            rows += [dict(zip(HEAD, [f"P{p + 1:02d}", turn, method, group, t, "", "", "", ""], strict=True)) for t in TASKS]
    return rows


def yes(row: dict, key: str) -> bool:
    v = (row.get(key) or "").strip()
    if v not in ("예", "아니오"):
        raise SystemExit(f"{row['참가자']} {row['방법']} {row['과제']}: '{key}' 칸에는 예 또는 아니오를 적습니다")
    return v == "예"


def score(rows: list[dict], seed: int = 20261223) -> dict:
    done: dict = {}
    for r in rows:
        try:
            sec = float(r["걸린 시간(초)"])
        except ValueError:
            raise SystemExit(f"{r['참가자']} {r['방법']} {r['과제']}: 걸린 시간이 비었습니다") from None
        if not 0 < sec <= LIMIT:
            raise SystemExit(f"{r['참가자']} {r['방법']} {r['과제']}: 시간은 1~{LIMIT}초입니다")
        key = (r["참가자"], r["방법"], r["과제"])
        if key in done:
            raise SystemExit(f"{key} 기록이 두 번 있습니다")
        done[key] = {"sec": sec, "finished": yes(r, "끝냈나(예/아니오)"), "correct": yes(r, "정답(예/아니오)")}
    people = sorted({k[0] for k in done})
    missing = [(p, m, t) for p in people for m in METHODS for t in TASKS if (p, m, t) not in done]
    if missing:
        raise SystemExit(f"빠진 기록 {len(missing)}개: {missing[:3]}")

    def summary(tasks: tuple) -> dict:
        tot = {m: [sum(done[p, m, t]["sec"] for t in tasks) for p in people] for m in METHODS}
        save = [1 - b / a for a, b in zip(tot[METHODS[0]], tot[METHODS[1]], strict=True)]  # 사람마다 줄어든 비율
        rnd = random.Random(seed)
        boot = sorted(statistics.median(rnd.choices(save, k=len(save))) for _ in range(4000))
        n = len(people) * len(tasks)
        return {"시간 중앙값(초)": {m: statistics.median(v) for m, v in tot.items()},
                "줄어든 비율 중앙값": round(statistics.median(save), 3), "95% 구간": [round(boot[100], 3), round(boot[3899], 3)],
                "빨라진 사람": f"{sum(s > 0 for s in save)}/{len(save)}",
                "정답": {m: f"{sum(done[p, m, t]['correct'] for p in people for t in tasks)}/{n}" for m in METHODS},
                "못 끝냄": {m: sum(not done[p, m, t]["finished"] for p in people for t in tasks) for m in METHODS}}

    res = {"참가자": len(people), "전체": summary(TASKS), "과제별": {t: summary((t,)) for t in TASKS}}
    if len(people) < MIN_PEOPLE:
        res["주의"] = f"참가자가 {MIN_PEOPLE}명보다 적습니다. 시간 절감의 근거로 쓰지 않습니다"
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="시간 절감 사용자 시험")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--people", type=int, default=8)
    m.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("score")
    s.add_argument("--csv", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "make":
        if a.out.exists():
            raise SystemExit(f"{a.out}가 이미 있습니다. 적은 기록을 덮어쓰지 않습니다")
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with a.out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, HEAD)
            w.writeheader()
            w.writerows(plan(a.people))
        print(f"참가자 {a.people}명 기록표: {a.out}")
        return 0
    with a.csv.open(encoding="utf-8-sig", newline="") as f:
        res = score(list(csv.DictReader(f)))
    a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
