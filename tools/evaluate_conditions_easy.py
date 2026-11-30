"""조건 추출 쉬운 채점(필드 있음 판정): 공고마다 "이 필드의 조건이 있나"를 예/아니오로 맞혔는지 잰다.

- 결정: 사용자 결정(2026-11-30, 팀 검토 전). 공식 점수는 여전히 엄격 채점(정책 1.2.0, `tools/evaluate_conditions_v12.py`)이다.
  이 점수는 참고용이고, 다른 팀이 낸 "문장이 업력 조건인가" 같은 분류 점수와 견줄 때 쓴다
- 단위: (공고, 필드) 한 쌍. 필드는 `configs/condition_field_map_v1.json`의 닫힌 18개. 정답·예측 모두 같은 목록으로 바꾼다
  - 정답 쪽 예: 그 공고 정답에 그 필드 조건이 하나라도 있다
  - 예측 쪽 예: 그 공고 예측에 그 필드 조건이 하나라도 있다
- 보지 않는 것: 조건 유형·연산자·값·단위·근거 문구·개수. 필드가 없는 조건(분류 안 됨)은 세지 않는다
- 엄격 채점과 차이: 엄격은 조건 하나마다 7개 항목과 근거 글자가 모두 같아야 맞는다. 여기서는 필드만 맞으면 된다

사용(모듈): from evaluate_conditions_easy import score_easy
     python tools/evaluate_conditions_easy.py --predictions <jsonl> [--ids test6|train24|all30]  # 엄격·쉬운 점수를 함께 낸다
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_recall_analysis as ra  # noqa: E402

MODE = "easy-field-presence-1"
FOCUS = "BUSINESS_AGE"  # 다른 팀 업력 분류기와 견줄 필드


def closed_fields() -> list[str]:
    return list(json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))["fields"])


def _present(rows: list[dict], ids: set[str], fm: dict[str, str]) -> set[tuple[str, str]]:
    out = set()
    for r in rows:
        f = r.get("field")
        if r.get("notice_id") in ids and f:
            out.add((r["notice_id"], fm.get(f, fm["__default__"])))
    return out


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if (tp + fp) and (tp + fn) else None)
    return {"precision": None if p is None else round(p, 4), "recall": None if r is None else round(r, 4),
            "f1": None if f is None else round(f, 4)}


def gold_conditions(gold: list[dict]) -> list[dict]:
    """정답 공고 줄(gold_conditions + missed_condition_candidates, 평가기와 같은 범위)을 조건 줄로 편다."""
    return [{**c, "notice_id": r["notice_id"]} for r in gold
            for c in r.get("gold_conditions", []) + r.get("missed_condition_candidates", [])]


def score_easy(gold: list[dict], preds: list[dict], ids: set[str] | None = None) -> dict:
    """gold: 정답 공고 줄(load_gold 결과), preds: 예측 조건 줄(notice_id·field). ids를 주지 않으면 정답 공고 전부."""
    ids = set(ids) if ids is not None else {r["notice_id"] for r in gold}
    fm, fields = ra.field_map(), closed_fields()
    g, p = _present(gold_conditions(gold), ids, fm), _present(preds, ids, fm)
    tp, fp, fn = len(g & p), len(p - g), len(g - p)
    cells = len(ids) * len(fields)
    out = {"mode": MODE, "unit": "(공고, 필드)", "notices": len(ids), "fields": len(fields), "cells": cells,
           "tp": tp, "fp": fp, "fn": fn, "tn": cells - tp - fp - fn, **_prf(tp, fp, fn),
           "accuracy": round((cells - fp - fn) / cells, 4) if cells else None}
    per = {}
    for f in fields:
        gf, pf = {x for x in g if x[1] == f}, {x for x in p if x[1] == f}
        if gf or pf:
            per[f] = {"support": len(gf), "predicted": len(pf), "tp": len(gf & pf), **_prf(len(gf & pf), len(pf - gf), len(gf - pf))}
    out["by_field"] = per
    out["focus"] = {"field": FOCUS, **per.get(FOCUS, {"support": 0, "predicted": 0, "tp": 0, "precision": None, "recall": None, "f1": None})}
    return out


def main(argv: list[str] | None = None) -> int:
    import evaluate_condition_pipeline_v11 as ev
    import evaluate_conditions_v12 as v12

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--predictions", type=Path, required=True)
    ap.add_argument("--ids", default="all30", choices=("all30", "test6", "train24"))
    a = ap.parse_args(argv)
    gold, _ = v12.load_gold()
    ids = v12.split_ids(a.ids, gold)
    preds = ev.read_jsonl(a.predictions)
    texts = {r["notice_id"]: r["source_text"] for r in gold}
    easy = score_easy(gold, v12.normalize_predictions([x for x in preds if x["notice_id"] in ids], texts), ids)
    print(json.dumps({"ids": a.ids, "strict": v12.score(preds, ids), "easy": {k: v for k, v in easy.items() if k != "by_field"}},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
