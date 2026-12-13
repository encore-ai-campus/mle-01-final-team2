#!/usr/bin/env python3
"""조건→개념 연결(ABOUT)이 의미상 맞는지 사람이 볼 층화 표본을 뽑고, 채운 표로 정밀도를 계산한다(Aura 읽기 전용).

강사 피드백 ③(2026-12-11): 연결률 99.89%는 '연결됐는가'만 본 형식 지표다. 이 도구는 '맞게 연결됐는가'를 잰다.

층(stratum):
- applicant_type_exact: 신청자 유형 중 원문 라벨과 개념 이름이 같은 연결(대부분). 무작위 표본
- applicant_type_alias: 라벨과 개념 이름이 다른 연결(별칭 사전 경유). 전수
- region: 지역 연결. 무작위 표본
- business_type / industry / certification: 작아서 전수
층마다 가중치(모집단 수 / 표본 수)를 적어 두고, 전체 정밀도는 가중 평균으로 낸다.

사용:
  python tools/sample_concept_links.py sample --out data/eval/concept_link_review/sample.csv [--seed 20261213]
  python tools/sample_concept_links.py score data/eval/concept_link_review/sample.csv
표의 '판정' 칸에 O(맞음)·X(틀림)·?(모름)를 적는다. ?는 정밀도 계산에서 뺀다.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

QUERY = """
MATCH (n:Notice)-[:HAS_REQUIREMENT]->(:Requirement)-[r:HAS_CONDITION]->(c:Condition)-[:ABOUT]->(k:Concept)
RETURN n.notice_id AS notice_id, n.title AS title, c.cond_id AS cond_id, c.attribute AS attribute,
       c.value AS value, r.evidence AS evidence, k.concept_id AS concept_id, k.name AS concept_name
"""
SAMPLE_SIZES = {"applicant_type_exact": 30, "region": 30}  # 나머지 층은 전수
FIELDS = ["id", "stratum", "weight", "notice_id", "title", "attribute", "evidence", "surface", "concept_id",
          "concept_name", "hint", "claude_1차", "claude_메모", "판정", "메모"]


def surface(value: str | None) -> list[str]:
    try:
        v = json.loads(value) if value else None
    except (TypeError, ValueError):
        return [str(value)]
    if isinstance(v, dict):
        return [str(x) for x in (v.get("labels") or v.get("options") or [])]
    if isinstance(v, list):
        return [str(x) for x in v]
    return [] if v is None else [str(v)]


def stratum(row: dict) -> str:
    a = row["attribute"]
    if a == "applicant_type":
        return "applicant_type_exact" if row["concept_name"] in surface(row["value"]) else "applicant_type_alias"
    return a


def hint(row: dict) -> str:
    """사람이 먼저 볼 곳을 짚는다(판정이 아니다)."""
    ev = row.get("evidence") or ""
    name = row["concept_name"] or ""
    if "예비" in ev and "예비" not in name:
        return "근거에 '예비'가 있는데 개념에는 없음"
    if row["attribute"] != "region" and name not in surface(row["value"]) and name not in ev:
        return "개념 이름이 라벨·근거에 그대로 나오지 않음"
    return ""


def load_links() -> list[dict]:
    import sync_graph_neo4j as L
    from neo4j import READ_ACCESS

    driver, db, _ = L.connect()
    try:
        with driver.session(database=db, default_access_mode=READ_ACCESS, notifications_min_severity="OFF") as s:
            return s.run(QUERY).data()
    finally:
        driver.close()


def draw(links: list[dict], seed: int) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for x in sorted(links, key=lambda r: (r["cond_id"] or "", r["concept_id"] or "")):
        groups[stratum(x)].append(x)
    rng = random.Random(seed)
    out = []
    for name in sorted(groups):
        pop = groups[name]
        k = min(SAMPLE_SIZES.get(name, len(pop)), len(pop))
        pick = rng.sample(pop, k) if k < len(pop) else pop
        for x in pick:
            out.append({**x, "stratum": name, "weight": round(len(pop) / k, 3)})
    for i, x in enumerate(out, 1):
        x.update(id=i, surface=" | ".join(surface(x["value"])), hint=hint(x))
    return out


def score(rows: list[dict], col: str = "판정") -> dict:
    per: dict[str, dict] = {}
    for r in rows:
        s = per.setdefault(r["stratum"], {"weight": float(r["weight"]), "O": 0, "X": 0, "?": 0, "blank": 0})
        mark = (r.get(col) or "").strip().upper()
        s[mark if mark in ("O", "X", "?") else "blank"] += 1
    num = den = 0.0
    for s in per.values():
        judged = s["O"] + s["X"]
        s["precision"] = round(s["O"] / judged, 4) if judged else None
        num += s["O"] * s["weight"]
        den += judged * s["weight"]
    return {"strata": per, "weighted_precision": round(num / den, 4) if den else None,
            "unjudged": sum(s["blank"] for s in per.values())}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sample")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seed", type=int, default=20261213)
    q = sub.add_parser("score")
    q.add_argument("csv", type=Path)
    q.add_argument("--col", default="판정", help="판정 칸 이름(사람 검수 전에는 claude_1차로 1차 검토만 셀 수 있다)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "sample":
        links = load_links()
        rows = draw(links, a.seed)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with a.out.open("w", encoding="utf-8-sig", newline="") as f:  # 엑셀에서 한글이 깨지지 않게 BOM
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        counts: dict[str, int] = defaultdict(int)
        for x in links:
            counts[stratum(x)] += 1
        print(f"연결 {len(links)}개 → 표본 {len(rows)}개: {a.out}")
        for name in sorted(counts):
            n = sum(1 for r in rows if r["stratum"] == name)
            print(f"  {name}: 모집단 {counts[name]}, 표본 {n}, 짚은 곳 {sum(1 for r in rows if r['stratum'] == name and r['hint'])}")
    else:
        with a.csv.open(encoding="utf-8-sig") as f:
            print(json.dumps(score(list(csv.DictReader(f)), a.col), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
