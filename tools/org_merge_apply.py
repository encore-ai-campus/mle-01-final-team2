#!/usr/bin/env python3
"""검수한 기관 병합 목록(tools/org_merge_list.py 출력 CSV)을 Aura에 반영한다(2026-12-02 정규화 점검 P1, 팀장 요청).

묶음마다 한 트랜잭션으로
  1. '합침' 노드에 붙은 공고 관계(ANNOUNCED_BY·EXECUTED_BY)를 '남김' 노드로 옮긴다(같은 공고-기관 관계가 이미 있으면 하나로).
  2. 관계가 하나도 안 남은 '합침' 노드를 지운다(DETACH가 아닌 DELETE라 관계가 남아 있으면 실패하고 묶음 전체가 취소된다).
  3. '남김' 노드에 다른 표기를 aliases로 적는다(build.py export와 같은 값).

안전장치
  - 기본은 미리보기(읽기 전용). 쓰기는 `--apply --confirm-host <NEO4J_URI 호스트>`가 둘 다 있어야 한다.
  - 검수 칸이 O로 시작하는 묶음만 다룬다. X·빈칸 묶음은 건너뛴다.
  - DB의 id·이름이 CSV와 다르거나, '합침' 노드에 공고 관계 말고 다른 관계가 있으면 그 묶음은 건너뛴다.
  - 쓰기 전에 다룰 노드·관계를 `--backup` JSON으로 저장한다(되돌릴 때 쓴다).
  - 이 도구는 Organization 노드와 그 공고 관계만 건드린다.

사용
  python tools/org_merge_apply.py --csv data/eval/org_merge_list_20261202.csv                              # 미리보기
  python tools/org_merge_apply.py --csv data/eval/org_merge_list_20261202.csv --apply --confirm-host <호스트>
종료 코드: 0 정상, 2 CSV 형식 오류, 3 건너뛴 묶음 있음(미리보기), 4 --confirm-host가 실제 호스트와 다름
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

RELS = ("ANNOUNCED_BY", "EXECUTED_BY")


def read_groups(path: Path) -> tuple[list[dict], list[str]]:
    """CSV -> (반영할 묶음, 오류). 묶음: {"no", "keep": {"id","name"}, "merge": [{"id","name"}], "aliases"}.
    검수 칸은 '남김' 줄 기준이다. O로 시작하면 반영, 그 밖(X·빈칸)은 뺀다."""
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    by_no: dict[str, dict] = {}
    errors = []
    for r in rows:
        g = by_no.setdefault(r["묶음"], {"no": r["묶음"], "keep": None, "merge": [], "ok": False})
        item = {"id": r["org_id"].strip(), "name": r["표기"]}
        if r["역할"] == "남김":
            if g["keep"]:
                errors.append(f"묶음 {r['묶음']}: 남김이 둘 이상")
            g["keep"] = item
            g["ok"] = r["검수(O/X)"].strip().upper().startswith("O")
        elif r["역할"] == "합침":
            g["merge"].append(item)
        else:
            errors.append(f"묶음 {r['묶음']}: 알 수 없는 역할 {r['역할']!r}")
    groups = []
    seen: set[str] = set()
    for g in by_no.values():
        if not g["keep"] or not g["merge"]:
            errors.append(f"묶음 {g['no']}: 남김 또는 합침이 없음")
            continue
        ids = [g["keep"]["id"]] + [m["id"] for m in g["merge"]]
        if seen & set(ids) or len(set(ids)) != len(ids):
            errors.append(f"묶음 {g['no']}: 다른 묶음과 id가 겹침")
        seen |= set(ids)
        if g["ok"]:
            groups.append({"no": g["no"], "keep": g["keep"], "merge": g["merge"],
                           "aliases": sorted({m["name"].strip() for m in g["merge"]} - {g["keep"]["name"].strip()})})
    return groups, errors


READ_NODES = ("UNWIND $ids AS id OPTIONAL MATCH (o:Organization {org_id: id}) "
              "RETURN id, o.name AS name, "
              "[(o)-[r]-(x) | {type: type(r), incoming: endNode(r) = o, other: coalesce(x.notice_id, elementId(x)), props: properties(r)}] AS rels")

# 관계 타입은 파라미터로 못 넘겨 RELS 상수로만 채운다
MOVE = {t: f"""
MATCH (old:Organization {{org_id: $old}})<-[r:{t}]-(n:Notice)
MATCH (keep:Organization {{org_id: $keep}})
MERGE (n)-[r2:{t}]->(keep)
SET r2.source_field = coalesce(r2.source_field, r.source_field)
DELETE r
RETURN count(*) AS moved
""" for t in RELS}
DROP = "MATCH (old:Organization {org_id: $old}) DELETE old RETURN count(*) AS deleted"
ALIASES = "MATCH (keep:Organization {org_id: $keep}) SET keep.aliases = $aliases RETURN keep.org_id AS id"


def check_group(g: dict, db_nodes: dict) -> str | None:
    """DB 상태가 CSV와 맞는지. 문제가 있으면 이유 문자열."""
    for item in [g["keep"]] + g["merge"]:
        n = db_nodes.get(item["id"])
        if not n or n["name"] is None:
            return f"{item['id']} 노드가 DB에 없음"
        if n["name"] != item["name"]:
            return f"{item['id']} 이름이 다름(DB {n['name']!r}, CSV {item['name']!r})"
    for m in g["merge"]:
        other = [r for r in db_nodes[m["id"]]["rels"] if r["type"] not in RELS or not r["incoming"]]
        if other:
            return f"{m['id']}에 공고 관계 말고 다른 관계 {len(other)}개"
    return None


def apply_group(tx, g: dict) -> dict:
    moved = deleted = 0
    for m in g["merge"]:
        for t in RELS:
            moved += tx.run(MOVE[t], old=m["id"], keep=g["keep"]["id"]).single()["moved"]
        deleted += tx.run(DROP, old=m["id"]).single()["deleted"]
    tx.run(ALIASES, keep=g["keep"]["id"], aliases=g["aliases"]).consume()
    return {"moved": moved, "deleted": deleted}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--apply", action="store_true", help="실제로 쓴다(--confirm-host와 함께)")
    ap.add_argument("--confirm-host", help="쓸 DB 호스트를 다시 적는다(NEO4J_URI의 호스트)")
    ap.add_argument("--backup", type=Path, help="쓰기 전 상태 저장 경로(기본 data/eval/org_merge_backup_<시각>.json)")
    a = ap.parse_args()

    groups, errors = read_groups(a.csv)
    if errors:
        print("CSV 오류:\n  " + "\n  ".join(errors))
        return 2
    import sync_graph_neo4j as L
    from neo4j import READ_ACCESS, WRITE_ACCESS
    driver, db, host = L.connect()
    if a.apply and a.confirm_host != host:
        print(f"--confirm-host({a.confirm_host})가 접속 호스트({host})와 다르다. 쓰지 않는다.")
        return 4
    ids = [x["id"] for g in groups for x in [g["keep"]] + g["merge"]]
    with driver:
        with driver.session(database=db, default_access_mode=READ_ACCESS, notifications_min_severity="OFF") as s:
            db_nodes = {r["id"]: r for r in s.run(READ_NODES, ids=ids).data()}
        ready, skipped = [], []
        for g in groups:
            why = check_group(g, db_nodes)
            (skipped.append((g, why)) if why else ready.append(g))
        rels = sum(len(db_nodes[m["id"]]["rels"]) for g in ready for m in g["merge"])
        print(f"DB {host} | 반영할 묶음 {len(ready)}개, 지울 노드 {sum(len(g['merge']) for g in ready)}개, 옮길 관계 {rels}개")
        for g, why in skipped:
            print(f"  건너뜀 묶음 {g['no']}: {why}")
        if not a.apply:
            print("미리보기만 했다(쓰지 않음). 반영: --apply --confirm-host " + host)
            return 3 if skipped else 0

        backup = a.backup or Path(f"data/eval/org_merge_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(json.dumps({"host": host, "at": datetime.now(timezone.utc).isoformat(), "groups": ready,
                                      "nodes": {i: db_nodes[i] for g in ready for i in [g["keep"]["id"]] + [m["id"] for m in g["merge"]]}},
                                     ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"백업: {backup}")
        total = {"moved": 0, "deleted": 0}
        with driver.session(database=db, default_access_mode=WRITE_ACCESS, notifications_min_severity="OFF") as s:
            for g in ready:
                r = s.execute_write(apply_group, g)
                total = {k: total[k] + r[k] for k in total}
        print(f"반영 끝: 옮긴 관계 {total['moved']}개, 지운 노드 {total['deleted']}개")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
