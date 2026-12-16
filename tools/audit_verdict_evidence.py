"""판정 근거 정합성 점검(2026-12-16, 강사 12-16 가이드 ⑥ '판정 결과와 원문 근거의 정합성 검증'). GPU·모델 호출 없음.

세 가지를 본다.
  A. 구조화 조건: 조건 값이 근거 원문(evidence의 '필드=원문')에서 다시 읽은 값과 같은가.
     - 지역: 원문 지역명이 가리키는 개념과 조건 개념이 같은가, 원문에 지역이 여럿인데 조건은 하나만 쓰는가
     - 업력·나이·신청 대상: 근거 원문을 같은 파서로 다시 읽으면 조건 값과 같은가
  B. 검수 본문 조건(gold_bridge): 근거 문장이 공고 원문(API 본문 칸)에 실제로 있는가
  C. 판정 결과: 판정 결과의 조건마다 근거가 붙어 있고, '불가'에는 근거 있는 hard 불충족이 있고, 본문 미검수 공고는 '가능'이 아닌가

사용: python tools/audit_verdict_evidence.py [--out data/eval/verdict_evidence_audit.json] [--examples 20]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.graphrag.cleaned import load_cleaned, raw_rows  # noqa: E402
from tools.graphrag.evaluator import (Profile, evaluate_notice, parse_age_options,  # noqa: E402
                                      parse_applicant_options, parse_business_age_options)

SPLIT = re.compile(r"[,·/\s]+")
TEXT_FIELDS = ("eligibility_text", "body_text", "support_text", "evaluation_text", "apply_method_text", "title")
PROFILES = {
    "빈 프로필": {},
    "서울 법인 3년": {"region": "REGION:1100000000", "business_age_years": 3, "pre_founder": False, "applicant_type": "일반기업"},
    "예비창업자 부산": {"region": "REGION:2600000000", "pre_founder": True, "applicant_type": "일반인"},
    "경기 12년": {"region": "REGION:4100000000", "business_age_years": 12, "pre_founder": False, "applicant_type": "일반기업"},
}


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _raw_value(evidence: str) -> str:
    return evidence.split("=", 1)[1] if "=" in evidence else ""


def check_region(cond: dict, rg) -> tuple[str, str]:
    raw = _raw_value(cond.get("evidence", "")).strip()
    tokens = [t for t in SPLIT.split(raw) if t]
    cid = cond["value"].get("concept_id")
    if raw in ("전국", ""):
        return ("전국" if raw else "원문 없음"), raw
    if len(tokens) > 1 and all(rg.resolve_abbr(t) for t in tokens):
        return "원문 지역 여럿·조건은 하나", raw
    want = rg.resolve_abbr(raw) or next(iter(rg.find_by_name(raw)), None)
    if want is None:
        return "원문 지역 해석 불가", raw
    if want == cid:
        return "일치", raw
    if cid in rg.ancestors(want) or want in rg.ancestors(cid):
        return "상하위 지역", raw
    return "불일치", raw


def check_parsed(cond: dict) -> str:
    raw = _raw_value(cond.get("evidence", ""))
    a = cond["attribute"]
    if a == "business_age":
        again = parse_business_age_options(raw)
    elif a == "founder_age":
        again = {"ranges": parse_age_options(raw)}
    elif a == "applicant_type":
        again = {"options": parse_applicant_options(raw)}
    else:
        return "대상 아님"
    return "일치" if json.loads(json.dumps(again)) == json.loads(json.dumps(cond["value"])) else "불일치"


def audit(examples: int = 20) -> dict:
    data = load_cleaned()
    rg = data["rg"]
    notices = list(data["notices"].values()) if isinstance(data["notices"], dict) else data["notices"]
    raw = {r["notice_id"]: r for r in raw_rows()}
    out: dict = {"cleaned_dir": str(data.get("cleaned_dir")), "notices": len(notices)}

    # A. 구조화 조건
    a_count: Counter = Counter()
    a_examples: list[dict] = []
    for n in notices:
        for c in n["conditions"]:
            status = check_region(c, rg)[0] if c["attribute"] == "region" else check_parsed(c)
            a_count[(c["attribute"], status)] += 1
            if status in ("불일치", "원문 지역 여럿·조건은 하나", "원문 지역 해석 불가") and len(a_examples) < examples:
                a_examples.append({"notice_id": n["notice_id"], "attribute": c["attribute"], "status": status,
                                   "evidence": c.get("evidence"), "value": c["value"]})
    out["A_structured"] = {"counts": {f"{k[0]}|{k[1]}": v for k, v in sorted(a_count.items())}, "examples": a_examples}

    # B. 검수 본문 조건
    try:
        import tools.graphrag.gold_bridge as gb
        gold = {**gb.load(gb.SERVICE_ROOT, ("service",)), **gb.load(gb.GOLD_ROOT)}  # load_all과 같은 순서, 경로는 실행 때 값
    except Exception as e:  # 정답 파일이 없는 환경
        gold, out["B_error"] = {}, f"{type(e).__name__}: {e}"
    b_count: Counter = Counter()
    b_examples: list[dict] = []
    for nid, g in gold.items():
        r = raw.get(nid)
        text = _squash(" ".join(str(r.get(f) or "") for f in TEXT_FIELDS)) if r else ""
        for req in g.get("requirements", []):
            for c in req["conditions"]:
                ev = _squash(c.get("evidence", ""))
                if not r:
                    status = "공고 원문 없음(수집 범위 밖)"
                elif not ev:
                    status = "근거 문장 없음"
                elif ev in text:
                    status = "원문에 있음"
                else:
                    status = "API 본문에 없음(첨부 근거일 수 있음)"
                b_count[status] += 1
                if status.startswith(("근거 문장 없음", "API")) and len(b_examples) < examples:
                    b_examples.append({"notice_id": nid, "cond_id": c["cond_id"], "status": status, "evidence": c.get("evidence", "")[:120]})
    out["B_gold"] = {"notices": len(gold), "counts": dict(b_count), "examples": b_examples}

    # C. 판정 결과
    c_count: Counter = Counter()
    c_examples: list[dict] = []
    for pname, p in PROFILES.items():
        prof = Profile(**p)
        for n in notices:
            if not n.get("is_open"):
                continue
            src = {c["cond_id"]: c for c in n["conditions"]}
            res = evaluate_notice(n, prof, rg)
            conds = [asdict(x) for x in res["conditions"]]
            c_count[(pname, res["verdict"])] += 1
            problems = []
            for x in conds:
                if not x.get("evidence"):
                    problems.append(f"근거 빈 조건 {x['cond_id']}")
                elif x["cond_id"] in src and x["evidence"] != src[x["cond_id"]].get("evidence"):
                    problems.append(f"근거가 원래 조건과 다름 {x['cond_id']}")
            if res["verdict"] == "NOT_ELIGIBLE" and not any(x["status"] == "UNSATISFIED" and x["strength"] == "hard" and x.get("evidence") for x in conds):
                problems.append("불가인데 근거 있는 hard 불충족 없음")
            if res["verdict"] == "ELIGIBLE" and n.get("text_requirements") != "reviewed":
                problems.append("본문 미검수인데 가능")
            for pr in problems:
                c_count[("문제", pr.split(" C")[0].split(" B")[0])] += 1
                if len(c_examples) < examples:
                    c_examples.append({"profile": pname, "notice_id": n["notice_id"], "verdict": res["verdict"], "problem": pr})
    out["C_verdicts"] = {"profiles": list(PROFILES), "counts": {f"{k[0]}|{k[1]}": v for k, v in sorted(c_count.items())},
                         "examples": c_examples}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/eval/verdict_evidence_audit.json")
    ap.add_argument("--examples", type=int, default=20)
    ap.add_argument("--data-root", help="data/가 있는 저장소 경로(작업 트리에서 본 저장소 데이터를 읽을 때)")
    a = ap.parse_args()
    if a.data_root:
        import tools.graphrag.cleaned as cl
        import tools.graphrag.gold_bridge as gb
        root = Path(a.data_root)
        cl.CLEANED, cl.ARCHIVE = root / "data" / "cleaned", root / "data" / "archive" / "closed"
        gb.GOLD_ROOT = root / gb.GOLD_ROOT.relative_to(Path(__file__).resolve().parents[1])
        gb.SERVICE_ROOT = root / "data" / "reviews" / "requirements"
    res = audit(a.examples)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v.get("counts") if isinstance(v, dict) else v for k, v in res.items()}, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
