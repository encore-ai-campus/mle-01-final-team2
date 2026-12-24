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
  $env:MODELS_CONFIG="config/models.eval.yaml"
  uv run python tools/eval_notice_qa.py run --crag v2 --out data/eval/notice_qa/v1/runs/v2_gpt.json
  # 설명(answer)까지 GPT로 재려면(로컬 시험 전용): $env:LLM_ALLOW_EXTERNAL_ANSWER="1"
  uv run python tools/eval_notice_qa.py run --crag v1 --no-router --out data/eval/notice_qa/v1/runs/v1_rule.json   # 모델 없이
  uv run python tools/eval_notice_qa.py compare data/eval/notice_qa/v1/runs/v1_gpt.json data/eval/notice_qa/v1/runs/v2_gpt.json
  # 그래프 근거(GraphRAG 2단계) 켜고/끄고, 자격 문항만(Neo4j 읽기 전용, .env의 NEO4J_*):
  uv run python tools/eval_notice_qa.py run --crag v2 --graph --qtypes 신청자격,제외대상 --out .../graph_on.json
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
# 의문사가 있으면 예·아니요 질문이 아니다("얼마까지 지원돼?", "어디로 하면 돼?")
WH_WORD = re.compile(r"얼마|어떤|어떻게|무슨|무엇|뭐|뭘|어디|언제|몇|누구|왜")


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def is_yes_no(question: str) -> bool:
    q = question.strip()
    return bool(YN_QUESTION.search(q)) and not WH_WORD.search(q)


async def run_one(graph, question: str, notice_id: str) -> dict:
    from agent.agents.notice_qa import run_qa

    retrieved: list[str] = []
    text: list[str] = []
    banners: list[str] = []
    grades: list[dict] = []
    graph_text: dict[str, str] = {}
    done: dict = {}
    async for ev in run_qa(graph, {"question": question, "notice_ids": [notice_id]}):
        k = ev.get("type")
        if k == "retrieval" and ev.get("mode") == "graph":  # 그래프 근거 구역(정리층 청크 파일에 없다): 채점에 쓸 글을 남긴다
            graph_text.update({c["chunk_id"]: c.get("text", "") for c in ev.get("chunks", [])})
        elif k == "retrieval":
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
            "provider": done.get("provider"), "banners": banners, "grades": grades, "text": "".join(text), "graph_text": graph_text}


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


def ranked_precision(context: list[str], gold: list[str]) -> float:
    """순위 가중 정밀도(RAGAS context precision과 같은 식): 정답 조각이 나온 순위마다의 정밀도 평균. 정답이 앞에 있을수록 1에 가깝다."""
    hits, total = 0, 0.0
    for rank, cid in enumerate(context, 1):
        if cid in gold:
            hits += 1
            total += hits / rank
    return total / hits if hits else 0.0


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
            # 아래 셋은 context_precision을 읽는 데 쓰는 값이다(2026-12-24). 정답표에는 답에 꼭 필요한 조각만 1~3개 적혀 있어,
            # 근거를 5개 넘기면 검색이 완벽해도 0.2~0.6이 한계다.
            "context_precision_max": _mean([min(len(set(r["chunk_ids"])), len(r["context"])) / len(r["context"]) for r in with_ctx]),
            "context_precision_ranked": _mean([ranked_precision(r["context"], r["chunk_ids"]) for r in with_ctx]),
            "citation_precision": _mean([overlap(r, "cited") / len(set(r["cited"])) for r in model_rows if r["cited"]]),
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

    gold = load_jsonl(Path(args.gold))[args.offset:]  # --offset·--limit으로 나눠 여러 개를 동시에 돌리고 merge로 합친다
    if args.qids:  # 특정 문항만(예: 시간 초과로 대체 응답이 된 문항 재실행)
        want = set(args.qids.split(","))
        gold = [g for g in gold if g["qid"] in want]
    if getattr(args, "qtypes", None):  # 문항 종류만(예: 신청자격,제외대상)
        kinds = set(args.qtypes.split(","))
        gold = [g for g in gold if g["qtype"] in kinds]
    if args.limit:
        gold = gold[: args.limit]
    prompt_version = None
    if args.qa_system:  # 예전 답변 프롬프트로 재현(예: main의 v0.1). 모듈 전역을 바꾸면 답변 노드가 호출 때 읽는다
        import agent.agents.notice_qa as NQ

        NQ.QA_SYSTEM = Path(args.qa_system).read_text(encoding="utf-8")
        NQ.PROMPT_VERSION = prompt_version = args.qa_system_version or Path(args.qa_system).stem
    repo = None
    if getattr(args, "graph", False):
        from tools.check_graph_boost_parity import neo4j_repo

        repo = neo4j_repo()
    graph, router, retriever = build(args.crag, not args.no_router, graph=repo)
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
    return {"made_at": datetime.now().isoformat(timespec="seconds"), "gold": str(Path(args.gold).resolve().relative_to(ROOT)),
            "crag": args.crag, "qa_prompt": prompt_version or "current", "graph_context": repo is not None,
            "qtypes": getattr(args, "qtypes", None),
            "retrieval_mode": "hybrid" if retriever.dense_ready else "bm25", "router": not args.no_router,
            "answer_model": any(model_answered(r) for r in rows), "metrics": score(rows),
            "cost": cost_block(rows, args.price_in, args.price_out), "rows": rows}


# ---------- 기준선(사다리 ①·②): 에이전트 없이 ----------
# ① llm_only: 검색 없이 공고명과 질문만 GPT에게 준다(모델이 공고 내용을 모른다)
# ② naive_rag: 지목한 공고 안에서 검색 상위 청크 6개를 그대로 넘겨 답하게 한다(근거 판정·재작성·거절 없음).
#    답변 프롬프트는 처음 에이전트와 같은 v0.1을 써서, ②→③ 차이가 'CRAG 단계'에서만 나오게 한다.
LLM_ONLY_SYSTEM = """너는 정부지원사업 도우미다. 사용자가 보고 있는 공고에 대한 질문에 한국어 1~4문장으로 답한다.
공고명만 주어지고 공고 원문은 없다. 모르는 내용은 지어내지 말고 모른다고 말한다."""
BASELINE_ABSTAIN = re.compile(r"확인하지 못했|확인되지 않|확인(하기|할\s*수)\s*(어렵|없)|찾지 못|알 수 없|모릅니다|모르겠|정보가 없|"
                              r"나와 있지 않|명시되어 있지 않|원문이 없|원문을 확인할 수 없")
NAIVE_TOP = 6


def _first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?。])\s", text.strip(), maxsplit=1)[0]


async def run_baseline(args) -> dict:
    from tools.eval_crag import build, cost_block

    import agent.agents.notice_qa as NQ

    gold = load_jsonl(Path(args.gold))
    if args.limit:
        gold = gold[: args.limit]
    _, router, retriever = build("v1", True)
    meta = {}
    with (ROOT / "data" / "cleaned" / "20261129" / "notices.jsonl").open(encoding="utf-8") as f:
        for line in f:
            n = json.loads(line)
            meta[n["notice_id"]] = n["title"]
    qa_system = Path(args.qa_system).read_text(encoding="utf-8") if args.qa_system else NQ.QA_SYSTEM
    sem = asyncio.Semaphore(args.workers)

    async def one(g: dict) -> dict:
        title = meta.get(g["notice_id"], g["notice_id"])
        hits, ctx = [], []
        if args.mode == "naive_rag":
            res = await asyncio.to_thread(retriever.search_detailed, g["question"], {g["notice_id"]}, NQ.TOP_K)
            hits = res["hits"]
            top = hits[:NAIVE_TOP]
            ctx = [h["chunk"]["chunk_id"] for h in top]
            sources = [{"id": h["chunk"]["chunk_id"], "공고": title, "구역": NQ.section_label(h["chunk"]["section"]),
                        "원문": h["chunk"]["text"][:NQ.CONTEXT_CHARS]} for h in top]
            msgs = [{"role": "system", "content": qa_system},
                    {"role": "user", "content": f"<sources>{json.dumps(sources, ensure_ascii=False)}</sources>\n질문: {g['question']}"}]
        else:
            msgs = [{"role": "system", "content": LLM_ONLY_SYSTEM}, {"role": "user", "content": f"공고명: {title}\n질문: {g['question']}"}]
        async with sem:
            t = time.perf_counter()  # 대기 시간은 빼고 모델 응답 시간만 잰다
            try:
                c = await router.inner.generate("answer", msgs)
                text, usage, err = c.text, c.usage or {}, None
            except Exception as e:  # noqa: BLE001
                text, usage, err = "", {}, f"{type(e).__name__}: {e}"[:200]
        abstain = bool(text) and bool(BASELINE_ABSTAIN.search(_first_sentence(text)))
        return {"qid": g["qid"], "notice_id": g["notice_id"], "stratum": g["stratum"], "kind": g["kind"], "qtype": g["qtype"],
                "question": g["question"], "chunk_ids": g["chunk_ids"], "retrieved": [h["chunk"]["chunk_id"] for h in hits],
                "context": [] if abstain else ctx, "cited": NQ.CITATION.findall(text) if hasattr(NQ, "CITATION") else [],
                "outcome": "held" if abstain else ("error" if err else "answered"),
                "reason_code": "NO_EVIDENCE" if abstain else None, "tools_used": [args.mode], "provider": "gpt" if text else None,
                "banners": [], "grades": [], "text": text, "error": err, "seconds": round(time.perf_counter() - t, 3), "llm_calls": 1,
                "tokens_in": int(usage.get("prompt_tokens") or 0), "tokens_out": int(usage.get("completion_tokens") or 0)}

    rows = await asyncio.gather(*[one(g) for g in gold])
    return {"made_at": datetime.now().isoformat(timespec="seconds"), "gold": str(Path(args.gold).resolve().relative_to(ROOT)),
            "crag": args.mode, "qa_prompt": (args.qa_system_version or "current") if args.mode == "naive_rag" else "llm_only",
            "retrieval_mode": "hybrid" if retriever.dense_ready else "bm25", "router": True,
            "note": "기준선: 거절은 답변 첫 문장이 '확인하지 못했다·모른다' 류이면 거절로 셌다",
            "answer_model": True, "metrics": score(rows), "cost": cost_block(rows, args.price_in, args.price_out), "rows": rows}


def merge(paths: list[str], out: str, price_in: float | None = None, price_out: float | None = None) -> dict:
    """나눠 돌린 run 결과를 qid 순서로 합치고 지표·비용을 다시 계산한다."""
    from tools.eval_crag import cost_block

    parts = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    rows = sorted([r for p in parts for r in p["rows"]], key=lambda r: r["qid"])
    if len({r["qid"] for r in rows}) != len(rows):
        raise SystemExit("같은 qid가 여러 조각에 있다(offset·limit 확인)")
    res = {**{k: v for k, v in parts[0].items() if k not in ("rows", "metrics", "cost")},
           "made_at": datetime.now().isoformat(timespec="seconds"), "merged_from": [Path(p).name for p in paths],
           "metrics": score(rows), "cost": cost_block(rows, price_in, price_out), "rows": rows}
    Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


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
    r.add_argument("--crag", choices=["v1", "v2", "single"], required=True)
    r.add_argument("--gold", default=str(GOLD))
    r.add_argument("--out", required=True)
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--offset", type=int, default=0, help="앞에서 이만큼 건너뛴다(나눠 돌리기용)")
    r.add_argument("--qids", default=None, help="이 문항만(쉼표로 구분, 예: Q061,Q126)")
    r.add_argument("--no-router", action="store_true", help="모델 없이(규칙 판정·템플릿)")
    r.add_argument("--graph", action="store_true", help="그래프 근거 켜기(Neo4j 읽기 전용, GraphRAG 2단계)")
    r.add_argument("--qtypes", default=None, help="이 문항 종류만(쉼표로 구분, 예: 신청자격,제외대상)")
    r.add_argument("--price-in", type=float, default=None, help="입력 1M 토큰당 달러")
    r.add_argument("--price-out", type=float, default=None, help="출력 1M 토큰당 달러")
    r.add_argument("--qa-system", default=None, help="답변 프롬프트를 이 파일 내용으로 바꿔 재현(예: data/eval/notice_qa/v1/qa_system_v0.1.txt)")
    r.add_argument("--qa-system-version", default=None, help="그 프롬프트의 버전 이름(기록용)")
    b = sub.add_parser("baseline", help="사다리 기준선: ① llm_only ② naive_rag")
    b.add_argument("--mode", choices=["llm_only", "naive_rag"], required=True)
    b.add_argument("--gold", default=str(GOLD))
    b.add_argument("--out", required=True)
    b.add_argument("--limit", type=int, default=None)
    b.add_argument("--workers", type=int, default=4)
    b.add_argument("--price-in", type=float, default=None)
    b.add_argument("--price-out", type=float, default=None)
    b.add_argument("--qa-system", default=None, help="naive_rag 답변 프롬프트 파일(기본: 현재 QA_SYSTEM)")
    b.add_argument("--qa-system-version", default=None)
    c = sub.add_parser("compare")
    c.add_argument("paths", nargs="+")
    m = sub.add_parser("merge", help="나눠 돌린 run 결과 합치기")
    m.add_argument("paths", nargs="+")
    m.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "compare":
        compare(a.paths)
        return 0
    if a.cmd == "merge":
        res = merge(a.paths, a.out)
        print(json.dumps({k: res["metrics"][k] for k in ("answerable_metrics", "unanswerable_metrics", "abstain", "style")},
                         ensure_ascii=False))
        return 0
    res = asyncio.run(run_baseline(a) if a.cmd == "baseline" else run(a))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res["metrics"][k] for k in ("answerable_metrics", "unanswerable_metrics", "abstain", "style")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
