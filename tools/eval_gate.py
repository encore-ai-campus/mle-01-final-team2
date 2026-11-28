#!/usr/bin/env python3
"""평가 회귀 게이트(기초 설계 §9 "평가 자동화와 회귀 게이트"). PR마다 CI가 돌리고, 기준을 넘으면 병합을 막는다.

저장소에 들어 있는 데이터만으로 돈다(로컬 전용 라벨·검수 큐·DB는 쓰지 않는다).
- 추출: 개발용 정답 30건에 규칙 추출기 v1(`condition_baseline_v11.measure("v1")`, MLflow `extraction`과 같은 계산)
- 판정 스냅숏: 정답 30건 공고 × 고정 가상 프로필 8개의 규칙 평가기 판정. 정답 라벨이 아니라 "지난번과 같은가"를 본다

규칙(4개, 기준선은 `baselines/eval_gate.json`)
  ① 절대 하한    micro F1이 floor 미만이면 실패
  ② 허용 하락폭  micro F1이 기준선보다 max_drop 넘게 떨어지면 실패
  ③ 사례별 회귀  판정이 바뀐 사례를 모두 적는다. **ELIGIBLE이 아니던 사례가 ELIGIBLE이 되면 실패(안전 게이트)**.
                 프로필별 전체 공고(5천여 건) 중 ELIGIBLE 수가 늘어도 실패. 그 밖의 변화(예: ELIGIBLE → 확인 필요)와
                 공고별 추출 F1이 떨어진 공고는 경고
  ④ 완전성      사례 수가 기준선과 다르거나, 기준선에 없던 사전 점검 오류가 생기거나, 정답 공고가 데이터에 없으면 실패
2026-11-29 기준선: 고정 프로필 8개 모두 전체 공고 중 ELIGIBLE 0건(본문 요건 대부분이 미해석이라 확인 필요로 떨어진다).
그래서 지금은 "ELIGIBLE이 하나라도 새로 생기면 사람이 본다"는 게이트다.
판정이 바뀌는 게 맞는 변경(데이터 다시 수집, 규칙 결정 반영)이면 `--update`로 기준선을 다시 만들어 같은 PR에 넣는다.
기준선 파일의 차이가 곧 리뷰할 내용이다.

사용:
  python tools/eval_gate.py                  # 검사(실패하면 종료 코드 1). --report gate.json, --summary 요약.md
  python tools/eval_gate.py --update         # 기준선 다시 만들기
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

BASELINE = ROOT / "baselines" / "eval_gate.json"
GOLD_IDS = ROOT / "data/goldsets/conditions/v1.1/20261126/final30/development/approved_notice_ids.json"
SEED = 20261129
N_PROFILES = 8
DEFAULT_RULES = {"f1_floor": 0.10, "f1_max_drop": 0.02}
ELIGIBLE = "ELIGIBLE"


def profiles(rg) -> list[dict]:
    """시드 고정 가상 프로필. 지역은 그래프의 시도·시군구 중에서 고른다(값은 기준선에 함께 남긴다)."""
    rng = random.Random(SEED)
    regions = sorted(r for r, n in rg.nodes.items() if n.get("level") in ("SIDO", "SIGUNGU", "GU"))
    out = []
    for i in range(N_PROFILES):
        out.append({"id": f"p{i}", "region": rng.choice(regions), "business_age_years": rng.choice([None, 0.5, 2, 5, 9]),
                    "pre_founder": rng.choice([None, False, True]), "founder_age": rng.choice([None, 27, 35, 48]),
                    "applicant_type": rng.choice([None, "일반기업", "일반인", "대학생"])})
    return out


def collect() -> dict:
    """지금 코드·데이터로 지표와 판정을 잰다."""
    import condition_baseline_v11 as b
    from tools.graphrag.engine import TODAY, Engine
    from tools.graphrag.evaluator import Profile

    pre, summary, _, per_notice = b.measure("v1", None)
    extraction = None
    if summary is not None:
        micro = summary["common"]["micro"]
        extraction = {"micro_f1": micro["f1"], "micro_precision": micro["precision"], "micro_recall": micro["recall"],
                      "case_count": len(per_notice), "per_case_f1": {k: v["f1"] for k, v in sorted(per_notice.items())}}

    eng = Engine()
    gold_ids = json.loads(GOLD_IDS.read_text(encoding="utf-8"))
    missing = [g for g in gold_ids if g not in eng.by_id]
    profs = profiles(eng.rg)
    verdicts, eligible_total = {}, {}
    gold = set(gold_ids)
    for p in profs:
        prof = Profile(**{k: v for k, v in p.items() if k != "id"})
        res = eng.evaluate_all(prof, include_closed=True)
        eligible_total[p["id"]] = sum(1 for r in res if r["verdict"] == ELIGIBLE)
        for r in res:
            if r["notice_id"] in gold:
                verdicts[f"{p['id']}|{r['notice_id']}"] = r["verdict"]
    return {"data_today": TODAY, "preflight_errors": list(pre.get("errors") or []), "extraction": extraction,
            "profiles": profs, "missing_gold_notices": missing, "verdicts": dict(sorted(verdicts.items())),
            "eligible_total": eligible_total}


def compare(cur: dict, base: dict) -> dict:
    rules = {**DEFAULT_RULES, **(base.get("rules") or {})}
    fail, warn = [], []
    ex, bex = cur.get("extraction"), base.get("extraction") or {}
    # ④ 완전성
    new_pre = sorted(set(cur["preflight_errors"]) - set(base.get("preflight_errors") or []))
    if new_pre:
        fail.append(f"새 추출 사전 점검 오류: {', '.join(new_pre)}")
    elif cur["preflight_errors"]:
        warn.append(f"기준선에도 있던 사전 점검 오류: {', '.join(cur['preflight_errors'])}")
    if ex is None:
        fail.append("추출 점수를 내지 못함")
    elif ex["case_count"] != bex.get("case_count"):
        fail.append(f"추출 사례 수 {ex['case_count']} ≠ 기준선 {bex.get('case_count')}")
    if cur["missing_gold_notices"]:
        fail.append(f"데이터에 없는 정답 공고 {len(cur['missing_gold_notices'])}건")
    if set(cur["verdicts"]) != set(base.get("verdicts") or {}):
        fail.append(f"판정 사례 집합이 기준선과 다름({len(cur['verdicts'])} vs {len(base.get('verdicts') or {})}) → 프로필·정답 공고가 바뀌었으면 --update")
    # ① 절대 하한, ② 허용 하락폭
    if ex is not None:
        f1, bf1 = ex["micro_f1"], bex.get("micro_f1", 0.0)
        if f1 < rules["f1_floor"]:
            fail.append(f"추출 micro F1 {f1:.3f} < 하한 {rules['f1_floor']}")
        if bf1 - f1 > rules["f1_max_drop"]:
            fail.append(f"추출 micro F1 {bf1:.3f} → {f1:.3f}, 허용 하락폭 {rules['f1_max_drop']} 초과")
        worse = [k for k, v in ex["per_case_f1"].items() if v < (bex.get("per_case_f1") or {}).get(k, 0.0) - 1e-9]
        if worse:
            warn.append(f"추출 F1이 떨어진 공고 {len(worse)}건: {', '.join(worse[:5])}")
    # ③ 사례별 회귀
    changes = []
    for key, v in cur["verdicts"].items():
        old = (base.get("verdicts") or {}).get(key)
        if old is not None and old != v:
            changes.append({"case": key, "before": old, "after": v, "unsafe": v == ELIGIBLE})
    unsafe = [c for c in changes if c["unsafe"]]
    if unsafe:
        fail.append(f"안전 게이트: ELIGIBLE이 아니던 판정 {len(unsafe)}건이 ELIGIBLE로 바뀜")
    if len(changes) > len(unsafe):
        warn.append(f"그 밖의 판정 변화 {len(changes) - len(unsafe)}건")
    for pid, n in cur["eligible_total"].items():
        b = (base.get("eligible_total") or {}).get(pid)
        if b is not None and n > b:
            fail.append(f"안전 게이트: {pid}의 전체 공고 중 ELIGIBLE {b} → {n}")
    return {"passed": not fail, "fail": fail, "warn": warn, "changes": changes, "rules": rules,
            "micro_f1": ex["micro_f1"] if ex else None, "baseline_micro_f1": bex.get("micro_f1"),
            "data_today": cur["data_today"], "baseline_data_today": base.get("data_today")}


def summary_md(r: dict) -> str:
    lines = [f"## 평가 게이트: {'통과' if r['passed'] else '실패'}", "",
             f"- 추출 micro F1: {r['micro_f1']} (기준선 {r['baseline_micro_f1']}, 하한 {r['rules']['f1_floor']}, 허용 하락 {r['rules']['f1_max_drop']})",
             f"- 데이터 날짜: {r['data_today']} (기준선 {r['baseline_data_today']})", ""]
    lines += [f"- ❌ {m}" for m in r["fail"]] + [f"- ⚠️ {m}" for m in r["warn"]]
    if r["changes"]:
        lines += ["", "| 사례 | 전 | 후 | 안전 |", "|---|---|---|---|"]
        lines += [f"| {c['case']} | {c['before']} | {c['after']} | {'❌' if c['unsafe'] else ''} |" for c in r["changes"][:50]]
    lines += ["", "판정이 바뀌는 게 맞는 변경이면 `python tools/eval_gate.py --update`로 기준선을 고쳐 같은 PR에 넣는다."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="평가 회귀 게이트")
    ap.add_argument("--baseline", type=Path, default=BASELINE)
    ap.add_argument("--update", action="store_true", help="지금 결과로 기준선을 다시 만든다")
    ap.add_argument("--report", type=Path, help="비교 결과 JSON")
    ap.add_argument("--summary", type=Path, help="마크다운 요약(CI는 $GITHUB_STEP_SUMMARY)")
    a = ap.parse_args(argv)
    cur = collect()
    if a.update:
        old = json.loads(a.baseline.read_text(encoding="utf-8")) if a.baseline.exists() else {}
        cur["rules"] = old.get("rules") or DEFAULT_RULES
        cur["updated_at"] = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")
        a.baseline.parent.mkdir(parents=True, exist_ok=True)
        a.baseline.write_text(json.dumps(cur, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"기준선 저장: {a.baseline} (판정 {len(cur['verdicts'])}건, F1 {cur['extraction'] and cur['extraction']['micro_f1']})")
        return 0
    if not a.baseline.exists():
        print(f"기준선이 없습니다: {a.baseline} (먼저 --update)")
        return 1
    res = compare(cur, json.loads(a.baseline.read_text(encoding="utf-8")))
    md = summary_md(res)
    if a.report:
        a.report.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.summary:
        with a.summary.open("a", encoding="utf-8") as f:
            f.write(md)
    for stream in (sys.stdout,):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    print(md)
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
