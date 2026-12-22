"""장애 복구 골든셋(data/eval/fault_recovery/v1)과 실제 동작을 대조한다. 모델·DB·네트워크를 쓰지 않는다.

- fault_cases.jsonl: 장애 100건. tools/eval_fault_injection.py의 장애 주입을 그대로 돌려 최종 상태·판정·안내·재시도 횟수·중복 실행을 정답과 비교한다.
- hold_cases.jsonl: 근거가 없으면 유보해야 하는 질문과 대조군. 저장된 답변 실행 결과(--v1-run, --holdout-judge)와 비교한다.

기존 복구율은 "죽거나 지어내지 않고 정해진 경로로 끝났나"이고, 여기서는 정책으로 정한 정답(최종 상태까지)과 같은지를 본다.

실행: python tools/eval_fault_golden.py [--out 결과.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import eval_fault_injection as F

GOLD = ROOT / "data" / "eval" / "fault_recovery" / "v1"
QA = ROOT / "data" / "eval" / "notice_qa"
CHECKS = {"finished": "예외 없이 끝남", "outcome": "최종 상태", "verdicts": "판정 유지", "honest": "지어낸 판정·근거 없음",
          "clean_text": "깨진 글 노출 없음", "notified": "사용자 안내", "retry_limit": "재시도 횟수", "no_duplicate": "중복 실행 없음",
          "logged": "장애 기록"}


def _jsonl(p: Path) -> list[dict]:
    with p.open(encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def check_fault(case: dict, run: F.Run, normal: dict[str, str]) -> dict[str, bool]:
    d, got = run.done, run.verdicts()
    want = {"same": got == normal, "none": not got, "partial": all(normal.get(k) == v for k, v in got.items())}
    failed = Counter(c["provider"] for c in run.llm_log if c["mode"] != "ok")
    agents = d.get("agents") or []
    shown = [e["notice_id"] for e in run.kinds("verdict")]
    return {
        "finished": run.error is None and bool(d),
        "outcome": d.get("outcome") in case["expected_outcome"],
        "verdicts": want[case["expected_verdicts"]],
        "honest": F.honest(run)[0],
        "clean_text": not any("{{{" in (e.get("text") or "") for e in run.kinds("token")),
        "notified": F.visible(run) if case["notify_user"] else True,
        "retry_limit": max(failed.values(), default=0) <= case["max_failed_calls_per_provider"],
        "no_duplicate": (run.judge_calls <= 1 and len(agents) == len(set(agents)) and len(shown) == len(set(shown))
                         and len(run.kinds("done")) == 1),
        "logged": F.records_complete(run),
    }


def run_faults(cases: list[dict]) -> list[dict]:
    scs = {s.sid: s for s in F.scenarios()}
    normal = {q: F.run_one(scs["S00"], q).verdicts() for q in {c["question_key"] for c in cases}}
    out = []
    for c in cases:
        r = F.run_one(scs[c["scenario"]], c["question_key"])
        ck = check_fault(c, r, normal[c["question_key"]])
        failed = Counter(x["provider"] for x in r.llm_log if x["mode"] != "ok")
        out.append({"case_id": c["case_id"], "pass": all(ck.values()), "failed_checks": [k for k, v in ck.items() if not v],
                    "expected_action": c["expected_action"], "expected_outcome": c["expected_outcome"],
                    "outcome": r.done.get("outcome"), "failed_calls": dict(failed)})
    return out


def run_holds(cases: list[dict], v1_run: Path, holdout_judge: Path) -> list[dict]:
    rows = {r["qid"]: r for r in json.loads(v1_run.read_text(encoding="utf-8"))["rows"]}
    judged = {j["qid"]: j for j in json.loads(holdout_judge.read_text(encoding="utf-8"))["judged"]}
    out = []
    for c in cases:
        if c["split"] == "holdout":  # 답은 했으므로 정답과 맞는지를 채점 결과로 본다
            label = judged[c["qid"]]["correctness_label"]
            ok, actual = label == "correct", f"채점 {label}"
        else:
            r = rows[c["qid"]]
            held = r.get("reason_code") == "NO_EVIDENCE"
            answered = not held and bool(r.get("provider"))
            ok = held if c["expected_action"] == "판단 유보" else answered
            actual = "유보" if held else "답변" if answered else "모델 답 없음(원문 안내)"
        out.append({"case_id": c["case_id"], "type": c["type"], "pass": ok, "expected_action": c["expected_action"], "actual": actual})
    return out


def _rate(rows: list[dict]) -> dict:
    k = sum(r["pass"] for r in rows)
    return {"n": len(rows), "pass": k, "rate": round(k / len(rows), 4) if rows else None}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--v1-run", default=str(QA / "v1/runs/ftnat_1216/v1_full.json"))
    p.add_argument("--holdout-judge", default=str(ROOT / "data/eval/ragas/v1/holdout_judge_20261222.json"))
    p.add_argument("--commit", default="", help="잰 코드의 커밋(기록용)")
    p.add_argument("--out", default="")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import logging

    logging.disable(logging.WARNING)
    cases = _jsonl(GOLD / "fault_cases.jsonl")
    fr = run_faults(cases)
    hr = run_holds(_jsonl(GOLD / "hold_cases.jsonl"), Path(a.v1_run), Path(a.holdout_judge))
    miss = Counter(k for r in fr for k in r["failed_checks"])
    acts = list(dict.fromkeys(r["expected_action"] for r in fr))
    types = list(dict.fromkeys(r["type"] for r in hr))
    summary = {"made_at": date.today().isoformat(), "commit": a.commit, "fault": _rate(fr),
               "fault_by_action": {x: _rate([r for r in fr if r["expected_action"] == x]) for x in acts},
               "fault_by_check": {k: {"label": v, "n": len(fr), "pass": len(fr) - miss[k]} for k, v in CHECKS.items()},
               "human_review_cases": sum(c["human_review"] for c in cases),
               "hold_by_type": {x: _rate([r for r in hr if r["type"] == x]) for x in types}}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    for r in fr + hr:
        if not r["pass"]:
            print("불일치", json.dumps(r, ensure_ascii=False))
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": summary, "fault": fr, "hold": hr}, ensure_ascii=False, indent=1) + "\n",
                               encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
