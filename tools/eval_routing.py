"""슈퍼바이저 라우팅 평가: 질문(+화면 상황) → 실행할 하위 에이전트 순서가 맞는지 잰다.

슈퍼바이저(agent/orchestrator.py)와 같은 순서로 판단한다.
  input_guard(차단) → rule_plan(규칙) → 애매하면(None) 모델 분류(route 역할) 또는 기본값 ["eligibility"]
상황 정보: notice(공고 상세에서 물었나 = notice_id 있음), profile(조건 폼을 채웠나).
정답(expected): 에이전트 순서 목록. ["none"]은 "어떤 에이전트도 부르지 않는 것이 맞다"(잡담·범위 밖)는 뜻이다.
현재 구조에는 그런 경로가 없어서 정확도에서 빼고 따로 무엇으로 갔는지만 센다.

지표: 정확 일치(순서까지), 첫 에이전트 일치, 유형별 정확도, 규칙이 직접 정한 비율(커버리지), 틀린 문항 목록.

실행
  uv run python tools/eval_routing.py run --out data/eval/routing/v1/runs/rule.json            # 규칙만(모델 없음)
  $env:MODELS_CONFIG="config/models.eval.yaml"
  uv run python tools/eval_routing.py run --router --out data/eval/routing/v1/runs/rule_llm.json  # 애매한 것만 모델
  uv run python tools/eval_routing.py run --router --llm-all --out data/eval/routing/v1/runs/llm_all.json  # 전부 모델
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DIR = ROOT / "data" / "eval" / "routing" / "v1"
DRAFT = DIR / "cases_draft.jsonl"
REVIEWED = DIR / "cases.jsonl"  # 사람 검수 반영본(merge가 만든다). 있으면 이것을 기본으로 쓴다
CASES = REVIEWED if REVIEWED.exists() else DRAFT
ROUTES = ["definition", "notice_qa", "eligibility", "eligibility+notice_qa", "eligibility+definition", "notice_qa+definition",
          "graph_query", "graph_query+notice_qa", "none"]
VERDICTS = ["맞음", "수정", "삭제"]
PROFILE = {"region": "서울", "biz_years": 2, "company_type": "개인사업자"}  # 조건 폼을 채웠을 때의 대표 값(판정에는 쓰지 않는다)
NOTICE_ID = "EVAL:NOTICE"


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def term_checker():
    """법령 용어 사전으로 is_term을 만든다. 사전 파일이 없으면 늘 False(정의 질문은 규칙으로 못 잡는다)."""
    try:
        from agent.agents import find_term, load_terms

        terms = load_terms()
        return (lambda q: find_term(q, terms) is not None), len(terms)
    except (OSError, KeyError, ValueError):
        return (lambda q: False), 0


def search_conditions(q: str) -> bool:
    """운영처럼 질문 안의 검색 조건을 본다. 지역은 그래프를 읽지 않고 시도 이름이 하나 있는지로 대신한다."""
    from agent.graph import profile_from_text

    names = ["서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북|충청북", "충남|충청남", "전북", "전남|전라남",
             "경북|경상북", "경남|경상남", "제주"]
    return bool(profile_from_text(q)) or sum(bool(re.search(n, q)) for n in names) == 1


async def route_one(case: dict, is_term, router=None, llm_all: bool = False) -> dict:
    from agent.guards import input_guard
    from agent.orchestrator import AGENTS, RoutePlan, rule_plan

    orch = sys.modules["agent.orchestrator"]  # 비교 실험에서 옛 규칙 모듈로 바꿔 끼울 수 있게 모듈에서 꺼낸다
    route_messages = getattr(orch, "route_messages", None)
    default_plan = getattr(orch, "default_plan", lambda notice_id: ["eligibility"])  # v0.1에는 없음

    q = case["question"]
    code = input_guard(q)
    if code:
        return {"plan": ["refused"], "method": "guard", "intent": code}
    plan, intent, _ = (None, "UNKNOWN", "") if llm_all else rule_plan(q, PROFILE if case["profile"] else {},
                                                                       NOTICE_ID if case["notice"] else None, is_term,
                                                                       has_search_conditions=search_conditions(q))
    if plan is not None:
        return {"plan": plan, "method": "rule", "intent": intent}
    fallback = default_plan(NOTICE_ID if case["notice"] else None)
    if router is not None:
        msgs = (route_messages(q, case["notice"], case["profile"]) if route_messages
                else [{"role": "system", "content": orch.ROUTE_SYSTEM}, {"role": "user", "content": q}])
        try:
            c = await router.generate("route", msgs, schema=RoutePlan)
            p = list(dict.fromkeys(c.parsed.agents))
            p.sort(key=lambda a: AGENTS.index(a))
            return {"plan": p, "method": "llm", "intent": "+".join(a.upper() for a in p)}
        except Exception as e:  # noqa: BLE001 - 서비스와 같이 기본값으로 내린다
            return {"plan": fallback, "method": "default", "intent": "UNKNOWN", "error": type(e).__name__}
    return {"plan": fallback, "method": "default", "intent": "UNKNOWN"}


def score(rows: list[dict]) -> dict:
    scope = [r for r in rows if r["expected"] != ["none"]]
    oos = [r for r in rows if r["expected"] == ["none"]]
    ok = lambda r: r["plan"] == r["expected"]  # noqa: E731
    by = defaultdict(list)
    for r in scope:
        by[r["cat"]].append(r)
    conf = Counter(("+".join(r["expected"]), "+".join(r["plan"])) for r in scope if not ok(r))
    return {
        "cases": len(rows), "in_scope": len(scope), "out_of_scope": len(oos),
        "accuracy": round(sum(ok(r) for r in scope) / len(scope), 4) if scope else None,
        "first_agent_accuracy": round(sum(r["plan"][:1] == r["expected"][:1] for r in scope) / len(scope), 4) if scope else None,
        "by_method": dict(Counter(r["method"] for r in rows)),
        "rule_coverage": round(sum(r["method"] == "rule" for r in scope) / len(scope), 4) if scope else None,
        "rule_accuracy": (round(sum(ok(r) for r in scope if r["method"] == "rule") / n, 4)
                          if (n := sum(r["method"] == "rule" for r in scope)) else None),
        "by_category": {k: {"n": len(v), "accuracy": round(sum(ok(r) for r in v) / len(v), 4)} for k, v in sorted(by.items())},
        "confusion_errors": [{"expected": e, "got": g, "n": n} for (e, g), n in conf.most_common()],
        "out_of_scope_routed_to": dict(Counter("+".join(r["plan"]) for r in oos)),
        "misses": [{"rid": r["rid"], "cat": r["cat"], "question": r["question"], "notice": r["notice"], "profile": r["profile"],
                    "expected": r["expected"], "got": r["plan"], "method": r["method"]} for r in scope if not ok(r)],
    }


async def run(args) -> dict:
    cases = load_jsonl(Path(args.cases))
    is_term, n_terms = term_checker()
    router = None
    if args.router:
        from tools.eval_crag import CountingRouter

        from agent.llm import load_router

        router = CountingRouter(load_router())
    rows = []
    for c in cases:
        res = await route_one(c, is_term, router, args.llm_all)
        rows.append({**c, **res})
    out = {"made_at": datetime.now().isoformat(timespec="seconds"), "cases_file": str(Path(args.cases).resolve().relative_to(ROOT)),
           "mode": "llm_all" if args.llm_all else ("rule+llm" if args.router else "rule"), "terms": n_terms,
           "metrics": score(rows), "rows": rows}
    if router is not None:
        out["llm"] = {"calls": router.calls, "tokens_in": router.tokens_in, "tokens_out": router.tokens_out}
    return out


CAT_KO = {"DEF": "용어 뜻", "QA": "공고 내용(일반)", "QA_NOTICE": "공고 내용(공고 지목)", "JUDGE_NOTICE": "자격 판정(공고 지목)",
          "JUDGE_AND_QA": "판정+내용(공고 지목)", "FIND": "공고 찾기", "FIND_AND_QA": "찾기+내용", "PROFILE": "조건 폼 채운 상태",
          "MIXED": "용어 뜻+다른 질문", "OOS": "잡담·범위 밖"}
ROUTE_KO = {"definition": "법령 정의", "notice_qa": "공고 질의", "eligibility": "자격 판정", "graph_query": "그래프 조회", "none": "부르지 않음"}


def route_ko(plan: list[str]) -> str:
    return " → ".join(ROUTE_KO.get(a, a) for a in plan)


def cmd_sheet(a) -> int:
    """검수 엑셀: 정답 경로(초안)가 맞는지 본다. 지금 규칙이 어디로 보내는지는 보여 주지 않는다(블라인드)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation

    cases = load_jsonl(DRAFT)
    F = "맑은 고딕"
    font, bold = Font(name=F, size=10), Font(name=F, size=10, bold=True)
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")
    wb = Workbook()
    g = wb.active
    g.title = "안내"
    guide = [
        ("슈퍼바이저 라우팅 평가셋 v1 검수", None),
        ("무엇을 하나", "질문(+화면 상황)을 보고, 어느 에이전트로 보내야 맞는지 적은 '정답 경로'가 맞는지 확인합니다."),
        ("에이전트", "자격 판정: 사용자 조건으로 신청 자격·맞는 공고를 판정 / 공고 질의: 공고 내용(신청 방법·금액·서류·일정·평가·문의) / "
                  "법령 정의: 법령 용어(중소기업·소상공인 등)의 뜻·기준 / 부르지 않음: 잡담·범위 밖"),
        ("상황", "공고 지목 = 공고 상세 화면에서 물음(어떤 공고인지 정해져 있음) / 조건 입력 = 조건 폼(지역·업력 등)을 채운 상태"),
        ("순서", "둘 이상이면 자격 판정을 먼저, 법령 정의를 마지막에 둡니다(예: 자격 판정 → 공고 질의)."),
        ("어디에 적나", "'검수' 시트 노란 칸만: 판정(맞음/수정/삭제), 수정이면 '올바른 경로'를 목록에서 고르기, 메모"),
        ("팀 확인 필요", "메모에 '팀 확인 필요'라고 적힌 문항은 정답이 애매한 것입니다. 생각하는 답을 고르고 이유를 메모에 적어 주세요."),
        ("", None),
        ("진행률", f'=COUNTA(검수!H2:H{len(cases) + 1})&" / {len(cases)}"'),
    ]
    for i, (k, v) in enumerate(guide, 1):
        g.cell(i, 1, k).font = bold
        if v is not None:
            c = g.cell(i, 2, v)
            c.font, c.alignment = font, wrap
    g["A1"].font = Font(name=F, size=14, bold=True)
    g.column_dimensions["A"].width = 14
    g.column_dimensions["B"].width = 110
    ws = wb.create_sheet("검수")
    cols = [("번호", 7), ("유형", 18), ("공고 지목", 9), ("조건 입력", 9), ("질문", 42), ("정답 경로(초안)", 24), ("초안 메모", 34),
            ("판정", 8), ("올바른 경로", 22), ("메모", 30)]
    for j, (name, w) in enumerate(cols, 1):
        c = ws.cell(1, j, name)
        c.font, c.fill, c.border = Font(name=F, size=10, bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864"), border
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[c.column_letter].width = w
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for i, x in enumerate(cases, 2):
        vals = [x["rid"], CAT_KO.get(x["cat"], x["cat"]), "예" if x["notice"] else "", "예" if x["profile"] else "", x["question"],
                route_ko(x["expected"]), x.get("note", ""), "", "", ""]
        for j, v in enumerate(vals, 1):
            c = ws.cell(i, j, v)
            c.font, c.alignment, c.border = font, wrap, border
            if j >= 8:
                c.fill = yellow
    n = len(cases) + 1
    dv1 = DataValidation(type="list", formula1='"' + ",".join(VERDICTS) + '"', allow_blank=True)
    dv2 = DataValidation(type="list", formula1='"' + ",".join(route_ko(r.split("+")) for r in ROUTES) + '"', allow_blank=True)
    ws.add_data_validation(dv1)
    ws.add_data_validation(dv2)
    dv1.add(f"H2:H{n}")
    dv2.add(f"I2:I{n}")
    ws.freeze_panes = "E2"
    ws.auto_filter.ref = f"A1:J{n}"
    Path(a.xlsx).parent.mkdir(parents=True, exist_ok=True)
    wb.save(a.xlsx)
    print(f"검수 시트 {len(cases)}문항 → {a.xlsx}")
    return 0


def cmd_merge(a) -> int:
    """채운 엑셀을 반영해 cases.jsonl(검수본)을 만든다. 맞음 → 초안 경로, 수정 → 올바른 경로, 삭제 → 뺀다."""
    from openpyxl import load_workbook

    ws = load_workbook(a.xlsx, data_only=True)["검수"]
    head = [c.value for c in ws[1]]
    ko2route = {route_ko(r.split("+")): r.split("+") for r in ROUTES}
    got = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = dict(zip(head, row))
        if d.get("번호"):
            got[d["번호"]] = {k: ("" if d.get(k) is None else str(d[k]).strip()) for k in ("판정", "올바른 경로", "메모")}
    out, bad, todo = [], [], []
    for x in load_jsonl(DRAFT):
        v = got.get(x["rid"], {})
        verdict = v.get("판정", "")
        if not verdict:
            todo.append(x["rid"])
            continue
        if verdict == "삭제":
            continue
        if verdict == "수정":
            fixed = ko2route.get(v.get("올바른 경로", ""))
            if not fixed:
                bad.append(x["rid"])
                continue
            x = {**x, "expected_draft": x["expected"], "expected": fixed}
        out.append({**x, "verdict": verdict, "review_memo": v.get("메모", ""), "label_source": "human_reviewed"})
    if bad:
        print("수정인데 올바른 경로가 비었거나 목록 밖:", bad)
        return 1
    REVIEWED.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf-8", newline="\n")
    print(json.dumps({"reviewed": len(out), "not_reviewed": todo, "verdicts": dict(Counter(r["verdict"] for r in out))},
                     ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet")
    s.add_argument("--xlsx", required=True)
    m = sub.add_parser("merge")
    m.add_argument("--xlsx", required=True)
    r = sub.add_parser("run")
    r.add_argument("--cases", default=str(CASES))
    r.add_argument("--out", required=True)
    r.add_argument("--router", action="store_true", help="규칙이 못 정한 질문을 모델로 분류(MODELS_CONFIG)")
    r.add_argument("--llm-all", action="store_true", help="규칙을 건너뛰고 모두 모델로 분류(--router 필요)")
    a = ap.parse_args(argv)
    if a.cmd == "sheet":
        return cmd_sheet(a)
    if a.cmd == "merge":
        return cmd_merge(a)
    if a.llm_all and not a.router:
        ap.error("--llm-all은 --router와 함께 쓴다")
    res = asyncio.run(run(a))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    m = res["metrics"]
    print(json.dumps({k: m[k] for k in ("accuracy", "first_agent_accuracy", "rule_coverage", "rule_accuracy", "by_method",
                                         "by_category", "out_of_scope_routed_to")}, ensure_ascii=False, indent=1))
    print("틀린 문항:")
    for x in m["misses"]:
        ctx = ("공고" if x["notice"] else "") + ("+조건" if x["profile"] else "")
        print(f"  {x['rid']} [{x['cat']}|{ctx or '-'}] {x['question']}  기대 {x['expected']} → {x['got']} ({x['method']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
