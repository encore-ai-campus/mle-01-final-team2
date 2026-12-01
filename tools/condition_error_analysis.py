#!/usr/bin/env python3
"""조건 추출 오류 분석(정답셋 기반, 2026-12-01 강사 피드백 ④). 거짓 양성(FP)·놓침(FN)을 원인별로 나눈다.

대상: 검수 큐 자동 후보(규칙+LLM)를 개발용 정답 v1.1 final30에 평가기(evaluate_condition_pipeline_v11, 정책 1.1.0)로 잰 결과.
평가기 파일은 고치지 않는다(지문 고정). 같은 평가기 출력을 다시 읽어 항목마다 원인을 붙인다.

FP(맞힌 정답이 없는 예측) 원인
  PARTIAL_VALUE      정답 하나와 짝은 지어졌지만 값·연산자·단위가 다르다(평가기 PARTIAL_MATCH)
  PARTIAL_EVIDENCE   값은 같고 근거 위치(문장 범위)만 다르다(PARTIAL_MATCH, 차이가 근거뿐)
  WRONG_FIELD        근거 문장이 정답 조건과 겹치지만 필드가 다르다(예: 인증을 업종으로)
  PREFERENCE_TEXT    근거가 정답의 우대(PREFERENCE) 조건 문장이다(자격 요건으로 잘못 뽑음)
  DUPLICATE          같은 정답 문장에 이미 맞힌 예측이 있는데 또 냈다
  NOT_IN_GOLD        근거가 어떤 정답 조건과도 겹치지 않는다(조건이 아닌 문장 또는 정답 누락 의심)
FN(못 맞힌 정답) 원인
  PARTIAL            짝은 지어졌지만 위 PARTIAL_* 로 점수를 못 받음
  FIELD_NOT_SUPPORTED 이 필드를 내는 규칙·LLM 후보가 전체에서 하나도 없다
  MISSED             필드는 다루지만 이 조건은 놓쳤다

  python tools/condition_error_analysis.py --out data/eval/condition_error_analysis_20261201.json
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import condition_baseline_v11 as base  # noqa: E402
import evaluate_condition_pipeline_v11 as ev  # noqa: E402


def span(d: dict | None) -> tuple[int, int] | None:
    if not d or d.get("start_char") is None or d.get("end_char") is None:
        return None
    return int(d["start_char"]), int(d["end_char"])


def overlaps(a, b) -> bool:
    return bool(a and b and a[0] < b[1] and b[0] < a[1])


def predictions(gold_rows: list[dict], fresh_rules: bool) -> list[dict]:
    """검수 큐 후보(규칙+LLM). fresh_rules면 규칙 후보를 지금 코드로 다시 만든다(큐 파일은 건드리지 않음)."""
    if not fresh_rules:
        return base.queue_predictions(gold_rows, {"rule", "llm"})
    import tempfile

    import tools.graphrag.extract_req as xr
    from tools import requirement_review_queue as rq
    gids = {g["notice_id"] for g in gold_rows}
    rows = []
    for line in base.QUEUE.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["notice_id"] in gids:
            keep = [c for c in r["prefill_candidates"] if c["extraction_method"] != "rule"]
            r["prefill_candidates"] = keep + rq.rule_prefill(r["notice_id"], r["source_system"], r["source_text"], r["segments"], extract=xr.extract)
            rows.append(r)
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "queue_gold30.jsonl"
        tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        return base.queue_predictions(gold_rows, {"rule", "llm"}, queue=tmp)


def analyse(gold_rows: list[dict], logic_rows: list[dict], preds: list[dict]) -> dict:
    import region_canon as rc  # 결정 시트 1-1 ③: 지역은 개념 ID로 비교(사용자 결정 2026-12-01, 팀 검토 전)
    gold_rows, preds = rc.canon_gold(gold_rows), rc.canon_preds(preds)
    res = ev.evaluate_records(gold_rows, logic_rows, preds, [])
    gold_by = {g["gold_condition_id"]: (r["notice_id"], g) for r in gold_rows for g in r["gold_conditions"] + r["missed_condition_candidates"]}
    pairs = [(n["notice_id"], p) for n in res["notices"] for p in n["pairs"]]
    exact_p = {p["prediction_id"] for _, p in pairs if p["status"] == "EXACT_MATCH"}
    exact_g = {p["gold_id"] for _, p in pairs if p["status"] == "EXACT_MATCH"}
    partial = {p["prediction_id"]: p for _, p in pairs if p["status"] == "PARTIAL_MATCH"}
    partial_g = {p["gold_id"] for p in partial.values()}
    fields_predicted = {p["field"] for p in preds}

    fp, fn = [], []
    for p in preds:
        pid = p["condition_id"]
        if pid in exact_p:
            continue
        ps = span((p.get("source") or {}).get("location"))
        if pid in partial:
            diffs = set(partial[pid].get("differences") or [])
            cause = "PARTIAL_EVIDENCE" if diffs and diffs <= {"evidence", "evidence_reference", "evidence_span", "raw_text"} else "PARTIAL_VALUE"
            detail = sorted(diffs)
        else:
            same_notice = [(gid, g) for gid, (nid, g) in gold_by.items() if nid == p["notice_id"]]
            hit = [(gid, g) for gid, g in same_notice if overlaps(ps, span(g.get("evidence_reference")))]
            if any(g["condition_type"] == "PREFERENCE" for _, g in hit):
                cause = "PREFERENCE_TEXT"
            elif any(gid in exact_g and g["field"] == p["field"] for gid, g in hit):
                cause = "DUPLICATE"
            elif hit:
                cause = "WRONG_FIELD"
            else:
                cause = "NOT_IN_GOLD"
            detail = sorted({g["field"] for _, g in hit})
        fp.append({"notice_id": p["notice_id"], "field": p["field"], "method": p.get("extraction_method") or (p.get("source") or {}).get("method"),
                   "cause": cause, "detail": detail, "value": p.get("value"), "operator": p.get("operator"), "text": (p.get("raw_text") or "")[:80]})
    for gid, (nid, g) in gold_by.items():
        if g["condition_type"] == "PREFERENCE" or gid in exact_g:
            continue
        cause = "PARTIAL" if gid in partial_g else ("FIELD_NOT_SUPPORTED" if g["field"] not in fields_predicted else "MISSED")
        fn.append({"notice_id": nid, "field": g["field"], "condition_type": g["condition_type"], "cause": cause, "text": (g.get("raw_text") or "")[:80]})

    def table(rows, key):
        t = defaultdict(Counter)
        for r in rows:
            t[r[key]][r["cause"]] += 1
        return {k: dict(v) for k, v in sorted(t.items(), key=lambda kv: -sum(kv[1].values()))}

    m = res["common"]["micro"]
    return {"micro": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items() if k in ("tp", "fp", "fn", "precision", "recall", "f1")},
            "predictions": len(preds), "fp_by_cause": dict(Counter(r["cause"] for r in fp).most_common()),
            "fn_by_cause": dict(Counter(r["cause"] for r in fn).most_common()), "fp_by_field": table(fp, "field"),
            "fn_by_field": table(fn, "field"), "fp_items": fp, "fn_items": fn}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--queue-rules", action="store_true", help="규칙 후보를 지금 코드로 다시 만들지 않고 큐 파일 그대로 쓴다")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    gdir = ROOT / cfg["gold_dir"]
    gold_rows = ev.read_jsonl(gdir / "reviewed_condition_gold.jsonl")
    logic_rows = ev.read_jsonl(gdir / "reviewed_logic_gold.jsonl")
    out = {"goldset": cfg["gold_dir"], "policy": "1.1.0", "predictions_source": "검수 큐 자동 후보(규칙+LLM)",
           **analyse(gold_rows, logic_rows, predictions(gold_rows, not a.queue_rules))}
    print(json.dumps({k: out[k] for k in ("micro", "predictions", "fp_by_cause", "fn_by_cause")}, ensure_ascii=False))
    for f, c in list(out["fp_by_field"].items())[:8]:
        print(f"  FP {f:22s} {c}")
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
