"""Planner(질의 분해) 평가: 복합 자격조건 질문 → 슈퍼바이저 계획(에이전트 순서)·조건 전달·범위 전달이 맞는지 잰다.

실제 슈퍼바이저 그래프(agent/orchestrator.py build_orchestrator)를 그대로 돌린다. 하위 에이전트만 기록용 가짜로 바꾼다.
- eligibility: 실제 자격 판정 그래프(agent/graph.py build_graph)에 가짜 판정 함수(judge)를 꽂는다. 판정 함수가 받은 프로필이
  "계획이 판정 단계까지 실어 나른 조건"이다(질문 문장 → profile_from_text·지역 사전, 폼 값 우선). 판정 결과는 고정
  (EVAL:A 가능 · EVAL:B 불가 · EVAL:C 확인 필요)이라 뒤 단계 범위의 정답은 [EVAL:A, EVAL:C]다.
- notice_qa·definition·graph_query: 받은 요청만 남기고 답한 척한다(graph_query는 공고 EVAL:G1·EVAL:G2를 찾았다고 돌려준다).
모델은 계획(route 역할, --router)과 입력 가드 2층에서만 쓴다. 하위 에이전트는 모델을 부르지 않는다.

정답(questions.jsonl 한 줄)
  expected: 에이전트 순서. conditions: [{field, value, text}] 계획이 실어 나를 조건(질문 안의 표현 text).
  scope: carry(판정 → 공고 질의 범위) | notice(공고 상세의 그 공고) | graph(그래프가 찾은 공고) | none(범위 넘김 없음)
  notice·profile: 라우팅 평가셋과 같은 상황 정보(공고 상세에서 물음·조건 폼을 채움).

지표
- 계획 정확 일치(순서까지): 처음 세운 계획(route 이벤트). 재계획 뒤 실제로 돈 에이전트는 rows에 따로 남긴다.
- 조건 전달 재현율: 문장 전달(조건 표현이 그 조건을 쓸 단계의 요청 질문에 남았나)과 구조화 전달(판정 함수가 받은
  프로필에 값이 들어갔나). 업종·기업 형태처럼 프로필 칸이 없는 조건은 구조화 전달 0으로 세고 "추출기 없음"으로 따로 보인다.
- 범위 전달 정확도: scope가 none이 아닌 문항에서 공고 질의가 받은 notice_ids가 기대 범위와 같은지.
- 유형별 정확도, 틀린 문항 목록.

실행
  uv run python tools/eval_planner.py run --out data/eval/planner/v1/runs/rule.json                 # 규칙만(모델 없음)
  $env:MODELS_CONFIG="config/models.eval_local.yaml"   # RunPod vLLM 9B만(.env의 VLLM_BASE_URL·VLLM_MODEL), OpenAI로 넘어가지 않음
  uv run python tools/eval_planner.py run --router --out data/eval/planner/v1/runs/rule_llm.json     # 애매한 것만 모델
  uv run python tools/eval_planner.py run --router --llm-all --out data/eval/planner/v1/runs/llm_all.json  # 전부 모델
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DIR = ROOT / "data" / "eval" / "planner" / "v1"
CASES = DIR / "questions.jsonl"
NOTICE_ID = "EVAL:NOTICE"
PROFILE = {"region": "서울", "biz_years": 2, "company_type": "개인사업자"}  # 라우팅 평가셋과 같은 대표 폼 값
JUDGED = [("EVAL:A", "ELIGIBLE"), ("EVAL:B", "NOT_ELIGIBLE"), ("EVAL:C", "NEEDS_CHECK")]
CARRY_EXPECTED = ["EVAL:A", "EVAL:C"]  # 불가가 아닌 판정 공고(CARRY_TOP 안)
GRAPH_IDS = ["EVAL:G1", "EVAL:G2"]
STRUCTURED = {"region", "business_age_years", "founder_age", "pre_founder", "employees", "revenue_krw"}  # 판정 프로필 칸이 있는 조건
# 기업 형태 중 판정 프로필 신청 대상 유형(applicant_type) 값으로 옮길 수 있는 것(12-17 추가, 팀 검토 전).
# 소상공인·중소기업·업종은 프로필 칸이 없어 계속 "추출기 없음"으로 센다.
COMPANY_TYPE_TO_APPLICANT = {"1인 창조기업": "1인 창조기업", "법인": "일반기업", "개인사업자": "일반기업"}
FIELD_KO = {"employees": "상시 근로자 수", "revenue_krw": "매출액", "region": "지역", "business_age_years": "업력", "founder_age": "대표자 나이", "pre_founder": "예비창업자",
            "industry": "업종", "company_type": "기업 형태", "other": "기타"}
CAT_KO = {"JUDGE_QA": "판정+내용(조건 여러 개)", "JUDGE": "판정만(조건 여러 개)", "NOTICE_JUDGE_QA": "공고 상세 판정+내용",
          "NOTICE_JUDGE": "공고 상세 판정", "GRAPH_QA": "관계 조회+내용", "JUDGE_DEF": "판정+용어 뜻", "PROFILE_QA": "조건 폼+판정+내용"}


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def region_lookup():
    """질문 문장 → 시도 개념 ID(서비스와 같은 함수). 지역 표를 못 읽으면 None(지역은 구조화 전달 0으로 센다)."""
    try:
        from api.services.eligibility import region_from_question

        region_from_question("서울")
        return region_from_question
    except Exception:  # noqa: BLE001 - 지역 표가 없는 환경에서도 나머지 지표는 잰다
        return None


def fake_judge(seen: list[dict]):
    def judge(profile: dict, question: str = "", top: int = 5, notice_id: str | None = None, include_closed: bool = False) -> dict:
        seen.append(dict(profile))
        rows = [(notice_id, "NEEDS_CHECK")] if notice_id else JUDGED
        results = [{"notice_id": nid, "title": nid, "verdict": v, "conditions": [], "reasons": [],
                    "detail_url": "https://example.org/" + nid, "fetched_at": "2026-12-17T00:00:00+00:00"} for nid, v in rows]
        return {"evaluated": len(results), "candidates": len(results), "counts": {}, "results": results}
    return judge


def recording_runner(name: str, calls: list[tuple[str, dict]]):
    async def run(req):
        calls.append((name, req))
        yield {"type": "token", "text": f"{name} 답"}
        done = {"type": "done", "outcome": "answered", "reason_code": None, "tools_used": [name]}
        if name == "graph_query":
            done["notice_ids"] = list(GRAPH_IDS)
        yield done
    return run


@contextmanager
def _llm_all(on: bool):
    if not on:
        yield
        return
    with mock.patch("agent.orchestrator.rule_plan", lambda *a, **k: (None, "UNKNOWN", "규칙 건너뜀(--llm-all)")):
        yield


async def plan_one(case: dict, is_term, region_fn, router=None, llm_all: bool = False) -> dict:
    from agent.graph import build_graph, run_events
    from agent.orchestrator import build_orchestrator, run_orchestrated

    calls: list[tuple[str, dict]] = []
    seen: list[dict] = []
    elig_graph = build_graph(fake_judge(seen), None, region_from_text=region_fn)

    async def eligibility(req):
        calls.append(("eligibility", req))
        async for ev in run_events(elig_graph, req):
            yield ev

    runners = {n: recording_runner(n, calls) for n in ("notice_qa", "definition", "graph_query")}
    runners["eligibility"] = eligibility
    request = {"question": case["question"], "profile": dict(PROFILE) if case.get("profile") else {},
               "notice_id": NOTICE_ID if case.get("notice") else None}
    with _llm_all(llm_all):
        app = build_orchestrator(runners, router=router, is_term=is_term, answer_check=False)
        events = [ev async for ev in run_orchestrated(app, request)]
    route = next((e for e in events if e.get("type") == "route"), {})
    done = next((e for e in reversed(events) if e.get("type") == "done"), {})
    return {"plan": route.get("plan") or (["refused"] if done.get("outcome") == "refused" else []),
            "method": route.get("method", "guard"), "intent": route.get("intent"),
            "agents_run": done.get("agents", []), "outcome": done.get("outcome"),
            "requests": [{"agent": n, "question": r.get("question"), "notice_ids": r.get("notice_ids"),
                          "notice_id": r.get("notice_id")} for n, r in calls],
            "judge_profile": seen[0] if seen else None,
            "asked": any(e.get("type") == "ask" for e in events)}


def _target(expected: list[str]) -> str | None:
    """조건을 받아야 하는 단계: 판정이 있으면 판정, 없고 그래프 조회가 있으면 그래프 조회."""
    return "eligibility" if "eligibility" in expected else ("graph_query" if "graph_query" in expected else None)


def condition_hits(case: dict, res: dict, region_fn) -> list[dict]:
    target = _target(case["expected"])
    req = next((r for r in res["requests"] if r["agent"] == target), None) if target else None
    prof = res.get("judge_profile") or {}
    out = []
    for c in case.get("conditions", []):
        text_ok = bool(req and c["text"] in (req.get("question") or ""))
        f, v = c["field"], c["value"]
        extractable = (f in STRUCTURED or (f == "company_type" and v in COMPANY_TYPE_TO_APPLICANT)) and target == "eligibility"
        if not extractable or not res.get("judge_profile"):
            struct_ok = False
        elif f == "company_type":
            got = prof.get("applicant_type")
            struct_ok = COMPANY_TYPE_TO_APPLICANT[v] in ([got] if isinstance(got, str) else (got or []))
        elif f == "region":
            want = region_fn(v) if region_fn else None
            struct_ok = want is not None and prof.get("region") == want
        elif f in ("business_age_years", "founder_age", "employees", "revenue_krw"):
            struct_ok = prof.get(f) is not None and float(prof[f]) == float(v)
        else:
            struct_ok = prof.get(f) is (bool(v))
        # 구조화 전달은 판정 단계에서만 센다(그래프 조회는 문장으로만 받는다)
        out.append({**c, "text_carried": text_ok, "structured_carried": struct_ok, "has_extractor": extractable})
    return out


def scope_ok(case: dict, res: dict) -> bool | None:
    want = {"carry": CARRY_EXPECTED, "notice": [NOTICE_ID], "graph": GRAPH_IDS}.get(case.get("scope", "none"))
    if want is None:
        return None
    qa = next((r for r in res["requests"] if r["agent"] == "notice_qa"), None)
    return bool(qa) and list(qa.get("notice_ids") or []) == want


def _rate(xs: list[bool]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


def score(rows: list[dict]) -> dict:
    ok = lambda r: r["plan"] == r["expected"]
    by = defaultdict(list)
    for r in rows:
        by[r["cat"]].append(r)
    conds = [c for r in rows for c in r["condition_hits"]]
    by_field = defaultdict(list)
    for c in conds:
        by_field[c["field"]].append(c)
    scoped = [r for r in rows if r["scope_ok"] is not None]
    by_scope = defaultdict(list)
    for r in scoped:
        by_scope[r["scope"]].append(r["scope_ok"])
    conf = Counter(("+".join(r["expected"]), "+".join(r["plan"])) for r in rows if not ok(r))
    return {
        "cases": len(rows),
        "plan_accuracy": _rate([ok(r) for r in rows]),
        "first_agent_accuracy": _rate([r["plan"][:1] == r["expected"][:1] for r in rows]),
        "by_method": dict(Counter(r["method"] for r in rows)),
        "condition_text_recall": _rate([c["text_carried"] for c in conds]),
        "condition_structured_recall": _rate([c["structured_carried"] for c in conds]),
        "condition_structured_recall_extractable": _rate([c["structured_carried"] for c in conds if c["has_extractor"]]),
        "conditions": len(conds),
        "conditions_by_field": {k: {"n": len(v), "text": _rate([c["text_carried"] for c in v]),
                                    "structured": _rate([c["structured_carried"] for c in v]),
                                    "extractor": k in STRUCTURED or k == "company_type",
                                    "structured_extractable": _rate([c["structured_carried"] for c in v if c["has_extractor"]])}
                                for k, v in sorted(by_field.items())},
        "scope_accuracy": _rate([r["scope_ok"] for r in scoped]),
        "scope_cases": len(scoped),
        "scope_by_kind": {k: {"n": len(v), "accuracy": _rate(v)} for k, v in sorted(by_scope.items())},
        "asked_instead": sum(r["asked"] for r in rows),
        "by_category": {k: {"n": len(v), "plan_accuracy": _rate([ok(r) for r in v]),
                            "scope_accuracy": _rate([r["scope_ok"] for r in v if r["scope_ok"] is not None])}
                        for k, v in sorted(by.items())},
        "confusion_errors": [{"expected": e, "got": g, "n": n} for (e, g), n in conf.most_common()],
        "plan_misses": [{"pid": r["pid"], "cat": r["cat"], "question": r["question"], "expected": r["expected"],
                         "got": r["plan"], "method": r["method"]} for r in rows if not ok(r)],
        "scope_misses": [{"pid": r["pid"], "scope": r["scope"], "got": next((q["notice_ids"] for q in r["requests"]
                                                                            if q["agent"] == "notice_qa"), None)}
                         for r in scoped if not r["scope_ok"]],
        "condition_misses": [{"pid": r["pid"], "field": c["field"], "text": c["text"], "text_carried": c["text_carried"]}
                             for r in rows for c in r["condition_hits"] if not c["structured_carried"] and c["has_extractor"]],
    }


async def run(args, router=None) -> dict:
    from tools.eval_routing import term_checker

    cases = load_jsonl(Path(args.cases))
    is_term, n_terms = term_checker()
    region_fn = region_lookup()
    if router is None and args.router:
        from agent.llm import load_router
        from tools.eval_crag import CountingRouter

        router = CountingRouter(load_router())
    rows = []
    for c in cases:
        res = await plan_one(c, is_term, region_fn, router, args.llm_all)
        rows.append({**c, **res, "condition_hits": condition_hits(c, res, region_fn), "scope_ok": scope_ok(c, res)})
    try:
        cases_file = str(Path(args.cases).resolve().relative_to(ROOT))
    except ValueError:
        cases_file = str(Path(args.cases))
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "cases_file": cases_file,
           "mode": "llm_all" if args.llm_all else ("rule+llm" if args.router else "rule"), "terms": n_terms,
           "region_table": region_fn is not None, "metrics": score(rows), "rows": rows}
    if router is not None and hasattr(router, "calls"):
        out["llm"] = {"calls": router.calls, "tokens_in": getattr(router, "tokens_in", 0), "tokens_out": getattr(router, "tokens_out", 0)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--cases", default=str(CASES))
    r.add_argument("--out", required=True)
    r.add_argument("--router", action="store_true", help="규칙이 못 정한 질문을 모델로 분류(MODELS_CONFIG)")
    r.add_argument("--llm-all", action="store_true", help="규칙을 건너뛰고 모두 모델로 분류(--router 필요)")
    a = ap.parse_args(argv)
    if a.llm_all and not a.router:
        ap.error("--llm-all은 --router와 함께 쓴다")
    res = asyncio.run(run(a))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    m = res["metrics"]
    print(json.dumps({k: m[k] for k in ("plan_accuracy", "first_agent_accuracy", "by_method", "condition_text_recall",
                                         "condition_structured_recall", "condition_structured_recall_extractable",
                                         "conditions_by_field", "scope_accuracy", "scope_by_kind", "by_category")},
                     ensure_ascii=False, indent=1))
    print("계획이 틀린 문항:")
    for x in m["plan_misses"]:
        print(f"  {x['pid']} [{x['cat']}] {x['question']}  기대 {x['expected']} → {x['got']} ({x['method']})")
    print("범위가 틀린 문항:", [(x["pid"], x["got"]) for x in m["scope_misses"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
