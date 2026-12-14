#!/usr/bin/env python3
"""답변 품질 자기점검(명세 G7, agent/answer_check.py)을 실제 공고 질의 답에 돌려 본다.

1. 공고 질의 평가셋(data/eval/notice_qa/v1, 답할 수 있는 문항)을 notice_qa로 답한다(지목 공고 하나 범위).
2. 답에서 물은 항목이 빠졌는지(unanswered) 본다 → 점검이 걸린 비율.
3. 걸린 문항은 오케스트레이터가 하듯 빠진 항목 이름을 덧붙인 질문(focus_question)으로 한 번 더 답하고,
   다시 점검해 빠진 항목이 채워졌는지 센다. 추가 시간·모델 호출도 센다.
4. 같은 점검을 정답 답(answer)에도 돌려 '잘못 걸림'의 상한을 본다.

사용: MODELS_CONFIG=config/models.eval.yaml uv run python tools/measure_answer_check.py --out 결과.json [--limit N]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
GOLD = ROOT / "data/eval/notice_qa/v1/questions.jsonl"


def summarize(rows: list[dict]) -> dict:
    """문항별 결과 → 집계. rows: {missing, gold_missing, retried, missing_after, seconds_first, seconds_retry, calls_retry}."""
    n = len(rows)
    trig = [r for r in rows if r["missing"]]
    fixed = [r for r in trig if r.get("retried") and not r["missing_after"]]
    partly = [r for r in trig if r.get("retried") and r["missing_after"] and len(r["missing_after"]) < len(r["missing"])]
    items = sum(len(r["missing"]) for r in trig)
    items_fixed = sum(len(set(r["missing"]) - set(r.get("missing_after") or [])) for r in trig if r.get("retried"))
    return {"questions": n, "triggered": len(trig), "trigger_rate": round(len(trig) / n, 3) if n else None,
            "gold_answer_triggered": sum(1 for r in rows if r["gold_missing"]),
            "fixed_all": len(fixed), "fixed_some": len(partly), "items_missing": items, "items_filled": items_fixed,
            "retry_seconds_mean": round(sum(r["seconds_retry"] for r in trig) / len(trig), 2) if trig else None,
            "retry_llm_calls_mean": round(sum(r["calls_retry"] for r in trig) / len(trig), 2) if trig else None}


async def run(limit: int | None, gold_path: Path = GOLD) -> dict:
    from eval_crag import build
    from eval_notice_qa import load_jsonl, run_one

    from agent.answer_check import focus_question, unanswered

    gold = [g for g in load_jsonl(gold_path) if g["kind"] == "answerable"][: limit or None]
    graph, router, _ = build("v2", True)
    rows = []
    for g in gold:
        router.reset()
        t = time.perf_counter()
        first = await run_one(graph, g["question"], g["notice_id"])
        row = {"qid": g["qid"], "question": g["question"], "outcome": first["outcome"], "seconds_first": round(time.perf_counter() - t, 2),
               "missing": unanswered(g["question"], first["text"]) if first["outcome"] in ("answered", "degraded") else [],
               "gold_missing": unanswered(g["question"], g.get("answer", "")), "text": first["text"][:600]}
        row.update(retried=False, missing_after=None, seconds_retry=0.0, calls_retry=0)
        if row["missing"]:
            router.reset()
            t = time.perf_counter()
            second = await run_one(graph, focus_question(g["question"], row["missing"]), g["notice_id"])
            row.update(retried=True, seconds_retry=round(time.perf_counter() - t, 2), calls_retry=router.calls,
                       missing_after=unanswered(g["question"], first["text"] + "\n" + second["text"]),
                       text_retry=second["text"][:600])
        rows.append(row)
        print(g["qid"], row["outcome"], row["missing"], "→", row["missing_after"], flush=True)
    return {"measured_at": date.today().isoformat(), "gold": str(Path(gold_path).resolve().relative_to(ROOT)), "summary": summarize(rows), "rows": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--gold", type=Path, default=GOLD, help="다른 문항(예: data/eval/notice_qa/v2_hardneg/questions.jsonl)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    rep = asyncio.run(run(a.limit, a.gold))
    a.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rep["summary"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
