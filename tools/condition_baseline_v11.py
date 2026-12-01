"""개발용 정답 30건(조건 116개)에 대한 조건 추출 기준선 측정. 보고서용 요약을 `data/eval/`에 쓴다.

- 채점은 팀 평가기 `tools/evaluate_condition_pipeline_v11.py`의 `evaluate_records`(정책 1.1.0)를 그대로 쓴다. 평가기는 고치지 않는다.
- 평가기 CLI는 사전 점검(preflight)이 하나라도 실패하면 점수를 내지 않는다. 이 도구는 사전 점검 결과를 함께 기록하고,
  정답·예측 해시가 맞을 때만 점수를 낸다(원문 스냅샷 해시만 다르면 점수 입력에 영향이 없으므로 계산하고 그 사실을 남긴다).
- 판정 정확도(가상 프로필 판정 대 사람 판정)는 아니다. 개발용 30건에는 판정 정답이 없다.

- `--source queue`: 검수 큐(data/reviews/requirements/queue.jsonl)의 자동 후보(규칙·LLM)를 같은 평가기로 잰다.
  큐 후보를 평가기 예측 모양으로 바꾸는 규칙(임시 기본값 2026-11-28, 팀 검토 전):
  - 규칙 속성 → 정답 필드: business_age→BUSINESS_AGE, founder_age→APPLICANT_AGE, region→BUSINESS_LOCATION(EQ, 지역 이름),
    company_size→BUSINESS_TYPE(EQ), certification→CERTIFICATION(EQ). 법령 인용(law_reference)과 제외 문장 표시(exclusion)는
    조건이 아니라 검수자용 표시라 뺀다. LLM 후보는 필드·연산자·값·단위를 그대로 쓴다.
  - 같은 위치·같은 값으로 옮겨진 후보(공고 요약과 첨부에 같은 문장이 겹친 경우)는 한 번만 센다(사용자 결정 2026-12-01, 팀 검토 전).
  - 근거 위치: 규칙 후보는 조건 문구 위치(condition_reference, 없으면 문장 위치)를 쓴다. 큐 원문이 정답 원문과 같으면 위치를 그대로, 다르면 후보 문구를 정답 원문에서 찾아 옮긴다(못 찾으면 위치 없음).
    가운뎃점(ㆍ·)·낫표(「｢)·띄어쓰기 차이는 같은 글자로 보고 찾는다(사용자 결정 2026-12-01, 팀 검토 전).
  - 큐에는 AND/OR 논리 예측이 없어 논리 지표는 내지 않는다.

사용: python tools/condition_baseline_v11.py [--source queue] [--methods rule,llm]
      -> data/eval/gold30_extraction_baseline_<날짜>.json, gold30_queue_candidates_<방법>_<날짜>.json
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import evaluate_condition_pipeline_v11 as ev  # noqa: E402

SCORE_INPUTS_OK = {"INPUT_HASH_MISMATCH:normalized_snapshot"}  # 점수 입력(정답·예측)이 아닌 출처 확인용 해시
QUEUE = ROOT / "data" / "reviews" / "requirements" / "queue.jsonl"
RULE_FIELD = {"business_age": "BUSINESS_AGE", "founder_age": "APPLICANT_AGE", "region": "BUSINESS_LOCATION", "residence": "RESIDENCE",
              "company_size": "BUSINESS_TYPE", "business_type": "BUSINESS_TYPE", "industry": "INDUSTRY", "certification": "CERTIFICATION"}
RULE_OP = {"WITHIN": "EQ", "IS_A": "EQ", "EXISTS": "EQ"}


# 큐 원문(정리층)과 정답 원문은 가운뎃점(ㆍ·)·낫표(「｢)·띄어쓰기가 다를 수 있다. 같은 글자로 보고 위치를 찾는다
_SAME = {"ㆍ": "[ㆍ·・]", "·": "[ㆍ·・]", "・": "[ㆍ·・]", "「": "[「｢]", "｢": "[「｢]", "」": "[」｣]", "｣": "[」｣]"}


def find_loose(text: str, quote: str) -> tuple[int, int] | None:
    """quote를 text에서 찾는다. 그대로 없으면 가운뎃점·낫표·띄어쓰기 차이를 무시하고 처음 나온 곳을 찾는다."""
    at = text.find(quote)
    if at >= 0:
        return at, at + len(quote)
    body = [c for c in quote if not c.isspace()]
    if not body:
        return None
    m = re.search(r"\s*".join(_SAME.get(c, re.escape(c)) for c in body), text)
    return (m.start(), m.end()) if m else None


def _value(p: dict) -> tuple[object, str | None]:
    """후보 값 → (값, 단위). 규칙 후보는 {"value", "unit"}, {"label"}, {"label", "labels"}(IN 목록), 지역은 {"label", "name"}(정식 이름) 모양이다."""
    v = p.get("value")
    if isinstance(v, dict):
        if "value" in v:
            return v["value"], v.get("unit")
        if len(v.get("labels") or []) > 1:
            return v["labels"], None
        return v.get("name") or v.get("label"), None
    return v, p.get("unit")


def queue_predictions(gold_rows: list[dict], methods: set[str], queue: Path = QUEUE) -> list[dict]:
    gold = {r["notice_id"]: r for r in gold_rows}
    out: list[dict] = []
    seen: set[tuple] = set()  # 공고 요약과 첨부에 같은 문장이 겹쳐 같은 위치·값으로 옮겨진 후보는 한 번만 센다(사용자 결정 2026-12-01, 팀 검토 전)
    for line in queue.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        g = gold.get(row["notice_id"])
        if g is None:
            continue
        same_text = row["source_text"] == g["source_text"]
        for p in row["prefill_candidates"]:
            if p["extraction_method"] not in methods or not p.get("attribute"):
                continue
            rule = p["extraction_method"] == "rule"
            field = RULE_FIELD.get(p["attribute"]) if rule else p["attribute"]
            if field is None:
                continue
            value, unit = _value(p)
            # 규칙 후보는 조건 문구 위치(condition_reference)가 있으면 그것을, 없으면 문장 위치를 근거로 쓴다
            ref = p.get("condition_reference") or p.get("evidence_reference")
            text = p.get("condition_text") or p.get("raw_text") or ""
            if ref and not same_text:  # 큐 원문 위치 → 정답 원문 위치(글자 표기 차이는 find_loose가 맞춘다, 2026-12-01)
                quote = row["source_text"][ref["start_char"]:ref["end_char"]]
                hit = find_loose(g["source_text"], quote) if quote else None
                ref = {"start_char": hit[0], "end_char": hit[1]} if hit else None
            if ref:
                text = g["source_text"][ref["start_char"]:ref["end_char"]]
            op = RULE_OP.get(p["operator"], p["operator"]) if rule else p["operator"]
            key = (row["notice_id"], p["condition_type"], field, op, json.dumps(value, ensure_ascii=False), unit,
                   (ref or {}).get("start_char"), (ref or {}).get("end_char"), text)
            if key in seen:
                continue
            seen.add(key)
            out.append({"condition_id": p["candidate_id"], "notice_id": row["notice_id"], "condition_type": p["condition_type"],
                        "category_id": field, "field": field, "operator": op, "value": value, "unit": unit, "raw_text": text,
                        "source": {"source_field": g["source_field"] if ref else None, "location": ref, "evidence_text": text}})
    return out


def summarize(result: dict, pre: dict, predictions: str | None = None, with_logic: bool = True) -> dict:
    c, logic = result["common"], [n["logic"] for n in result["notices"]]
    evidence_only = sum(p["status"] == "PARTIAL_MATCH" and p["differences"] == ["evidence"] for n in result["notices"] for p in n["pairs"])
    tp, pred, gold = c["micro"]["tp"], c["micro"]["tp"] + c["micro"]["fp"], c["micro"]["tp"] + c["micro"]["fn"]
    s = lambda key, sub: sum(x[key][sub] for x in logic)  # noqa: E731
    return {
        "measured_at": date.today().isoformat(), "status": "팀 검토 전",
        "goldset": pre["goldset_version"], "policy_version": result["policy_version"],
        "predictions": predictions or "규칙 추출기 v1 고정 기준선(configs/condition_evaluation_v11_development.json의 condition_predictions)",
        "preflight_errors": pre["errors"],
        "common": {k: c[k] for k in ("micro", "macro_by_notice", "by_source", "by_condition_type", "partial_count", "notice_count",
                                     "notices_with_misses", "notices_with_false_positives")},
        "by_field": {k: v for k, v in c["by_field"].items() if v["tp"] or v["fp"] or v["fn"] >= 2},
        "diagnostic_meaning_match_ignoring_evidence": {
            "matches": tp + evidence_only, "precision": (tp + evidence_only) / pred if pred else None,
            "recall": (tp + evidence_only) / gold if gold else None, "note": "근거 위치만 다른 부분 일치를 일치로 본 참고값. 공식 점수 아님"},
        "logic": None if not with_logic else {"relations": {k: s("logical_relation", k) for k in ("tp", "fp", "fn")},
                  "operator_correct_groups": s("operator_accuracy", "correct_groups"), "gold_groups": s("operator_accuracy", "gold_groups"),
                  "notice_structure_exact": sum(bool(x["notice_structure_exact"]) for x in logic),
                  "overcautious_unresolved": sum(x["unresolved_handling"].get("overcautious_unresolved", 0) for x in logic)},
        "safety_errors": result["safety"],
    }


def portable_component_errors(errors: list[str], gold: Path) -> list[str]:
    """정답 manifest의 component_inputs 경로가 Windows 구분자(\\)로 적혀 있어 Linux(CI)에서 못 찾는 경우만 다시 본다.
    구분자를 /로 바꾼 파일이 있고 해시가 맞으면 그 오류를 뺀다. 평가기(지문 보존 파일)는 고치지 않는다."""
    try:
        manifest = json.loads((gold / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return errors
    checks = [(e, f"COMPONENT_HASH_MISMATCH:{ev.ROOT / e.get('path', '')}") for e in manifest.get("component_inputs", {}).values()]
    checks += [(manifest.get(k) or {}, f"INPUT_HASH_MISMATCH:{k}") for k in ("normalized_snapshot", "condition_input_v1")]
    ok = set()
    for e, err in checks:
        path = e.get("path", "")
        if "\\" not in path:
            continue
        fixed = ROOT / path.replace("\\", "/")
        if fixed.exists() and ev.digest(fixed) == e.get("sha256"):
            ok.add(err)
    return [x for x in errors if x not in ok]


def measure(source: str = "v1", methods: set[str] | None = None) -> tuple[dict, dict | None, Path, dict]:
    """(사전 점검, 요약, 기본 저장 경로, 공고별 지표). 점수 입력을 막는 사전 점검 오류가 있으면 요약은 None. 파일은 쓰지 않는다."""
    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    gold, cond, logic = ROOT / cfg["gold_dir"], ROOT / cfg["condition_predictions"], ROOT / cfg["logic_predictions"]
    pre = ev.preflight(gold, cond, logic)
    pre["errors"] = portable_component_errors(pre["errors"], gold)
    if set(pre["errors"]) - SCORE_INPUTS_OK:
        return pre, None, Path(), {}
    gold_rows, logic_rows = ev.read_jsonl(gold / "reviewed_condition_gold.jsonl"), ev.read_jsonl(gold / "reviewed_logic_gold.jsonl")
    if source == "queue":
        methods = methods or {"rule", "llm"}
        preds = queue_predictions(gold_rows, methods)
        import region_canon as rc  # 결정 시트 1-1 ③: 지역은 개념 ID로 비교(사용자 결정 2026-12-01, 팀 검토 전)
        result = ev.evaluate_records(rc.canon_gold(gold_rows), logic_rows, rc.canon_preds(preds), [])
        out = ROOT / "data" / "eval" / f"gold30_queue_candidates_{'_'.join(sorted(methods))}_{date.today():%Y%m%d}.json"
        summary = summarize(result, pre, f"검수 큐 자동 후보({', '.join(sorted(methods))}), {len(preds)}개", with_logic=False)
    else:
        result = ev.evaluate_records(gold_rows, logic_rows, ev.read_jsonl(cond), ev.read_jsonl(logic))
        out = ROOT / "data" / "eval" / f"gold30_extraction_baseline_{date.today():%Y%m%d}.json"
        summary = summarize(result, pre)
    per_notice = {n["notice_id"]: {k: n["common"].get(k) for k in ("tp", "fp", "fn", "precision", "recall", "f1")}
                  for n in result["notices"]}
    return pre, summary, out, per_notice


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="개발용 정답 30건 조건 추출 기준선")
    ap.add_argument("--source", choices=["v1", "queue"], default="v1")
    ap.add_argument("--methods", default="rule,llm", help="--source queue일 때 쓸 후보(rule, llm)")
    a = ap.parse_args(argv)
    methods = {m.strip() for m in a.methods.split(",") if m.strip()}
    pre, summary, out, _ = measure(a.source, methods)
    if summary is None:
        print(json.dumps(pre, ensure_ascii=False, indent=2))
        return 2
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    m = summary["common"]["micro"]
    print(f"{out.relative_to(ROOT)}  TP {m['tp']} FP {m['fp']} FN {m['fn']}  P {m['precision']:.3f} R {m['recall']:.3f} F1 {m['f1']:.3f}"
          f"  사전 점검 오류: {pre['errors'] or '없음'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
