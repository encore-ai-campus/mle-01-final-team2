"""공고 내용 질의 골든셋(data/eval/notice_qa/v1/questions.jsonl, 사람 검수 160문항)으로 notice_qa를 채점한다.

검색 평가셋(tools/eval_crag.py, 공고 찾기 질의)과 달리, 질문마다 그 공고를 지목하고(notice_ids) 내용을 묻는다
("이 공고에 질문하기"와 같은 쓰임). 단위는 청크다.

지표
- 답 있는 질문(answerable)
  - 근거 적중률(context_hit): 답변에 넘긴 근거 청크에 정답 청크가 하나라도 있는 비율. **주 지표**
  - 근거 재현율(context_recall): 정답 청크 중 근거로 넘긴 비율의 평균
  - 근거 정밀도(context_precision, 참고): 근거로 넘긴 청크 중 정답 청크 비율. 정답 표시가 없는 청크도 맞을 수 있어 낮게 나온다
  - 검색 적중률(retrieval_hit): 검색 결과에 정답 청크가 있었던 비율(근거 고르기의 상한)
  - 잘못 거절(false_abstain): 답이 있는데 "근거 없음"으로 거절한 비율
  - 인용 적중률(citation_hit): 답변이 인용한 청크에 정답 청크가 있는 비율(설명 모델을 쓴 실행에서만 의미)
- 답 없는 질문(unanswerable)
  - 올바른 거절(abstain_rate), 거절 중 안내 문구(with_guide)·링크(with_link)가 붙은 비율
- 전체: 거절 F1(거절 = 양성, 정답 = 답 없는 질문), 비용·지연(tools/eval_crag.cost_block)
- 말투(설명 모델이 답한 것만): 예·아니요 질문이 "네,"·"아니요,"·"공고 내용만으로는 단정하기 어렵습니다"로 시작하는 비율

실행
  $env:MODELS_CONFIG="config/models.eval_openai.yaml"
  uv run python tools/eval_notice_qa.py run --crag v2 --out data/eval/notice_qa/v1/runs/v2_gpt.json
  # 설명(answer)까지 GPT로 재려면(로컬 시험 전용): $env:LLM_ALLOW_EXTERNAL_ANSWER="1"
  uv run python tools/eval_notice_qa.py run --crag v1 --no-router --out data/eval/notice_qa/v1/runs/v1_rule.json   # 모델 없이
  uv run python tools/eval_notice_qa.py compare data/eval/notice_qa/v1/runs/v1_gpt.json data/eval/notice_qa/v1/runs/v2_gpt.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
GOLD = ROOT / "data" / "eval" / "notice_qa" / "v1" / "questions.jsonl"

# 예·아니요로 답할 질문(끝말)과, 결론을 먼저 말한 답의 시작
YN_QUESTION = re.compile(r"(돼|되나|되나요|돼요|있어|있나요|있어요|가능해|가능한가요|할 수 있어|할 수 있나요|해도 돼|받을 수 있어|들을 수 있어|해야 해|해야 돼|내야 해|내야 돼|맞아)\??\s*$")
CONCLUSION_FIRST = re.compile(r"^\s*(네|예|아니요|아니오|아뇨)\s*[,.]|^\s*공고 내용만으로는 단정하기 어렵")


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def is_yes_no(question: str) -> bool:
    return bool(YN_QUESTION.search(question.strip()))


async def run_one(graph, question: str, notice_id: str) -> dict:
    from agent.agents.notice_qa import run_qa

    retrieved: list[str] = []
    text: list[str] = []
    banners: list[str] = []
    grades: list[dict] = []
    done: dict = {}
    async for ev in run_qa(graph, {"question": question, "notice_ids": [notice_id]}):
        k = ev.get("type")
        if k == "retrieval":
            retrieved += [c["chunk_id"] for c in ev.get("chunks", [])]
        elif k == "token":
            text.append(ev.get("text", ""))
        elif k == "banner":
            banners.append(ev.get("code", ""))
        elif k == "grade":
            grades += ev.get("labels", [])
        elif k == "done":
            done = ev
    return {"retrieved": list(dict.fromkeys(retrieved)), "context": done.get("context", []), "cited": done.get("cited", []),
            "outcome": done.get("outcome"), "reason_code": done.get("reason_code"), "tools_used": done.get("tools_used", []),
            "provider": done.get("provider"), "banners": banners, "grades": grades, "text": "".join(text)}


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
            "tp": tp, "fp": fp, "fn": fn}


def model_answered(r: dict) -> bool:
    """설명 모델이 실제로 답을 썼나(규칙 템플릿·추출형 답은 말투 채점에서 뺀다)."""
    return r.get("outcome") == "answered" and bool(r.get("provider")) and r.get("provider") != "rule_template"


def score(rows: list[dict]) -> dict:
    """rows: 질문마다 골든셋 칸(kind, chunk_ids, question) + run_one 결과."""
    ans = [r for r in rows if r["kind"] == "answerable"]
    una = [r for r in rows if r["kind"] == "unanswerable"]
    abst = lambda r: r.get("reason_code") == "NO_EVIDENCE"  # noqa: E731

    def overlap(r: dict, key: str) -> int:
        return len(set(r[key]) & set(r["chunk_ids"]))

    answered = [r for r in ans if not abst(r)]
    with_ctx = [r for r in answered if r["context"]]
    model_rows = [r for r in answered if model_answered(r)]
    yn = [r for r in rows if not abst(r) and model_answered(r) and is_yes_no(r["question"])]
    held_una = [r for r in una if abst(r)]
    out = {
        "questions": len(rows), "answerable": len(ans), "unanswerable": len(una),
        "answerable_metrics": {
            "context_hit": _rate(sum(1 for r in ans if overlap(r, "context")), len(ans)),
            "context_recall": _mean([overlap(r, "context") / len(r["chunk_ids"]) for r in ans if r["chunk_ids"]]),
            "context_precision": _mean([overlap(r, "context") / len(r["context"]) for r in with_ctx]),
            "retrieval_hit": _rate(sum(1 for r in ans if overlap(r, "retrieved")), len(ans)),
            "false_abstain": _rate(len(ans) - len(answered), len(ans)),
            "citation_hit": _rate(sum(1 for r in model_rows if overlap(r, "cited")), len(model_rows)),
            "model_answered": len(model_rows),
        },
        "unanswerable_metrics": {
            "abstain_rate": _rate(len(held_una), len(una)),
            "with_guide": _rate(sum(1 for r in held_una if "abstain_guide" in r.get("tools_used", [])), len(held_una)),
            "with_link": _rate(sum(1 for r in held_una if "http" in r.get("text", "")), len(held_una)),
        },
        "abstain": _prf(tp=len(held_una), fp=sum(1 for r in ans if abst(r)), fn=len(una) - len(held_una)),
        "style": {"yes_no_answered_by_model": len(yn),
                  "conclusion_first": _rate(sum(1 for r in yn if CONCLUSION_FIRST.search(r["text"])), len(yn))},
        "errors": sum(1 for r in rows if r.get("error")),
    }
    by = defaultdict(list)
    for r in rows:
        by[r["stratum"]].append(r)
    out["by_stratum"] = {k: {"n": len(v),
                             "context_hit": _rate(sum(1 for r in v if r["kind"] == "answerable" and overlap(r, "context")),
                                                  sum(1 for r in v if r["kind"] == "answerable")),
                             "abstain_rate_unanswerable": _rate(sum(1 for r in v if r["kind"] == "unanswerable" and abst(r)),
                                                                sum(1 for r in v if r["kind"] == "unanswerable"))}
                         for k, v in sorted(by.items())}
    return out


async def run(args) -> dict:
    from tools.eval_crag import build, cost_block

    gold = load_jsonl(Path(args.gold))
    if args.limit:
        gold = gold[: args.limit]
    graph, router, retriever = build(args.crag, not args.no_router)
    rows = []
    for g in gold:
        if router is not None:
            router.reset()
        t = time.perf_counter()
        try:
            res = await run_one(graph, g["question"], g["notice_id"])
        except Exception as e:  # noqa: BLE001 - 한 문항 실패가 전체를 멈추지 않게
            res = {"retrieved": [], "context": [], "cited": [], "outcome": "error", "reason_code": None, "tools_used": [],
                   "provider": None, "banners": [], "grades": [], "text": "", "error": f"{type(e).__name__}: {e}"[:300]}
        dt = time.perf_counter() - t
        rows.append({"qid": g["qid"], "notice_id": g["notice_id"], "stratum": g["stratum"], "kind": g["kind"], "qtype": g["qtype"],
                     "question": g["question"], "chunk_ids": g["chunk_ids"], **res, "seconds": round(dt, 3),
                     "llm_calls": router.calls if router else 0, "tokens_in": router.tokens_in if router else 0,
                     "tokens_out": router.tokens_out if router else 0, "by_role": dict(router.by_role) if router else {}})
        hit = "적중" if set(res["context"]) & set(g["chunk_ids"]) else "-"
        print(f"{g['qid']} {g['kind'][:5]} {res['outcome']:<9} {hit} {dt:.2f}s", flush=True)
    return {"made_at": datetime.now().isoformat(timespec="seconds"), "gold": str(Path(args.gold).relative_to(ROOT)),
            "crag": args.crag, "retrieval_mode": "hybrid" if retriever.dense_ready else "bm25", "router": not args.no_router,
            "answer_model": any(model_answered(r) for r in rows), "metrics": score(rows),
            "cost": cost_block(rows, args.price_in, args.price_out), "rows": rows}


def compare(paths: list[str]) -> None:
    runs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    lines = [("근거 적중률", "answerable_metrics", "context_hit"), ("근거 재현율", "answerable_metrics", "context_recall"),
             ("근거 정밀도(참고)", "answerable_metrics", "context_precision"), ("검색 적중률", "answerable_metrics", "retrieval_hit"),
             ("잘못 거절", "answerable_metrics", "false_abstain"), ("인용 적중률", "answerable_metrics", "citation_hit"),
             ("올바른 거절", "unanswerable_metrics", "abstain_rate"), ("거절에 안내", "unanswerable_metrics", "with_guide"),
             ("거절에 링크", "unanswerable_metrics", "with_link"), ("결론 먼저(예·아니요)", "style", "conclusion_first")]
    print("| 지표 | " + " | ".join(f"{Path(p).stem}" for p in paths) + " |")
    print("|---|" + "---:|" * len(paths))
    for name, sec, key in lines:
        print(f"| {name} | " + " | ".join(str(r["metrics"][sec].get(key)) for r in runs) + " |")
    print("| 거절 F1 | " + " | ".join(str(r["metrics"]["abstain"]["f1"]) for r in runs) + " |")
    print("| 지연 p50(초) | " + " | ".join(str(r["cost"].get("latency_p50_s")) for r in runs) + " |")
    print("| 토큰/질문 | " + " | ".join(str(r["cost"].get("tokens_per_query")) for r in runs) + " |")
    print("| $/1천 질문 | " + " | ".join(str(r["cost"].get("usd_per_1k_queries", "-")) for r in runs) + " |")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--crag", choices=["v1", "v2"], required=True)
    r.add_argument("--gold", default=str(GOLD))
    r.add_argument("--out", required=True)
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--no-router", action="store_true", help="모델 없이(규칙 판정·템플릿)")
    r.add_argument("--price-in", type=float, default=None, help="입력 1M 토큰당 달러")
    r.add_argument("--price-out", type=float, default=None, help="출력 1M 토큰당 달러")
    c = sub.add_parser("compare")
    c.add_argument("paths", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "compare":
        compare(a.paths)
        return 0
    res = asyncio.run(run(a))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res["metrics"][k] for k in ("answerable_metrics", "unanswerable_metrics", "abstain", "style")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
