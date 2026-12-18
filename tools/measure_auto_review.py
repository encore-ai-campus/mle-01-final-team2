"""자동 분류(tools/auto_review.py)의 종류별 정밀도를 사람 검수 정답으로 잰다(1단계, 운영 변경 없음).

기준 자료(사람 검수)
- 조건 정답 v1.3 30공고(공고 요약 자격 문장). 이 중 24공고는 9B 학습에 들어갔으므로(`data/sft/conditions_v3`의 gold_train24)
  9B 정밀도가 높게 나올 수 있다. 학습에 안 쓴 6공고(test6)와 운영 검수 완료 행을 '학습 밖'으로 따로 센다
- 운영 검수 큐의 검수 완료 행(--prod, Supabase에서 읽기만 해서 저장한 JSON)

방법: 공고마다 검수 큐와 같은 방식으로 규칙 후보(rule_prefill)와 9B 후보(운영 vLLM, 학습 때와 같은 지시)를 만들고, 모든 종류를 켠
정책으로 분류한다. 판정에 쓰는 9B 후보마다 같은 근거 위치에 속성 묶음·연산자·값이 같은 정답이 있으면 맞음으로 센다.
종류(속성 묶음 × 규칙 일치 여부)별 정밀도·윌슨 하한과, 실제 정책(GREEN만)의 정밀도를 낸다.

사용:
  python -m tools.measure_auto_review --prod data/eval/auto_review/prod_verified_20261218.json \
      --out data/eval/auto_review/measure_20261218.json      # VLLM_BASE_URL·VLLM_API_KEY 필요(9B 후보는 --cache에 저장)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import auto_review as ar  # noqa: E402

GOLD = ROOT / "data/goldsets/conditions/v1.3/20261129/final30/development/reviewed_condition_gold.jsonl"
GOLD_LOGIC = GOLD.with_name("reviewed_logic_gold.jsonl")
SFT_MANIFEST = ROOT / "data/sft/conditions_v1/manifest.json"


def service_rows(cond: Path) -> list[dict]:
    """운영 검수 반영 파일(reviewed_condition_gold.jsonl 모양, 예: 동료 검수 PR #403)을 기준 행으로. 구역 정보가 없으면 원문 전체를 자격 구역으로 본다.
    공고 전체 확인이 아닌 행은 정답이 일부만 있을 수 있어 정밀도를 낮게 잴 수 있다(보수적)."""
    logic_path = cond.with_name(cond.name.replace("condition", "logic"))
    logic = {}
    if logic_path.exists() and logic_path != cond:
        for line in logic_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                lg = json.loads(line)
                logic[lg["notice_id"]] = lg.get("gold_logic_roots") or []
    out = []
    for line in cond.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        t = r["source_text"]
        segs = r.get("segments") or [{"chunk_id": "service", "section": "service", "label": "", "condition_type": "ELIGIBILITY",
                                      "start": 0, "end": len(t)}]
        out.append({"notice_id": r["notice_id"], "source_system": r.get("source_system") or r["notice_id"].split(":")[0],
                    "source_text": t, "segments": segs, "gold": r["gold_conditions"] + r.get("missed_condition_candidates", []),
                    "roots": logic.get(r["notice_id"]), "split": "service"})
    return out


def reference_rows(prod: Path | None, service: list[Path] = ()) -> list[dict]:
    rows = []
    logic = {}
    if GOLD_LOGIC.exists():
        for line in GOLD_LOGIC.read_text(encoding="utf-8").splitlines():
            if line.strip():
                lg = json.loads(line)
                logic[lg["notice_id"]] = lg.get("gold_logic_roots") or []
    test = set(json.loads(SFT_MANIFEST.read_text(encoding="utf-8"))["split"]["test"]) if SFT_MANIFEST.exists() else set()
    for line in GOLD.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        t = r["source_text"]
        rows.append({"notice_id": r["notice_id"], "source_system": r["source_system"], "source_text": t,
                     "segments": [{"chunk_id": "gold", "section": "eligibility_api", "label": "", "condition_type": "ELIGIBILITY",
                                   "start": 0, "end": len(t)}],
                     "gold": [g for g in r["gold_conditions"] + r.get("missed_condition_candidates", [])],
                     "roots": logic.get(r["notice_id"]),
                     "split": "heldout" if r["notice_id"] in test else "trained"})
    if prod:
        for r in json.loads(prod.read_text(encoding="utf-8")):
            rows.append({**r, "gold": r["gold_conditions"], "roots": r.get("gold_logic_roots"), "split": "heldout"})
    seen = {r["notice_id"] for r in rows}
    for path in service:
        rows += [r for r in service_rows(path) if r["notice_id"] not in seen]
    return rows


def llm_candidates(rows: list[dict], cache: Path) -> dict[str, list[dict]]:
    """공고별 9B 후보(load_proposals 행). 캐시에 있으면 다시 부르지 않는다."""
    from tools import extract_queue_proposals_9b as x
    have = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    todo = [r for r in rows if r["notice_id"] not in have]
    if todo:
        base, key = os.environ.get("VLLM_BASE_URL"), os.environ.get("VLLM_API_KEY", "")
        if not base:
            raise SystemExit("VLLM_BASE_URL 없음(9B 후보 캐시도 없음)")
        client = x.Client(base, os.environ.get("VLLM_MODEL") or "qwen35-v3-r16", key)
        for r in todo:
            out = []
            for seg_type, piece, at in x.piece_spans(r["source_text"], r["segments"]):
                conds = x.parse_output(client.complete(piece))
                out += x.to_rows(r["notice_id"], piece, seg_type, conds or [], len(out), at)
            have[r["notice_id"]] = out
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(have, ensure_ascii=False, indent=1), encoding="utf-8")
    return have


def candidates(r: dict, llm_rows: list[dict]) -> list[dict]:
    from tools.requirement_review_queue import proposal_prefill, rule_prefill
    rule = rule_prefill(r["notice_id"], r["source_system"], r["source_text"], r["segments"])
    llm, _ = proposal_prefill(r["notice_id"], r["source_text"], llm_rows)
    return rule + llm


def gold_span(g: dict) -> tuple[int, int] | None:
    ref = g.get("evidence_reference") or {}
    s, e = ref.get("start_char"), ref.get("end_char")
    return (s, e) if isinstance(s, int) and isinstance(e, int) and s < e else None


def correct(c: dict, gold: list[dict], must: set[str] | None = None) -> bool:
    """정답에 같은 조건이 있다. 묶음 후보(IN)는 정답이 값마다 조건을 나눠 적었어도(같은 근거, 값의 합이 같음) 맞다.
    다만 나눈 조건이 모두 필수(AND)면 '둘 다'라서 IN(둘 중 하나)은 틀리다."""
    sp = ar.span(c)
    if any(ar.same_condition(c, g) and ar.overlaps(sp, gold_span(g)) and g.get("condition_type") == c.get("condition_type")
           for g in gold):
        return True
    if ar.canon_op(c) != "IN":
        return False
    parts = [g for g in gold if ar.group(g) == ar.group(c) and g.get("condition_type") == c.get("condition_type")
             and ar.overlaps(sp, gold_span(g)) and ar.canon_values(g)]
    if len(parts) < 2 or set().union(*(set(ar.canon_values(g)) for g in parts)) != set(ar.canon_values(c)):
        return False
    return not (must and all(g.get("gold_condition_id") in must for g in parts))


def mandatory_ids(roots: list[dict] | None, gold: list[dict]) -> set[str]:
    """OR·NOT 아래에 있지 않은 조건(꼭 맞아야 하는 조건). 논리 트리가 없고 조건이 하나면 그 조건."""
    if not roots:
        ids = [g.get("gold_condition_id") for g in gold if g.get("condition_type") == "ELIGIBILITY"]
        return set(ids) if len(ids) == 1 else set()
    out: set[str] = set()

    def walk(n: dict, ok: bool) -> None:
        if n.get("node_type") == "CONDITION_REF":
            if ok:
                out.add(n.get("condition_id"))
            return
        for k in n.get("children") or []:
            walk(k, ok and n.get("operator") == "AND")

    for r in roots:
        walk(r, True)
    return out


def decisive_check(r: dict, row: dict) -> dict | None:
    """자동 확인 행이 조건 하나만 내면(엔진이 그 조건으로 '신청 불가'를 낼 수 있다) 그 조건이 정답의 필수 조건인지."""
    auto = ar.auto_row(row)
    if auto is None:
        return None
    conds = auto["gold_conditions"]
    if len(conds) != 1:
        return {"decisive": False, "n": len(conds)}
    c = conds[0]
    matches = [g for g in r["gold"] if ar.same_condition(c, g) and ar.overlaps(ar.span(c), gold_span(g))]
    must = mandatory_ids(r.get("roots"), r["gold"])
    # 운영 검수 행은 조건 id가 같은 방식(make_id)이라 그대로 맞춘다. 정답 v1.3은 정답 id로 맞춘다
    ok = bool(matches) and any(g.get("gold_condition_id") in must for g in matches)
    return {"decisive": True, "correct_value": bool(matches), "mandatory": ok, "notice_id": r["notice_id"],
            "field": c["field"], "value": c["value"], "raw_text": c["raw_text"]}


def measure(rows: list[dict], llm: dict[str, list[dict]], policy: dict | None = None) -> dict:
    all_on = {"version": "measure-all-on", "green_groups": {f"{g}|{k}": {} for g in ar.EVALUABLE for k in ("agree", "agree_in")}}
    per = defaultdict(lambda: Counter())
    tiers = Counter()
    examples = defaultdict(list)
    gold_eval = Counter()
    decisive, auto_rows, row_tiers = [], Counter(), Counter()
    for r in rows:
        cands = candidates(r, llm.get(r["notice_id"], []))
        row = {"notice_id": r["notice_id"], "source_text": r["source_text"], "prefill_candidates": cands}
        if policy is not None:  # 실제 정책으로 행 단계·자동 확인 행을 본다
            prow = {**row, "segments": r["segments"], "prefill_candidates": [dict(c) for c in cands]}
            summary = ar.triage_row(prow, policy)
            row_tiers[(r["split"], summary["tier"])] += 1
            d = decisive_check(r, prow)
            if d is not None:
                auto_rows[(r["split"], "decisive" if d["decisive"] else "multi")] += 1
                if d["decisive"]:
                    decisive.append({**d, "split": r["split"]})
        ar.triage_row(row, all_on)
        for g in r["gold"]:
            if ar.group(g) in ar.EVALUABLE and g.get("condition_type") in ("ELIGIBILITY", "EXCLUSION"):
                gold_eval[r["split"]] += 1
        for c in cands:
            if c.get("extraction_method") != "llm":
                continue
            res = c["auto_review"]
            if res["tier"] == ar.INFO:
                continue
            ok = correct(c, r["gold"], mandatory_ids(r.get("roots"), r["gold"]))
            tiers[(r["split"], res["tier"], ok)] += 1
            key = res.get("class") or f"{ar.group(c)}|unparsed"
            per[(key, r["split"])]["n"] += 1
            per[(key, r["split"])]["ok"] += ok
            per[(key, r["split"], res["tier"])]["n"] += 1
            per[(key, r["split"], res["tier"])]["ok"] += ok
            if not ok and len(examples[key]) < 6:
                examples[key].append({"notice_id": r["notice_id"], "tier": res["tier"], "reasons": res["reasons"],
                                      "field": c.get("attribute"), "op": c.get("operator"), "value": c.get("value"),
                                      "raw_text": c.get("raw_text"), "split": r["split"]})
    classes = {}
    for (key, split, *tier), cnt in sorted(per.items()):
        name = f"{key}@{split}" + (f"#{tier[0]}" if tier else "")
        classes[name] = {"n": cnt["n"], "ok": cnt["ok"], "precision": round(cnt["ok"] / cnt["n"], 3) if cnt["n"] else None,
                         "wilson_lower": round(ar.wilson_lower(cnt["ok"], cnt["n"]), 3)}
    tier_summary = {}
    for (split, tier, ok), n in tiers.items():
        t = tier_summary.setdefault(f"{split}:{tier}", {"n": 0, "ok": 0})
        t["n"] += n
        t["ok"] += n if ok else 0
    for t in tier_summary.values():
        t["precision"] = round(t["ok"] / t["n"], 3) if t["n"] else None
        t["wilson_lower"] = round(ar.wilson_lower(t["ok"], t["n"]), 3)
    return {"policy": (policy or {}).get("version"),
            "row_tiers": {f"{k[0]}:{k[1]}": n for k, n in row_tiers.items()},
            "auto_rows": {f"{k[0]}:{k[1]}": n for k, n in auto_rows.items()},
            "decisive": decisive,
            "notices": Counter(r["split"] for r in rows), "gold_evaluable_conditions": dict(gold_eval),
            "tiers_all_classes_on": tier_summary, "classes": classes, "wrong_examples": dict(examples)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prod", type=Path)
    ap.add_argument("--cache", type=Path, default=ROOT / "data/eval/auto_review/llm_candidates_cache.json")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--service", type=Path, action="append", default=[], help="운영 검수 반영 파일(reviewed_condition_gold.jsonl 모양)")
    ap.add_argument("--policy", type=Path, default=ar.POLICY_PATH, help="실제 정책(행 단계·자동 확인 행 측정)")
    a = ap.parse_args(argv)
    rows = reference_rows(a.prod, a.service)
    res = measure(rows, llm_candidates(rows, a.cache), ar.load_policy(a.policy) if a.policy.exists() else None)
    text = json.dumps(res, ensure_ascii=False, indent=2, default=dict)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(text + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("notices", "gold_evaluable_conditions", "tiers_all_classes_on", "row_tiers", "auto_rows", "decisive")}, ensure_ascii=False, indent=1, default=dict))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
