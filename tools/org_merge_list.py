#!/usr/bin/env python3
"""Aura 기관(Organization) 중복 병합 목록을 만든다(2026-12-02 정규화 점검 P1). 읽기 전용, 쓰지 않는다.

같은 묶음 = `graphrag.build.org_key`가 같은 기관 노드. 남길 노드는 export 규칙(`org_index`)과 같게 고른다:
공고 연결이 가장 많은 표기(같으면 짧은 것, 그다음 가나다순). 그래서 남길 id = 대표 표기의 해시 = 다음 export가 만들 id.

사용
  python tools/org_merge_list.py --out data/eval/org_merge_list_20261202.csv
출력 CSV(엑셀용 UTF-8 BOM): 묶음마다 '남김' 1행 + '합침' 행들. `검수` 칸에 사람이 O(같은 기관)·X(다른 기관)를 적는다.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sync_graph_neo4j as L  # noqa: E402
from graphrag.build import org_key  # noqa: E402

QUERY = ("MATCH (o:Organization) "
         "RETURN o.org_id AS id, o.name AS name, "
         "COUNT { (o)<-[:ANNOUNCED_BY]-() } AS announced, COUNT { (o)<-[:EXECUTED_BY]-() } AS executed")


def merge_groups(rows: list[dict]) -> list[dict]:
    """기관 행들 -> 중복 묶음 목록. 각 묶음: key, keep(행), merge(행 목록). 한 노드뿐인 키는 뺀다."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(org_key(r["name"]), []).append({**r, "links": r["announced"] + r["executed"]})
    out = []
    for key, members in sorted(groups.items()):
        if len(members) < 2:
            continue
        keep = min(members, key=lambda m: (-m["links"], len(m["name"]), m["name"]))
        out.append({"key": key, "keep": keep, "merge": sorted((m for m in members if m is not keep), key=lambda m: -m["links"])})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    from neo4j import READ_ACCESS
    driver, db, host = L.connect()
    with driver, driver.session(database=db, default_access_mode=READ_ACCESS, notifications_min_severity="OFF") as s:
        rows = s.run(QUERY).data()
    groups = merge_groups(rows)
    mismatch = [g["keep"]["id"] for g in groups
                if g["keep"]["id"] != f"ORG:{hashlib.sha1(g['keep']['name'].strip().encode()).hexdigest()[:12]}"]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["묶음", "비교키", "역할", "org_id", "표기", "공고기관_연결", "수행기관_연결", "검수(O/X)", "메모"])
        for i, g in enumerate(groups, 1):
            for role, m in [("남김", g["keep"])] + [("합침", m) for m in g["merge"]]:
                w.writerow([i, g["key"], role, m["id"], m["name"], m["announced"], m["executed"], "", ""])
    moved = sum(m["links"] for g in groups for m in g["merge"])
    print(f"DB {host} (읽기 전용) 기관 {len(rows):,}개")
    print(f"중복 묶음 {len(groups)}개, 없앨 노드 {sum(len(g['merge']) for g in groups)}개, 옮길 관계 {moved}개 → {a.out}")
    if mismatch:
        print(f"주의: 남길 id가 대표 표기 해시와 다른 묶음 {len(mismatch)}개(옛 규칙으로 만든 id가 아님): {mismatch[:5]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
