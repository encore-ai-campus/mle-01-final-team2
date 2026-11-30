"""후보 단계 표: 추출기마다 엄격 F1과 쉬운 점수(필드 있음 판정), 업력만 따로 낸 후보 정밀도·재현율.

- 결정: 사용자 결정(2026-11-30, 팀 검토 전). 공식 점수는 엄격 F1이다. 쉬운 점수 정의는 `tools/evaluate_conditions_easy.py`
- "후보 단계": 추출기가 "이 공고에 업력 조건이 있다"고 낸 것(후보) 중 사람 정답과 맞는 비율(정밀도)과,
  사람 정답의 업력 조건 중 후보로 잡힌 비율(재현율). 다른 팀의 "뽑힌 문장 분류" 점수와 견줄 때 쓴다
- 정답은 개발용 정답 v1.2(30건)이다. 예측 파일이 없는 추출기는 건너뛴다

사용: python tools/report_candidate_stage.py [--out data/eval/candidate_stage_<날짜>.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import evaluate_condition_pipeline_v11 as ev  # noqa: E402
import evaluate_conditions_easy as easy  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402

D11 = ROOT / "data/evaluations/conditions/v1.1/20261126/development"
D12 = ROOT / "data/evaluations/conditions/v1.2/20261129/development"
SOURCES = {  # 정답 30건 전체에 대해 예측이 있는 것만
    "rule_v1": ROOT / "data/condition_inputs/v1/20261125/extracted/improved/development_conditions.jsonl",
    "rule_v3": D11 / "rule_v3/development_conditions.jsonl",
    "rule_v4": D12 / "rule_v4/development_conditions.jsonl",
    "rule_v5": D12 / "rule_v5/development_conditions.jsonl",
}
SPLITS = ("test6", "train24", "all30")


def measure(preds: list[dict], gold: list[dict]) -> dict:
    texts = {r["notice_id"]: r["source_text"] for r in gold}
    out = {}
    for name in SPLITS:
        keep = v12.split_ids(name, gold)
        e = easy.score_easy(gold, v12.normalize_predictions([x for x in preds if x["notice_id"] in keep], texts), keep)
        out[name] = {"strict_f1": v12.score(preds, keep)["f1"],
                     "easy": {k: e[k] for k in ("tp", "fp", "fn", "precision", "recall", "f1")},
                     "age": {k: e["focus"][k] for k in ("support", "predicted", "tp", "precision", "recall", "f1")}}
        if name == "all30":
            out[name]["by_field"] = e["by_field"]
    return out


def missed_age(preds: list[dict], gold: list[dict]) -> list[dict]:
    """업력 정답 중 후보로 못 잡은 것(공고 단위)."""
    texts = {r["notice_id"]: r["source_text"] for r in gold}
    hit = {x["notice_id"] for x in v12.normalize_predictions(preds, texts) if x.get("field") == easy.FOCUS}
    return [{"notice_id": c["notice_id"], "raw_text": c.get("raw_text")} for c in easy.gold_conditions(gold)
            if c.get("field") == easy.FOCUS and c["notice_id"] not in hit]


def build() -> dict:
    gold, _ = v12.load_gold()
    rows = {}
    for name, path in SOURCES.items():
        if path.exists():
            preds = ev.read_jsonl(path)
            rows[name] = {"predictions": path.relative_to(ROOT).as_posix(), **measure(preds, gold), "missed_age": missed_age(preds, gold)}
    return {"measured_at": date.today().isoformat(), "policy_version": v12.POLICY_VERSION, "easy_mode": easy.MODE,
            "status": "사용자 결정(2026-11-30, 팀 검토 전). 공식 점수는 strict_f1", "extractors": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "data/eval" / f"candidate_stage_{date.today():%Y%m%d}.json")
    a = ap.parse_args(argv)
    r = build()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(r, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    for name, x in r["extractors"].items():
        t = x["all30"]
        print(json.dumps({"extractor": name, "strict_f1_all30": t["strict_f1"], "easy_f1_all30": t["easy"]["f1"],
                          "age_precision": t["age"]["precision"], "age_recall": t["age"]["recall"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
