"""같은 질문을 되풀이하거나 말을 바꿔 물었을 때 sLLM 설명이 얼마나 같은지 잰다(2026-12-23, 강사 피드백 '설명 일관성').

- 반복: 같은 질문 N번. 바꿔 묻기: 뜻이 같은 다른 문장.
- 재는 것: 처리 결과(답함·거절), 판정 말(된다·안 된다), 꼭 있어야 할 사실, 숫자, 인용 문단, 글 유사도.
- 공고를 고정하고 실제 notice_qa 그래프(운영과 같은 single 모드)를 돌린다. 임베딩이 없으면 BM25만 쓴다.

실행: MODELS_CONFIG=config/models.eval_local.yaml python tools/eval_consistency.py run --out <결과.json>
      python tools/eval_consistency.py score --out <결과.json>     # 모델 없이 다시 채점
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]
CASES = ROOT / "data" / "eval" / "consistency" / "v1" / "cases.jsonl"
CITE = re.compile(r"\[([^\[\]\s]+#[^\[\]\s]+)\]")
NUM = re.compile(r"\d[\d,.]*\s*(?:억|천만|백만|만|천)?\s*(?:원|세|년|개월|%|명|일|회|건|배|월)")
NO = re.compile(r"(신청|참여|지원|수강|접수|받|들으?)[^.\n]{0,14}(수\s*없|불가|안\s*[되돼]|어렵|못)|제외\s*(대상|됩|돼)|대상이\s*아|대상에\s*(해당하지|포함되지)")
YES = re.compile(r"(신청|참여|지원|수강|접수|받|들)[^.\n]{0,14}(수\s*있|가능)(?!는지)")


def stance(text: str) -> str:
    """답이 된다고 하는지 안 된다고 하는지. 첫 문장의 '아니요'를 먼저 보고, 둘 다 말하면 조건부(cond), 없으면 none.

    "네, …는 신청할 수 없습니다"처럼 질문에 맞장구치고 안 된다고 하는 답이 있어 '네'만으로는 정하지 않는다."""
    t = CITE.sub("", text).strip()
    if t.startswith("아니"):
        return "no"
    no, yes = bool(NO.search(t)), bool(YES.search(NO.sub(" ", t)))
    return "cond" if no and yes else "no" if no else "yes" if yes else "none"


def features(case: dict, run: dict) -> dict:
    """거절한 답(held 등)은 안내문이라 판정·사실·숫자를 재지 않는다. 처리 결과가 다른 것으로만 센다."""
    if run.get("outcome") != "answered":
        return {"outcome": run.get("outcome"), "stance": None, "facts": None, "numbers": None, "cites": None}
    body = CITE.sub("", run.get("answer") or "")
    tight = re.sub(r"[\s,]", "", body)  # 모델이 "7 년", "3,000 만원"처럼 띄어 쓴다
    return {"outcome": "answered", "stance": stance(body) if case.get("stance") else None,
            "facts": [any(re.sub(r"[\s,]", "", a) in tight for a in alts) for alts in case.get("facts", [])],
            "numbers": sorted({re.sub(r"[\s,]", "", m) for m in NUM.findall(body)}),
            "cites": sorted(set(CITE.findall(run.get("answer") or "")))}


def jaccard(a, b) -> float:
    a, b = set(a), set(b)
    return 1.0 if not a and not b else len(a & b) / len(a | b)


def text_similarity(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, CITE.sub("", a), CITE.sub("", b), autojunk=False).ratio()


def compare(case: dict, runs: list[dict]) -> dict:
    """같은 뜻의 질문에 나온 답들을 둘씩 견준다. 답한 것끼리만 내용을 견주고, 답했다 거절했다 하면 outcome에 센다."""
    fs = [(features(case, r), r.get("answer") or "") for r in runs]
    ans = [x for x in fs if x[0]["outcome"] == "answered"]
    pairs = list(itertools.combinations(ans, 2))
    mean = lambda xs: round(statistics.mean(xs), 4) if xs else None
    st = {f["stance"] for f, _ in ans} - {None}
    return {"answered": len(ans), "runs": len(runs), "same_outcome": len({f["outcome"] for f, _ in fs}) == 1,
            "contradiction": {"yes", "no"} <= st if case.get("stance") else None,
            "same_facts": all(a["facts"] == b["facts"] for (a, _), (b, _) in pairs) if case.get("facts") and pairs else None,
            "numbers": mean([jaccard(a["numbers"], b["numbers"]) for (a, _), (b, _) in pairs]),
            "cites": mean([jaccard(a["cites"], b["cites"]) for (a, _), (b, _) in pairs]),
            "text": mean([text_similarity(x, y) for (_, x), (_, y) in pairs])}


def score(cases: list[dict], rows: list[dict]) -> dict:
    out: dict = {"questions": len(cases), "runs": len(rows)}
    per = {}
    for kind in ("repeat", "paraphrase"):
        cmp = {}
        for c in cases:  # 바꿔 묻기는 원래 질문 한 번과 바꾼 질문들을 견준다
            mine = [r for r in rows if r["qid"] == c["qid"] and (r["kind"] == kind or (r["kind"] == "repeat" and r["i"] == 0))]
            cmp[c["qid"]] = compare(c, mine)
        per[kind] = cmp
        out[kind] = {}
        for k in ("same_outcome", "contradiction", "same_facts"):
            v = [x[k] for x in cmp.values() if x[k] is not None]
            out[kind][k] = f"{sum(v)}/{len(v)}"
        for k in ("numbers", "cites", "text"):
            v = [x[k] for x in cmp.values() if x[k] is not None]
            out[kind][k] = round(statistics.mean(v), 4) if v else None
    by = {c["qid"]: c for c in cases}
    fs = [features(by[r["qid"]], r) for r in rows]
    hit = [x for f in fs if f["outcome"] == "answered" for x in f["facts"]]
    out["answered"] = f"{sum(f['outcome'] == 'answered' for f in fs)}/{len(fs)}"
    out["fact_recall_answered"] = f"{sum(hit)}/{len(hit)}"
    out["outcome_changed"] = {k: sorted(q for q, x in cmp.items() if not x["same_outcome"]) for k, cmp in per.items()}
    out["facts_changed"] = {k: sorted(q for q, x in cmp.items() if x["same_facts"] is False) for k, cmp in per.items()}
    out["per_question"] = per
    return out


async def run(cases: list[dict], repeat: int, workers: int) -> dict:
    from tools.eval_crag import build

    from agent.agents.notice_qa import run_qa
    app, _, retriever = build("single", True)
    sem = asyncio.Semaphore(workers)

    async def one(c: dict, kind: str, i: int, q: str) -> dict:
        async with sem:
            t, text, done = time.perf_counter(), "", {}
            async for ev in run_qa(app, {"question": q, "notice_ids": [c["notice_id"]], "include_closed": True}):
                if ev.get("type") == "token":
                    text += ev.get("text", "")
                elif ev.get("type") == "done":
                    done = ev
            return {"qid": c["qid"], "kind": kind, "i": i, "question": q, "answer": text.strip(), "outcome": done.get("outcome"),
                    "reason_code": done.get("reason_code"), "provider": done.get("provider"), "seconds": round(time.perf_counter() - t, 2)}

    jobs = [one(c, "repeat", i, c["question"]) for c in cases for i in range(repeat)]
    jobs += [one(c, "paraphrase", i, q) for c in cases for i, q in enumerate(c["paraphrases"])]
    rows = await asyncio.gather(*jobs)
    return {"date": time.strftime("%Y-%m-%d %H:%M"), "repeat": repeat, "retrieval": "hybrid" if retriever.dense_ready else "bm25", "rows": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="sLLM 설명 일관성")
    ap.add_argument("cmd", choices=["run", "score"])
    ap.add_argument("--cases", type=Path, default=CASES)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args(argv)
    cases = [json.loads(x) for x in a.cases.read_text(encoding="utf-8").splitlines() if x.strip()]
    res = asyncio.run(run(cases, a.repeat, a.workers)) if a.cmd == "run" else json.loads(a.out.read_text(encoding="utf-8"))
    down = sum(r.get("outcome") in ("degraded", "failed", None) for r in res["rows"])
    if down:  # 대체 문구는 늘 같아서 일관성이 높게 나온다. 모델 답이 아닌 것이 섞이면 채점하지 않는다
        a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"모델이 답하지 못한 실행 {down}/{len(res['rows'])}건. 채점하지 않는다(모델 연결과 answer_notice 역할을 확인)")
        return 1
    res["summary"] = score(cases, res["rows"])
    a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in res["summary"].items() if k != "per_question"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
