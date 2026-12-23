"""공고 단위 자동 처리(tools/auto_close.py)를 사람 검수와 **최종 판정**으로 견준다. 모델과 DB를 부르지 않는다.

조건 글자가 같은지가 아니라, 같은 기업에 같은 판정이 나오는지를 본다. 공고마다 가상 기업 60곳을 고정 난수로 만든다.
본문 요건만 견준다(API 구조 조건은 두 쪽 모두 뺀다). 결과는 공고 이름 없이 수와 다른 공고 번호만 낸다.

  python -m tools.measure_auto_close --prod data/eval/auto_review/prod_verified_whole_20261223.json \
      --ids data/eval/auto_review/verified50_titles_20261223.json \
      --cache data/eval/auto_review/llm_candidates_cache_20261223.json --drafts data/reviews/requirements/drafts
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import auto_close, review_draft  # noqa: E402
from tools import measure_auto_review as mar  # noqa: E402
from tools.graphrag import gold_bridge, label_eval  # noqa: E402
from tools.graphrag.evaluator import Profile, evaluate_notice  # noqa: E402
from tools.requirement_review_queue import source_hash, write_jsonl  # noqa: E402

BAD, OK, ASK = "NOT_ELIGIBLE", "ELIGIBLE", "NEEDS_CHECK"
SIDO = ["서울특별시", "부산광역시", "대구광역시", "인천광역시", "광주광역시", "대전광역시", "울산광역시", "세종특별자치시", "경기도",
        "강원특별자치도", "충청북도", "충청남도", "전북특별자치도", "전라남도", "경상북도", "경상남도", "제주특별자치도"]


def profiles(row: dict, k: int) -> list[Profile]:
    """가상 기업. 절반은 정답 지역에 두어 지역이 아닌 조건도 판정에 나타나게 한다."""
    rng = random.Random("vd" + row["notice_id"])
    rid = lambda x: label_eval.resolve_region(x)[0]  # noqa: E731
    sido = [rid(x) for x in SIDO]
    here = [rid(str(v)) for g in row["gold_conditions"] if g["field"] == "BUSINESS_LOCATION"
            for v in (g["value"] if isinstance(g["value"], list) else [g["value"]])]
    here, out = [x for x in here if x], []
    for i in range(k):
        pre, emp = rng.random() < .2, rng.choice([0, 2, 4, 8, 15, 40, 120, 350])
        out.append(Profile(
            region=rng.choice(here) if here and i % 2 else rng.choice(sido),
            business_age_years=None if pre else rng.choice([.5, 2, 2.5, 4, 6, 6.5, 8, 12, 25]), pre_founder=pre,
            founder_age=rng.choice([22, 27, 33, 38, 42, 55, 64]),
            applicant_type=["예비창업자"] if pre else rng.choice([["일반기업"], ["1인 창조기업"], ["일반기업"], ["대학"]]),
            business_types=rng.choice([[], [], ["소상공인"], ["중견기업"], ["협동조합"]]),
            certifications=rng.choice([[], [], ["벤처기업"], ["사회적기업"], ["여성기업"], ["기업부설연구소"]]),
            employees=emp, revenue_krw=rng.choice([5e7, 8e8, 5e9, 4e10, 2e11]),
            sme_status=rng.choice(["certified", "certified", "expected", None])))
    return out


def engine_input(rows: list[dict], auto: bool) -> dict[str, dict]:
    with tempfile.TemporaryDirectory() as t:
        d = Path(t) / "service"
        d.mkdir()
        keep = [{**{k: r.get(k) for k in auto_close.ar.INGEST_KEYS}, "missed_condition_candidates": r.get("missed_condition_candidates") or []}
                for r in rows]
        write_jsonl(d / ("auto_condition_gold.jsonl" if auto else "reviewed_condition_gold.jsonl"), keep)
        write_jsonl(d / "reviewed_logic_gold.jsonl", [] if auto else [
            {"notice_id": r["notice_id"], "review_status": "VERIFIED", "gold_logic_roots": r["gold_logic_roots"]}
            for r in rows if r.get("gold_logic_roots")])
        return gold_bridge.load(Path(t), ("service",))


def verdicts(gold: dict, nid: str, people: list[Profile], graph) -> list[str]:
    n = {"notice_id": nid, "source": "BIZINFO", "conditions": [], "text_requirements": "unparsed"}
    if nid in gold:
        gold_bridge.attach([n], {nid: gold[nid]})
    return [evaluate_notice(n, p, graph, today=date(2026, 12, 23))["verdict"] for p in people]


def tally(ids: list[str], human: dict, auto: dict) -> dict:
    c = Counter(x for i in ids for x in zip(human[i], auto[i]))
    n, said, truth = sum(c.values()), sum(v for (_, a), v in c.items() if a == BAD), sum(v for (h, _), v in c.items() if h == BAD)
    return {"notices": len(ids), "verdicts": n, "same": sum(v for (h, a), v in c.items() if h == a),
            "auto_not_eligible": said, "auto_not_eligible_right": c[(BAD, BAD)], "human_not_eligible": truth,
            "human_eligible": sum(v for (h, _), v in c.items() if h == OK), "auto_eligible": sum(v for (_, a), v in c.items() if a == OK),
            "notices_with_auto_not_eligible": sum(BAD in auto[i] for i in ids),
            "notices_wrong_not_eligible": [i for i in ids if any(a == BAD != h for h, a in zip(human[i], auto[i]))]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prod", type=Path, required=True)
    ap.add_argument("--ids", type=Path, required=True)
    ap.add_argument("--cache", type=Path, required=True)
    ap.add_argument("--drafts", type=Path, default=review_draft.DRAFT_DIR)
    ap.add_argument("--profiles", type=int, default=60)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    read = lambda p: json.loads(p.read_text(encoding="utf-8"))  # noqa: E731
    want, llm, drafts = {r["notice_id"] for r in read(a.ids)}, read(a.cache), review_draft.latest("luna", a.drafts)
    rows = [r for r in read(a.prod) if r["notice_id"] in want]
    closed, results, why = [], Counter(), Counter()
    for r in rows:
        q = {**r, "source_hash": source_hash(r["source_text"]), "source_field": "service.eligibility_sections", "stale_source": False,
             "prefill_candidates": mar.candidates({**r, "gold": r["gold_conditions"], "roots": r.get("gold_logic_roots")}, llm.get(r["notice_id"], []))}
        row, result, w = auto_close.close_row(q, drafts.get(r["notice_id"]))
        results[result] += 1
        why += w
        if row:
            closed.append(row)
    graph, H, A = label_eval.rg(), engine_input(rows, False), engine_input(closed, True)
    people = {r["notice_id"]: profiles(r, a.profiles) for r in rows}
    human = {i: verdicts(H, i, p, graph) for i, p in people.items()}
    auto = {i: verdicts(A, i, p, graph) for i, p in people.items()}
    order = sorted(people, key=lambda i: hashlib.sha256(("ar-split-1223" + i).encode()).hexdigest())
    half = len(order) // 2
    res = {"results": dict(results), "conditions": dict(why), "closed_with_value": sum(any(c["operator"] for c in r["gold_conditions"]) for r in closed),
           "A": tally(order[:half], human, auto), "B": tally(order[half:], human, auto), "all": tally(order, human, auto)}
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
