"""조건 추출 채점 정책 1.2.0: 정답 v1.2 + 예측에도 같은 표기 관례를 적용한 뒤 팀 평가기(1.1.0 엄격 일치)로 잰다.

- 결정: 사용자 결정(2026-11-29, 팀 검토 전). `docs/condition/DECISIONS_조건정답_v1.2_정책1.2.0_v0.1.md`
- 팀 평가기 `evaluate_condition_pipeline_v11`은 고치지 않는다(지문 고정). 이 모듈은 앞단에서 예측만 정규화한다
- 예측 정규화(정답 v1.2를 만들 때와 같은 규칙, `tools/build_gold_v12.py`):
    N1 범위 값 모양 통일, N3 닫힌 필드 목록(field = category), S1 항목 기호, S2 기준 시점 문구, S3 뒤 일반 명사
- 근거 겹침 인정(N2)은 넣지 않는다. 근거는 여전히 정확히 같아야 TP다(진단 점수로만 따로 낸다)

사용(모듈): from evaluate_conditions_v12 import score, load_gold
     python tools/evaluate_conditions_v12.py --predictions <jsonl> [--ids test6|train24|all30] [--ci]
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_gold_v12 as g12  # noqa: E402
import region_canon as rc  # noqa: E402
import condition_recall_analysis as ra  # noqa: E402
import evaluate_condition_pipeline_v11 as ev  # noqa: E402

POLICY_VERSION = "1.2.0"
GOLD_DIR = g12.OUT
SFT_MANIFEST = ROOT / "data/sft/conditions_v1/manifest.json"


def load_gold(gold_dir: Path = GOLD_DIR) -> tuple[list[dict], list[dict]]:
    return ev.read_jsonl(gold_dir / "reviewed_condition_gold.jsonl"), ev.read_jsonl(gold_dir / "reviewed_logic_gold.jsonl")


def normalize_predictions(preds: list[dict], texts: dict[str, str]) -> list[dict]:
    fm = ra.field_map()
    out = []
    for p in copy.deepcopy(preds):
        if p.get("operator") == "BETWEEN":
            p["value"] = ra.n1_range(p.get("value"))
        if p.get("field"):
            p["field"] = p["category_id"] = fm.get(p["field"], fm["__default__"])
        loc = (p.get("source") or {}).get("location")
        text = texts.get(p["notice_id"])
        if isinstance(loc, dict) and text is not None and loc.get("start_char") is not None:
            s, e, _ = g12.respan(text, loc["start_char"], loc["end_char"], p.get("field"))
            if (s, e) != (loc["start_char"], loc["end_char"]):
                p["source"] = {**p["source"], "location": {**loc, "start_char": s, "end_char": e}, "evidence_text": text[s:e]}
                p["raw_text"] = text[s:e]
        out.append(p)
    return out


def split_ids(name: str, gold: list[dict]) -> set[str]:
    ids = {r["notice_id"] for r in gold}
    test = set(json.loads(SFT_MANIFEST.read_text(encoding="utf-8"))["split"]["test"])
    return {"all30": ids, "test6": ids & test, "train24": ids - test}[name]


def evaluate_detail(preds: list[dict], ids: set[str] | None = None, gold_dir: Path = GOLD_DIR) -> dict:
    """정책 1.2.0으로 정규화한 뒤 팀 평가기(1.1.0) 원 결과(공고별 짝·지표 포함)를 돌려준다."""
    gold, logic = load_gold(gold_dir)
    if ids is not None:
        gold = [r for r in gold if r["notice_id"] in ids]
        logic = [r for r in logic if r["notice_id"] in ids]
    keep = {r["notice_id"] for r in gold}
    texts = {r["notice_id"]: r["source_text"] for r in gold}
    p = normalize_predictions([x for x in preds if x["notice_id"] in keep], texts)
    # 결정 시트 1-1 ③(사용자 결정 2026-12-01, 팀 검토 전): 지역 값은 지역 개념 ID로 맞춰 비교한다
    return ev.evaluate_records(rc.canon_gold(gold), logic, rc.canon_preds(p), [])


def notice_counts(notice: dict) -> tuple[int, int, int]:
    c = notice["common"]
    return c["tp"], c["fp"], c["fn"]


def gold_hits(res: dict) -> dict[tuple[str, str], bool]:
    """(공고, 정답 조건 ID) → 엄격 일치(TP)로 맞혔는가. McNemar 짝 비교용"""
    out = {}
    for n in res["notices"]:
        for x in n["pairs"]:
            out[(n["notice_id"], x["gold_id"])] = x["status"] == "EXACT_MATCH"
        for g in n["false_negative_ids"]:
            out.setdefault((n["notice_id"], g), False)
    return out


def score(preds: list[dict], ids: set[str] | None = None, gold_dir: Path = GOLD_DIR, ci: bool = False,
          reps: int | None = None, seed: int | None = None) -> dict:
    """ci=True면 공고 단위 부트스트랩 95% 구간(`tools/eval_stats.py`)을 `ci`에 더한다. 기본 출력은 그대로다."""
    res = evaluate_detail(preds, ids, gold_dir)
    m = res["common"]["micro"]
    out = {k: (round(m[k], 4) if isinstance(m[k], float) else m[k]) for k in ("tp", "fp", "fn", "precision", "recall", "f1")}
    out["policy_version"] = POLICY_VERSION
    # 결정 시트 3-3 ①: 근거 위치만 다른 부분 일치도 맞힘으로 친 보조 지표(공식 점수 아님)
    ev_only = sum(x["status"] == "PARTIAL_MATCH" and x["differences"] == ["evidence"] for n in res["notices"] for x in n["pairs"])
    t, pn, gn = m["tp"] + ev_only, m["tp"] + m["fp"], m["tp"] + m["fn"]
    pr, rc_ = (t / pn if pn else 0.0), (t / gn if gn else 0.0)
    out["aux_ignoring_evidence"] = {"tp": t, "precision": round(pr, 4), "recall": round(rc_, 4),
                                    "f1": round(2 * pr * rc_ / (pr + rc_), 4) if pr + rc_ else 0.0}
    if ci:
        import eval_stats as es

        out["ci"] = es.bootstrap_prf_ci([notice_counts(n) for n in res["notices"]], reps or es.DEFAULT_REPS,
                                        es.DEFAULT_SEED if seed is None else seed)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--predictions", type=Path, required=True)
    ap.add_argument("--ids", default="all30", choices=("all30", "test6", "train24"))
    ap.add_argument("--ci", action="store_true", help="공고 단위 부트스트랩 95% 신뢰구간도 낸다")
    a = ap.parse_args(argv)
    gold, _ = load_gold()
    print(json.dumps(score(ev.read_jsonl(a.predictions), split_ids(a.ids, gold), ci=a.ci), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
