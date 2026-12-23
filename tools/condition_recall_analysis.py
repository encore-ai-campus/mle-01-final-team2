"""조건 추출 재현율 분석: 놓친 정답 조건이 왜 놓쳤는지 나누고(1), 표기 관례·필드 목록을 정규화했을 때 점수가 얼마나 바뀌는지 잰다(2·3).

- 공식 점수는 팀 평가기(정책 1.1.0) 그대로다. 정답 파일과 평가기는 고치지 않는다. 정규화 점수는 **진단용 참고값**이다
- 원인 분류(정답 조건 하나마다):
    EXACT              완전 일치(TP)
    EVIDENCE_ONLY      뜻(공통 필드 6개)은 같고 근거 위치만 다름
    VALUE_OR_OPERATOR  필드는 같고 값·연산자·단위가 다름
    TYPE_OR_FIELD      근거는 겹치는데 조건 유형·범주·필드가 다름
    FIELD_ELSEWHERE    같은 공고에 같은 필드 예측은 있으나 근거가 겹치지 않음
    NOT_FOUND          같은 필드 예측이 아예 없음(드문 필드인지 함께 센다)
- 정규화(사용자 결정 2026-11-29, 팀 검토 전. 제안 문서: docs/condition/PROPOSAL_조건정답_표기관례_필드목록_v0.1.md):
    N1 범위 값: BETWEEN의 배열 [a, b]를 {"lower": {a, 포함}, "upper": {b, 포함}}로
    N2 근거 위치: 겹치면 같은 근거로 본다(EVIDENCE_ONLY를 일치로)
    N3 필드 목록: `configs/condition_field_map_v1.json`의 닫힌 목록으로 필드·범주를 바꾼다(드문 필드는 묶음 필드로)

사용: python tools/condition_recall_analysis.py [--predictions v1,v2_E,v3] -> data/eval/recall_analysis_<날짜>.json
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import evaluate_condition_pipeline_v11 as ev  # noqa: E402

FIELD_MAP = ROOT / "configs" / "condition_field_map_v1.json"
SFT_MANIFEST = ROOT / "data" / "sft" / "conditions_v1" / "manifest.json"
PREDICTIONS = {
    "v1": None,  # 설정 파일의 고정 기준선
    "v2_E": "data/evaluations/conditions/v1.1/20261126/development/rule_improved_2_5c/experiment_E/development_conditions.jsonl",
    "v3": "data/evaluations/conditions/v1.1/20261126/development/rule_v3/development_conditions.jsonl",
}
CAUSES = ("EXACT", "EVIDENCE_ONLY", "VALUE_OR_OPERATOR", "TYPE_OR_FIELD", "FIELD_ELSEWHERE", "NOT_FOUND")


def load_gold() -> tuple[list[dict], list[dict], list[dict]]:
    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    g = ROOT / cfg["gold_dir"]
    v1 = ev.read_jsonl(ROOT / cfg["condition_predictions"])
    return ev.read_jsonl(g / "reviewed_condition_gold.jsonl"), ev.read_jsonl(g / "reviewed_logic_gold.jsonl"), v1


def causes(gold: list[dict], logic: list[dict], preds: list[dict], rare: set[str]) -> dict:
    """정답 조건마다 원인 하나. rare = 정답에 한 번만 나오는 필드."""
    res = ev.evaluate_records(gold, logic, preds, [])
    field_of = {c["gold_condition_id"]: c["field"] for r in gold for c in r["gold_conditions"]}
    pred_fields: dict[str, set] = {}
    for p in preds:
        pred_fields.setdefault(p["notice_id"], set()).add(p.get("field"))
    count, by_field, not_found_rare = Counter(), {}, Counter()
    for n in res["notices"]:
        seen = set()
        for pair in n["pairs"]:
            d = set(pair.get("differences") or [])
            if pair["status"] == "EXACT_MATCH":
                cause = "EXACT"
            elif d == {"evidence"}:
                cause = "EVIDENCE_ONLY"
            elif d & {"condition_type", "category", "field"}:
                cause = "TYPE_OR_FIELD"
            else:
                cause = "VALUE_OR_OPERATOR"
            seen.add(pair["gold_id"])
            count[cause] += 1
            by_field.setdefault(field_of.get(pair["gold_id"]), Counter())[cause] += 1
        for gid in n["false_negative_ids"]:
            gid = gid if isinstance(gid, str) else gid.get("id") or gid.get("gold_condition_id") or gid.get("condition_id")
            if gid in seen:
                continue
            f = field_of.get(gid)
            cause = "FIELD_ELSEWHERE" if f in pred_fields.get(n["notice_id"], set()) else "NOT_FOUND"
            if cause == "NOT_FOUND":
                not_found_rare["rare_field" if f in rare else "common_field"] += 1
            count[cause] += 1
            by_field.setdefault(f, Counter())[cause] += 1
    total = sum(count.values())
    top = sorted(by_field.items(), key=lambda kv: -sum(v for k, v in kv[1].items() if k != "EXACT"))[:10]
    return {"gold_conditions": total, "causes": {c: count.get(c, 0) for c in CAUSES},
            "not_found_by_field_rarity": dict(not_found_rare),
            "top_missed_fields": {str(f): dict(c) for f, c in top}, "micro": _micro(res)}


def _micro(res: dict) -> dict:
    m = res["common"]["micro"]
    return {k: (round(m[k], 4) if isinstance(m[k], float) else m[k]) for k in ("tp", "fp", "fn", "precision", "recall", "f1")}


# ----------------------------------------------------------------------------- 정규화(진단용)
def n1_range(value):
    if isinstance(value, list) and len(value) == 2 and all(isinstance(x, (int, float)) for x in value):
        return {"lower": {"value": value[0], "inclusive": True}, "upper": {"value": value[1], "inclusive": True}}
    return value


def field_map() -> dict[str, str]:
    m = json.loads(FIELD_MAP.read_text(encoding="utf-8"))
    return {src: dst for dst, spec in m["fields"].items() for src in [dst, *spec.get("aliases", [])]} | {"__default__": m["default"]}


def normalize(gold: list[dict], preds: list[dict], n1: bool, n3: bool) -> tuple[list[dict], list[dict]]:
    fm = field_map() if n3 else {}

    def nf(f):
        if not n3 or f is None:
            return f
        return fm.get(f, fm["__default__"])

    g2 = copy.deepcopy(gold)
    for r in g2:
        for c in r["gold_conditions"]:
            if n1 and c.get("operator") == "BETWEEN":
                c["value"] = n1_range(c["value"])
            if n3 and c.get("field"):
                c["field"] = c["category"] = nf(c["field"])
    p2 = copy.deepcopy(preds)
    for p in p2:
        if n1 and p.get("operator") == "BETWEEN":
            p["value"] = n1_range(p["value"])
        if n3 and p.get("field"):
            p["field"] = p["category_id"] = nf(p["field"])
    return g2, p2


def relaxed(res_causes: dict) -> dict:
    """N2: EVIDENCE_ONLY를 일치로 본 재현율·정밀도."""
    c, m = res_causes["causes"], res_causes["micro"]
    tp = c["EXACT"] + c["EVIDENCE_ONLY"]
    pred = m["tp"] + m["fp"]
    gold = res_causes["gold_conditions"]
    p = tp / pred if pred else 0.0
    r = tp / gold if gold else 0.0
    return {"tp": tp, "precision": round(p, 4), "recall": round(r, 4), "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0}


def analyse(names: tuple[str, ...]) -> dict:
    gold, logic, v1 = load_gold()
    test = set(json.loads(SFT_MANIFEST.read_text(encoding="utf-8"))["split"]["test"])
    fields = Counter(c["field"] for r in gold for c in r["gold_conditions"])
    rare = {f for f, n in fields.items() if n == 1}
    out = {"measured_at": date.today().isoformat(), "status": "진단용. 공식 점수는 micro(정규화 없음)", "policy_version": "1.1.0",
           "gold_fields": len(fields), "rare_fields": len(rare),
           "rare_field_conditions": sum(fields[f] for f in rare), "results": {}}
    for name in names:
        preds = v1 if PREDICTIONS[name] is None else ev.read_jsonl(ROOT / PREDICTIONS[name])
        per = {}
        for split, keep in (("all30", lambda r: True), ("test6", lambda r: r["notice_id"] in test)):
            g = [r for r in gold if keep(r)]
            ids = {r["notice_id"] for r in g}
            lg = [r for r in logic if r["notice_id"] in ids]
            p = [x for x in preds if x["notice_id"] in ids]
            base = causes(g, lg, p, rare)
            g13, p13 = normalize(g, p, True, True)
            g1, p1 = normalize(g, p, True, False)
            n13 = causes(g13, lg, p13, rare)
            per[split] = {"official": base, "N1": causes(g1, lg, p1, rare)["micro"], "N1+N2": relaxed(causes(g1, lg, p1, rare)),
                          "N1+N3": n13["micro"], "N1+N2+N3": relaxed(n13), "N1+N3_causes": n13["causes"]}
        out["results"][name] = per
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--predictions", default="v1,v2_E,v3")
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    out = analyse(tuple(x.strip() for x in a.predictions.split(",")))
    if not a.no_write:
        p = ROOT / "data" / "eval" / f"recall_analysis_{date.today():%Y%m%d}.json"
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print("저장:", p.relative_to(ROOT).as_posix())
    for name, per in out["results"].items():
        for split, v in per.items():
            print(name, split, "공식 R", v["official"]["micro"]["recall"], "원인", v["official"]["causes"],
                  "| N1+N2 R", v["N1+N2"]["recall"], "| N1+N2+N3 R", v["N1+N2+N3"]["recall"], "F1", v["N1+N2+N3"]["f1"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
