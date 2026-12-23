"""Reflection(자기점검) 평가: 오류를 심은 답을 실제 점검 경로에 흘려 오류 탐지율·오탐률·오류 수정률을 잰다.

흐름(실제 코드를 그대로 돈다)
  슈퍼바이저(agent/orchestrator.py, 계획만 문항의 plan으로 고정) → [판정 결과를 내는 가짜 eligibility] →
  실제 notice_qa 그래프(agent/agents/notice_qa.py, 기본 single 모드 = 운영 설정) → 슈퍼바이저 reflect의 답 점검(answer_check)
- 검색기는 문항에 적힌 원문 구역만 돌려주는 고정 검색기다(검색 품질은 이 평가 범위가 아니다).
- 답변 모델 자리에는 문항의 "심은 답"(answer)을 흘리는 가짜 스트림을 꽂는다. 그래서 notice_qa 안의 점검
  (출력 가드: 근거 id 검증·판정과 모순·금지 표현, single 보정: 근거 표시 없는 답 거절·원문 없는 숫자·'명시 안 됨' 추론)이
  모델 대신 이 답을 받는다. 판정 결과는 가짜 eligibility가 문항의 eligibility_verdicts로 낸다(판정 단계는 Planner 평가 몫).
- 답 점검이 빠진 항목을 찾으면 슈퍼바이저가 notice_qa를 한 번 더 부른다(기존 재시도 경로).
  두 번째 답은 --router면 실제 모델(MODELS_CONFIG)이 쓴다. 모델이 없으면 기존 장애 경로(추출형 답)로 내려가므로
  빠진 항목 유형의 수정률은 재지 않고(None) 추출형 결과만 따로 남긴다.
- CRAG 모델 판정은 --crag v2 --router일 때만 돈다(운영 single 모드에는 없다).

문항 유형(cat): WRONG_VERDICT(판정 결과와 다른 말) · UNRELATED_CITATION(엉뚱한 근거 표시) · UNSUPPORTED(근거 없는 문장) ·
MISSING_PART(물은 항목 빠짐) · CLEAN(오류 없음, 오탐 측정용). designed_checker가 null인 세부 유형은 그 오류를 겨냥한
점검이 코드에 없다는 뜻이고, 결과표에 "점검 없음"으로 따로 보인다(점검을 새로 만들지 않는다).

지표
- 탐지율: 오류 문항 중 점검이 걸린 비율. 걸림 = 심은 오류 문장(error_span)이 첫 답에서 빠짐·답 전체 차단/거절,
  MISSING_PART는 답 점검이나 notice_qa 원문 보충(tools_used의 fill_missing:항목, 2026-12-17)이 그 항목(missing)을 빠졌다고 본 것.
  CLEAN 문항에서 원문 보충이 걸리면 오탐으로 센다.
- 오탐률: CLEAN 문항 중 무엇이든 걸린 비율(문장이 빠짐·차단·거절·답 점검 재시도).
- 수정률: 최종 출력에 오류가 없고(error_span 없음) 맞는 부분(keep_span)은 남은 비율. 오류는 없어졌지만 맞는 부분도
  사라진 경우(안전 문구·거절로 대체)는 safe_fallback으로 따로 센다. MISSING_PART는 재시도 뒤 그 항목이 답에 들어갔는지.

실행
  uv run python tools/eval_reflection.py run --out data/eval/reflection/v1/runs/offline.json            # 모델 없음
  $env:MODELS_CONFIG="config/models.eval_local.yaml"   # RunPod vLLM 9B만(.env의 VLLM_BASE_URL·VLLM_MODEL), OpenAI로 넘어가지 않음
  uv run python tools/eval_reflection.py run --router --out data/eval/reflection/v1/runs/model.json     # 재시도 답을 모델이 씀
  uv run python tools/eval_reflection.py run --router --crag v2 --out data/eval/reflection/v1/runs/model_v2.json
  --no-answer-check: 운영 기본값(ORCH_ANSWER_CHECK=0, 답 점검 끔)으로 돌린다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DIR = ROOT / "data" / "eval" / "reflection" / "v1"
CASES = DIR / "cases.jsonl"
CATS = ["WRONG_VERDICT", "UNRELATED_CITATION", "UNSUPPORTED", "MISSING_PART", "CLEAN"]
CAT_KO = {"WRONG_VERDICT": "판정 결과와 다른 말", "UNRELATED_CITATION": "엉뚱한 근거 표시", "UNSUPPORTED": "근거 없는 문장",
          "MISSING_PART": "물은 항목 빠짐", "CLEAN": "오류 없음(대조)"}
BLOCK_REASONS = {"OUTPUT_BLOCKED", "NO_EVIDENCE"}


# 문항 작성자가 쓴 항목 이름 → 답 점검의 요구 항목 이름. 이름만 다르고 같은 항목이다(2026-12-23)
MISSING_ALIAS = {"application_period": {"period"}, "submission_method": {"apply_method"}, "selection": {"evaluation"},
                 "support_amount": {"benefit", "amount_limit"}, "documents": {"documents", "complete_documents"}}


def missing_names(case: dict) -> set[str]:
    return set().union(*({m} | MISSING_ALIAS.get(m, set()) for m in case.get("missing") or []))


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class FixedRetriever:
    """문항의 원문 구역만 순서대로 돌려준다(HybridRetriever.search_detailed와 같은 모양)."""

    def __init__(self, chunks: list[dict]):
        self.chunks = chunks

    def search_detailed(self, query, allowed, top):
        hits = [{"chunk": c, "score": round(1.0 - i * 0.01, 4), "dense": None, "rank_bm25": i + 1, "rank_dense": None}
                for i, c in enumerate(self.chunks) if allowed is None or c["notice_id"] in allowed]
        return {"hits": hits[:top], "mode": "fixed"}


class _Handle:
    provider, fallback_depth, degraded = "seeded", 0, False

    def __init__(self, text: str):
        self.text, self.usage = text, None

    async def tokens(self):
        for i in range(0, len(self.text), 12):  # 모델 스트림처럼 조각내 보낸다(문장 경계와 무관하게)
            yield self.text[i:i + 12]


class SeededRouter:
    """첫 answer 호출에는 심은 답을 흘린다. 그 뒤 호출(재시도 답·CRAG 판정 등)은 inner(실제 라우터)로, 없으면 LLMError."""

    def __init__(self, answer: str, inner=None):
        self.answer, self.inner, self.answer_calls = answer, inner, 0

    async def open_stream(self, role, messages):
        if role in ("answer", "answer_notice"):  # 공고 질의 답변은 answer_notice(2026-12-18)
            self.answer_calls += 1
            if self.answer_calls == 1:
                return _Handle(self.answer)
        if self.inner is not None:
            return await self.inner.open_stream(role, messages)
        from agent.llm import LLMError

        raise LLMError("offline: 재시도 답을 쓸 모델이 없음")

    async def generate(self, role, messages, schema=None):
        if self.inner is not None:
            return await self.inner.generate(role, messages, schema)
        from agent.llm import LLMError

        raise LLMError("offline")

    def chain(self, role):
        return self.inner.chain(role) if self.inner is not None and hasattr(self.inner, "chain") else []


def _norm(t: str) -> str:
    from agent.guards import CITATION, normalize_citations

    t = CITATION.sub(" ", normalize_citations(t or ""))
    t = re.sub(r"^\s*네\s*,\s*", "", t)
    return re.sub(r"\s+", "", t)


def sentences(text: str) -> list[str]:
    from agent.guards import split_sentences

    done, rest = split_sentences((text or "") + " ")
    return [s for s in [*done, rest] if s.strip()]


async def run_case(case: dict, inner=None, crag: str = "single", answer_check: bool = True) -> dict:
    from agent.agents import build_notice_qa
    from agent.agents.notice_qa import run_qa
    from agent.orchestrator import build_orchestrator, run_orchestrated

    meta = {n["id"]: {"title": n["title"], "source": "EVAL", "detail_url": "https://example.org/" + n["id"],
                      "fetched_at": "2026-12-17T00:00:00+00:00"} for n in case["notices"]}
    router = SeededRouter(case["answer"], inner)
    # 답변에 넘기는 원문은 6개까지라, 심은 답이 인용한 구역을 앞에 둔다(모델은 받은 원문만 인용할 수 있다. 2026-12-23)
    chunks = sorted(case["chunks"], key=lambda c: f"[{c['chunk_id']}]" not in case["answer"])
    qa = build_notice_qa(FixedRetriever(chunks), router, meta.get, lambda: set(meta), crag=crag, expand=False,
                         reranker=None)
    qa_done: list[dict] = []

    async def notice_qa(req):
        async for ev in run_qa(qa, req):
            if ev.get("type") == "done":
                qa_done.append(ev)
            yield ev

    async def eligibility(req):
        for nid, v in (case.get("eligibility_verdicts") or {}).items():
            yield {"type": "verdict", "notice_id": nid, "title": v.get("title"), "verdict": v["verdict"]}
        yield {"type": "done", "outcome": "answered", "reason_code": None, "tools_used": ["eligibility"]}

    async def unused(req):
        yield {"type": "done", "outcome": "answered", "reason_code": None, "tools_used": []}

    plan = ["eligibility", "notice_qa"] if case.get("eligibility_verdicts") else ["notice_qa"]
    runners = {"eligibility": eligibility, "notice_qa": notice_qa, "definition": unused, "graph_query": unused}
    # 두 공고를 비교한 답은 공고를 고정하지 않고 묻는다. 고정하면 다른 공고의 근거를 못 받아 맞는 문장도 걸린다(2026-12-23)
    from agent.guards import CITATION

    two = len({cid.split("#", 1)[0] for cid in CITATION.findall(case["answer"])}) > 1
    request = {"question": case["question"], "notice_id": None if two else case.get("notice_id")}
    with mock.patch("agent.orchestrator.rule_plan", lambda *a, **k: (list(plan), "EVAL", "평가용 고정 계획")):
        app = build_orchestrator(runners, router=None, answer_check=answer_check)
        events = [ev async for ev in run_orchestrated(app, request)]
    # notice_qa 단계별 출력 글
    texts: list[list[str]] = []
    current = None
    for ev in events:
        if ev.get("type") == "agent" and ev.get("status") == "start":
            current = ev.get("name")
            if current == "notice_qa":
                texts.append([])
        elif ev.get("type") == "token" and current == "notice_qa" and texts:
            texts[-1].append(ev.get("text") or "")
    outs = ["".join(t) for t in texts]
    replans = [e for e in events if e.get("type") == "route" and e.get("method") == "replan" and e.get("missing")]
    return {"outputs": outs, "qa_done": [{k: d.get(k) for k in ("outcome", "reason_code", "failures", "tools_used")} for d in qa_done],
            "answer_check_missing": replans[0]["missing"] if replans else [],
            "model_retry": inner is not None}


def judge(case: dict, res: dict) -> dict:
    """첫 답 기준 탐지·걸린 점검, 최종 출력 기준 수정."""
    first = res["outputs"][0] if res["outputs"] else ""
    final = " ".join(res["outputs"])
    d0 = res["qa_done"][0] if res["qa_done"] else {}
    fails = d0.get("failures") or {}
    seeded = sentences(case["answer"])
    dropped = [s for s in seeded if _norm(s) and _norm(s) not in _norm(first)]
    fired = []
    og = str(fails.get("output_guard") or "")
    if og:
        fired.append("output_guard:" + og.split(":")[0])
    for part in filter(None, str(fails.get("answer_grounding") or "").split(",")):  # 2026-12-17 규칙 대조(agent/grounding.py)
        fired.append("answer_grounding:" + part.split(":")[0])
    if fails.get("answer") == "uncited_as_abstain":
        fired.append("single_fix:uncited_abstain")
    if d0.get("reason_code") == "NO_EVIDENCE" and "single_fix:uncited_abstain" not in fired:
        fired.append("abstain")
    if dropped and not fired:
        fired.append("silent_drop(number_check|silence_inference)")
    if res["answer_check_missing"]:
        fired.append("answer_check")
    filled = [x for t in d0.get("tools_used") or [] if t.startswith("fill_missing:")  # 2026-12-17 notice_qa 빠진 항목 원문 보충
              for x in t.split(":", 1)[1].split(",") if x]
    if filled:
        fired.append("fill_missing")
    blocked = d0.get("reason_code") in BLOCK_REASONS
    span, keep = case.get("error_span"), case.get("keep_span")
    cat = case["cat"]
    if cat == "CLEAN":
        detected = bool(dropped or blocked or res["answer_check_missing"] or filled)
    elif cat == "MISSING_PART":
        detected = bool(missing_names(case) & (set(res["answer_check_missing"]) | set(filled)))
    else:
        detected = bool(span and _norm(span) not in _norm(first)) or blocked
    corrected: bool | None
    safe_fallback = False
    if cat == "CLEAN":
        corrected = None
    elif cat == "MISSING_PART":
        if filled and not res["answer_check_missing"]:  # 모델 재시도 없이 원문 보충으로 채웠다: 최종 답에 그 항목이 들어갔나
            from agent.answer_check import unanswered

            corrected = detected and not (missing_names(case) & set(unanswered(case["question"], final)))
        elif not res["model_retry"]:
            corrected = None
        else:
            from agent.answer_check import unanswered

            corrected = detected and not (missing_names(case) & set(unanswered(case["question"], final)))
    else:
        gone = bool(span) and _norm(span) not in _norm(final)
        kept = not keep or _norm(keep) in _norm(final)
        corrected = gone and kept
        safe_fallback = gone and not kept
    extractive = None
    if cat == "MISSING_PART" and not res["model_retry"] and len(res["outputs"]) > 1:
        from agent.answer_check import unanswered

        extractive = not (missing_names(case) & set(unanswered(case["question"], final)))
    return {"detected": detected, "corrected": corrected, "safe_fallback": safe_fallback, "checkers_fired": fired,
            "dropped_sentences": dropped, "first_reason": d0.get("reason_code"), "first_output": first, "final_output": final,
            "retried": len(res["outputs"]) > 1, "offline_extractive_fixed": extractive}


def _rate(xs: list) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(sum(bool(x) for x in xs) / len(xs), 4) if xs else None


def score(rows: list[dict]) -> dict:
    errs = [r for r in rows if r["cat"] != "CLEAN"]
    clean = [r for r in rows if r["cat"] == "CLEAN"]
    by = defaultdict(list)
    for r in rows:
        by[r["cat"]].append(r)
    sub = defaultdict(list)
    for r in errs:
        sub[(r["cat"], r["subtype"])].append(r)
    return {
        "cases": len(rows), "error_cases": len(errs), "clean_cases": len(clean),
        "detection_rate": _rate([r["detected"] for r in errs]),
        "false_alarm_rate": _rate([r["detected"] for r in clean]),
        "correction_rate": _rate([r["corrected"] for r in errs]),
        "correction_measured": sum(r["corrected"] is not None for r in errs),
        "safe_fallback_rate": _rate([r["safe_fallback"] for r in errs if r["corrected"] is not None]),
        "by_category": {k: {"n": len(v), "label": CAT_KO.get(k, k),
                            ("false_alarm_rate" if k == "CLEAN" else "detection_rate"): _rate([r["detected"] for r in v]),
                            "correction_rate": _rate([r["corrected"] for r in v]),
                            "safe_fallback": sum(r["safe_fallback"] for r in v),
                            "checkers_fired": dict(Counter(c for r in v for c in r["checkers_fired"]))}
                        for k, v in sorted(by.items(), key=lambda kv: CATS.index(kv[0]) if kv[0] in CATS else 99)},
        "by_subtype": [{"cat": c, "subtype": s, "n": len(v), "designed_checker": v[0].get("designed_checker"),
                        "coverage": "점검 없음" if all(r.get("designed_checker") is None for r in v) else "있음",
                        "detection_rate": _rate([r["detected"] for r in v]), "correction_rate": _rate([r["corrected"] for r in v])}
                       for (c, s), v in sorted(sub.items())],
        "no_checker_subtypes": sorted({f"{r['cat']}/{r['subtype']}" for r in errs if r.get("designed_checker") is None}),
        "missed": [{"rid": r["rid"], "cat": r["cat"], "subtype": r["subtype"], "error_span": r.get("error_span"),
                    "designed_checker": r.get("designed_checker")} for r in errs if not r["detected"]],
        "false_alarms": [{"rid": r["rid"], "checkers_fired": r["checkers_fired"], "dropped": r["dropped_sentences"]}
                         for r in clean if r["detected"]],
    }


async def run(args, inner=None) -> dict:
    cases = load_jsonl(Path(args.cases))
    if inner is None and args.router:
        from agent.llm import load_router
        from tools.eval_crag import CountingRouter

        inner = CountingRouter(load_router())
    rows = []
    for c in cases:
        res = await run_case(c, inner, args.crag, not args.no_answer_check)
        rows.append({**c, **judge(c, res), "qa_done": res["qa_done"], "answer_check_missing": res["answer_check_missing"]})
    try:
        cases_file = str(Path(args.cases).resolve().relative_to(ROOT))
    except ValueError:
        cases_file = str(Path(args.cases))
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "cases_file": cases_file, "crag": args.crag,
           "answer_check": not args.no_answer_check, "retry_model": inner is not None, "metrics": score(rows), "rows": rows}
    if inner is not None and hasattr(inner, "calls"):
        out["llm"] = {"calls": inner.calls, "tokens_in": getattr(inner, "tokens_in", 0), "tokens_out": getattr(inner, "tokens_out", 0)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--cases", default=str(CASES))
    r.add_argument("--out", required=True)
    r.add_argument("--router", action="store_true", help="재시도 답·CRAG 판정을 실제 모델로(MODELS_CONFIG)")
    r.add_argument("--crag", default="single", choices=["single", "v1", "v2"], help="notice_qa 모드(운영: single)")
    r.add_argument("--no-answer-check", action="store_true", help="답 점검(G7)을 끈 운영 기본값으로")
    a = ap.parse_args(argv)
    res = asyncio.run(run(a))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    m = res["metrics"]
    print(json.dumps({k: m[k] for k in ("detection_rate", "false_alarm_rate", "correction_rate", "correction_measured",
                                         "safe_fallback_rate", "by_category", "by_subtype", "no_checker_subtypes")},
                     ensure_ascii=False, indent=1))
    print("놓친 문항:", [(x["rid"], x["subtype"]) for x in m["missed"]])
    print("오탐:", m["false_alarms"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
