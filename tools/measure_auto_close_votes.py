"""자동 처리(tools/auto_close.py)에 '여러 번 읽고 합의'를 더했을 때를 사람 검수 50공고와 최종 판정으로 견준다. 로컬 실험, 모델·DB 호출 없음.

  python -m tools.measure_auto_close_votes A            # 보고 고치는 절반
  python -m tools.measure_auto_close_votes B            # 확인용 절반
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from tools import auto_close as ac
from tools import auto_close_vote as av
from tools import auto_review as ar
from tools import measure_auto_close as mc
from tools import review_draft as rd
from tools.graphrag import gold_bridge, label_eval
from tools.graphrag.evaluator import basic_conditions_met, evaluate_notice
from tools.requirement_review_queue import make_id, source_hash

M = ac.ROOT / "data/reviews/requirements/measure"
BAD, OK, BASIC, ASK = "미충족", "충족", "기본충족", "확인필요"


def rename(n: dict, ids: dict) -> dict:
    return {**n, "condition_id": ids.get(n["condition_id"], n["condition_id"])} if n.get("node_type") == "CONDITION_REF" else {**n, "children": [rename(k, ids) for k in n["children"]]}


def load(half: str | None):
    raw = json.loads((M / "prod_verified_raw_20261224.json").read_text(encoding="utf-8"))
    rows = []
    for r in raw:
        if not str(r["reviewed_at"]).startswith("2026-12-22"):
            continue
        p = r.get("payload") or {}
        rows.append({**{k: v for k, v in r.items() if k != "payload"}, "prefill_candidates": p.get("prefill_candidates") or [],
                     "source_hash": source_hash(r["source_text"]), "stale_source": False})
    rows.sort(key=lambda r: hashlib.sha256(("ar-split-1223" + r["notice_id"]).encode()).hexdigest())  # 팀장님 측정과 같은 나눔
    n = len(rows) // 2
    text, reads = {r["notice_id"]: r["source_text"] for r in rows}, [rd.latest("luna", M / f"read{k}") for k in (1, 2, 3)]
    for d in reads:  # 모델에는 연락처를 가려 보냈다. 근거 문구는 같은 자리의 원문으로 되돌린다
        for nid, rec in d.items():
            ids = {}
            for c in (rec.get("row") or {}).get("gold_conditions", []):
                ref = c["evidence_reference"]
                c["raw_text"] = text[nid][ref["start_char"]:ref["end_char"]]
                s, e = ref["start_char"], ref["end_char"]
                new = make_id(nid, c["condition_type"], s, e, c["raw_text"])
                ids[c["gold_condition_id"]], c["gold_condition_id"] = new, new
            if ids:
                rec["row"]["gold_logic_roots"] = [rename(t, ids) for t in rec["row"]["gold_logic_roots"]]
    return {"A": rows[:n], "B": rows[n:]}.get(half, rows), reads


def states(rows: list[dict], auto: bool, people: dict) -> dict[str, list[str]]:
    gold, graph, out = mc.engine_input(rows, auto), label_eval.rg(), {}
    for nid, ps in people.items():
        n = {"notice_id": nid, "source": "BIZINFO", "conditions": [], "text_requirements": "unparsed"}
        if nid in gold:
            gold_bridge.attach([n], {nid: gold[nid]})
        out[nid] = []
        for p in ps:
            r = evaluate_notice(n, p, graph, today=date(2026, 12, 23))
            out[nid].append({"NOT_ELIGIBLE": BAD, "ELIGIBLE": OK}.get(r["verdict"]) or (BASIC if basic_conditions_met(r) else ASK))
    return out


def tally(human: dict, auto: dict) -> dict:
    c = Counter(x for i in human for x in zip(human[i], auto[i]))
    said = sum(v for (_, a), v in c.items() if a == BAD)
    wrong = {i: sum(a == BAD != h for h, a in zip(human[i], auto[i])) for i in human}
    return {"판정": sum(c.values()), "4구분 같음": sum(v for (h, a), v in c.items() if h == a),
            "자동": {s: sum(v for (_, a), v in c.items() if a == s) for s in (OK, BASIC, ASK, BAD)},
            "사람": {s: sum(v for (h, _), v in c.items() if h == s) for s in (OK, BASIC, ASK, BAD)},
            "미충족 맞음": f"{c[(BAD, BAD)]}/{said}", "사람 미충족 찾음": f"{c[(BAD, BAD)]}/{sum(v for (h, _), v in c.items() if h == BAD)}",
            "틀린 미충족 공고": {i: n for i, n in wrong.items() if n}, "충족 틀림": sum(v for (h, a), v in c.items() if a == OK != h)}


def close_all(rows, reads, close) -> tuple[list[dict], Counter, Counter]:
    out, res, why = [], Counter(), Counter()
    for r in rows:
        row, result, w = close(r, [d.get(r["notice_id"]) for d in reads])
        res[result] += 1
        why += w
        if row:
            out.append(row)
    return out, res, why


def baseline(k: int):
    return lambda r, recs: ac.close_row(r, recs[k])


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    rows, reads = load(sys.argv[1] if len(sys.argv) > 1 else None)
    people = {r["notice_id"]: mc.profiles(r, 60) for r in rows}
    human = states(rows, False, people)
    for name, fn in {"기준(1번째 읽기)": baseline(0), "기준(2번째)": baseline(1), "기준(3번째)": baseline(2), "합의(2/3, 참고)": lambda r, recs: av.close_row(r, recs, 2), "합의(3/3, 채택)": av.close_row}.items():
        closed, res, why = close_all(rows, reads, fn)
        print(f"\n## {name}", dict(res), dict(why.most_common()))
        print(json.dumps(tally(human, states(closed, True, people)), ensure_ascii=False))


if __name__ == "__main__":
    main()
