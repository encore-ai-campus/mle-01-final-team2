"""규칙 v4가 놓친 정답 조건을 원인별로 나누고, 다음에 규칙으로 잡을 만한 표현이 공고 풀에 얼마나 되풀이되는지 센다.

- 채점은 정책 1.2.0(정답 v1.2, `tools/evaluate_conditions_v12.py`). 묶음은 학습 24(규칙을 고르는 쪽)와 시험 6(참고)
- 놓친 조건 하나마다 묶음 하나:
    NEAR          같은 조건을 짝지었으나 근거·값·연산자가 다르다(관례·값 다듬기로 잡을 수 있다)
    LABEL_DOUBT   정답 쪽 표기가 의심스럽다(아래 LABEL_DOUBTS, 팀 검토 요청). 고치지 않고 기록만 한다
    STRUCTURED    수치·목록·지역 값이 있는 조건. 규칙 후보
    QUALITATIVE   연산자 없음이거나 서술형 값. LLM 몫
- 규칙 후보 표현(PATTERNS)은 공고 풀(개발 입력에서 시험 6·평가 20을 빼고 원문 중복 제거)에서 나온 공고 수를 센다.
  규칙 v4가 이미 같은 자리에 같은 필드를 낸 공고는 뺀 수(uncovered)도 센다. 이 수가 40건 이상이면 다음 규칙 후보로 본다
- 사용자 결정(2026-11-29, 팀 검토 전). 정답·평가기는 고치지 않는다

사용: python tools/condition_miss_analysis_v4.py [--no-write] -> data/eval/miss_analysis_v4_<날짜>.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_rules_v4 as r4  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402

V4_PREDICTIONS = r4.OUT / "development_conditions.jsonl"
MIN_POOL = 40
STRUCTURED_FIELDS = {"BUSINESS_AGE", "APPLICANT_AGE", "BUSINESS_LOCATION", "APPLICANT_ADDRESS", "BUSINESS_TYPE", "APPLICANT_TYPE",
                     "INDUSTRY", "REVENUE", "EMPLOYEE_COUNT", "FINANCIAL_STATUS", "CERTIFICATION", "BUSINESS_REGISTRATION",
                     "PARTICIPATION_HISTORY"}

# 놓친 조건에서 본 표현 → 공고 풀에서 센다. (필드, 정규식, 설명)
PATTERNS = {
    "AGE_STAR": ("BUSINESS_AGE", r"(?:창업|설립)\s*후\s*\d+\s*년\s*\*\s*(?:이내|미만|이하)", "창업 후 N년* 이내(별표 각주)"),
    "AGE_GAESI": ("BUSINESS_AGE", r"개시일\s*(?:로부터|부터)\s*\d+\s*년이?\s*(?:지나지\s*아니한|경과하지\s*않은|이내|미만)", "사업 개시일로부터 N년이 지나지 아니한"),
    "AGE_BARE": ("BUSINESS_AGE", r"(?<![가-힣\d])\d+\s*년\s*(?:미만|이내)\s*(?:의\s*)?(?:기업|창업기업|사업자)", "N년 미만 기업(창업 낱말 없음)"),
    "SIDO_E": ("BUSINESS_LOCATION", rf"(?<![가-힣])(?:{r4.SIDO_ALT})(?:시|도)?\s*에\s*(?:소재|주소|사업장|본사)", "시·도에 소재/주소(조사 '에'가 붙음)"),
    "LOCAL_NAE": ("BUSINESS_LOCATION", r"(?<![가-힣])(?:도내|시내|군내|관내)\s*(?:에\s*)?(?:소재|사업장|주소|거주)", "도내·관내 소재(기관 지역을 알아야 함)"),
    "SUDOGWON": ("BUSINESS_LOCATION", r"수도권", "수도권·비수도권"),
    "APPLICANT_LIST": ("APPLICANT_TYPE", r"(?<![가-힣])(?:대학생|대학원생|청년|중장년|공공기관|지방정부|민간기관|비영리법인)"
                       r"(?:[ \t]*(?:,|ㆍ|및|또는|·)[ \t]*(?:대학생|대학원생|청년|중장년|공공기관|지방정부|민간기관|비영리법인|협·단체))+",
                       "신청자 유형 나열"),
    "N_INDUSTRY": ("INDUSTRY", r"\d+\s*대\s*(?:전략|주력|신|핵심|미래)?\s*산업\s*\(", "N대 전략산업(…) 괄호 목록"),
    "LAB": ("CERTIFICATION", r"기업부설\s*연구소", "기업부설연구소(인정서)"),
    "DUP_EXCL": ("PARTICIPATION_HISTORY", r"중복\s*(?:입주|지원|수혜|참여|선정)[^\n]{0,6}?(?:불가|제외|금지)", "중복 입주·지원 불가"),
    "BIZREG_DONE": ("BUSINESS_REGISTRATION", r"사업자\s*등록이?\s*(?:완료|된|되어)", "사업자등록 완료"),
    "CREDIT": ("FINANCIAL_STATUS", r"신용\s*(?:평가)?\s*등급[^\n]{0,10}?[A-D]{1,3}[+-]?\s*['’]?\s*(?:등급)?\s*['’]?\s*이상", "신용등급 X 이상"),
    "REV_SHARE": ("REVENUE", r"매출[^\n]{0,15}비중\s*\d+\s*%\s*이상", "매출 중 X 비중 N% 이상"),
}

# 정답 표기가 의심스러운 조건(사람이 원문을 읽고 고름). 고치지 않고 팀 검토로 넘긴다. (공고, 근거 앞부분) → 이유
LABEL_DOUBTS = {
    ("BIZINFO:PBLN_000000000125094", "울산광역시 2026년"): "값에 긴 문장이 들어갔다. 지역 값은 울산광역시, 나머지(맞춤지원 대상 밀집지역)는 정성 요건으로 나누는 편이 맞아 보인다",
    ("KSTARTUP:178507", "최종선정 기업은 입주개시일"): "선정 뒤 주소 이전 의무다. 신청 자격의 소재지 조건으로 보기 어렵다",
    ("BIZINFO:PBLN_000000000128028", "기본의무"): "'기본의무' 한 낱말이 조건 하나다. 앞뒤 문장과 합쳐야 뜻이 선다",
    ("BIZINFO:PBLN_000000000126490", "지원 희망 국가 내"): "지식재산권 조건 하나를 조각(국가 일치·보유·유효)으로 나눴다. 조각의 근거만으로는 뜻이 서지 않는다",
    ("BIZINFO:PBLN_000000000126490", "보유한 기업"): "위와 같다(조각)",
    ("KSTARTUP:176387", "대상 산업"): "제목 줄('대상 산업')과 여러 줄 목록을 근거 하나로 잡았다. 은 라벨 원칙(제목 줄 빼기)과 다르다",
}


def pool_rows() -> list[dict]:
    v2 = r4.v2
    gold, _ = v12.load_gold()
    test = v12.split_ids("test6", gold)
    held = {r["notice_id"] for r in v2.load_jsonl(v2.SAMPLES) if r.get("split") != "DEVELOPMENT"} | test
    seen, out = set(), []
    for r in v2.load_jsonl(v2.INPUTS):
        k = "".join((r.get("raw_text") or "").split())
        if r["notice_id"] in held or not k or k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def pattern_counts(rows: list[dict]) -> dict[str, dict[str, int]]:
    """패턴마다 나온 공고 수와, 그중 규칙 v4가 그 자리(겹치는 근거)에 같은 필드를 내지 않은 공고 수."""
    import extract_condition_candidates as ec
    comp = {k: (f, re.compile(rx)) for k, (f, rx, _) in PATTERNS.items()}
    out = {k: {"pool_notices": 0, "uncovered_by_v4": 0} for k in PATTERNS}
    for r in rows:
        text = r.get("raw_text") or ""
        found = {k: list(rx.finditer(text)) for k, (_, rx) in comp.items()}
        if not any(found.values()):
            continue
        row = dict(r)
        row.setdefault("evidence", [])
        spans = [(p.get("field"), p["source"]["location"]["start_char"], p["source"]["location"]["end_char"])
                 for p in r4.extract(row, ec.extract_one(row))]
        for k, ms in found.items():
            if not ms:
                continue
            out[k]["pool_notices"] += 1
            f = comp[k][0]
            if any(not any(pf == f and s < m.end() and m.start() < e for pf, s, e in spans) for m in ms):
                out[k]["uncovered_by_v4"] += 1
    return out


def doubt(nid: str, raw: str) -> str | None:
    for (n, head), why in LABEL_DOUBTS.items():
        if n == nid and raw.startswith(head):
            return why
    return None


def bucket(cause: str, c: dict, nid: str) -> str:
    if doubt(nid, c["raw_text"]):
        return "LABEL_DOUBT"
    if cause not in ("NOT_FOUND", "FIELD_ELSEWHERE"):
        return "NEAR"
    v = c.get("value")
    structured = c.get("operator") is not None and (isinstance(v, (int, float, list, dict)) or v is True
                                                    or c.get("field") in {"BUSINESS_LOCATION", "APPLICANT_ADDRESS"})
    return "STRUCTURED" if structured and c.get("field") in STRUCTURED_FIELDS else "QUALITATIVE"


def misses(split: str, preds: list[dict]) -> list[dict]:
    gold, logic = v12.load_gold()
    ids = v12.split_ids(split, gold)
    g = [r for r in gold if r["notice_id"] in ids]
    lg = [r for r in logic if r["notice_id"] in ids]
    texts = {r["notice_id"]: r["source_text"] for r in g}
    p = v12.normalize_predictions([x for x in preds if x["notice_id"] in ids], texts)
    res = v12.ev.evaluate_records(g, lg, p, [])
    gc = {c["gold_condition_id"]: (r["notice_id"], c) for r in g for c in r["gold_conditions"]}
    pf: dict[str, set] = {}
    for x in p:
        pf.setdefault(x["notice_id"], set()).add(x.get("field"))
    comp = {k: (f, re.compile(rx)) for k, (f, rx, _) in PATTERNS.items()}
    out = []
    for n in res["notices"]:
        diff = {pair["gold_id"]: sorted(pair.get("differences") or []) for pair in n["pairs"] if pair["status"] != "EXACT_MATCH"}
        for gid in n["false_negative_ids"]:
            gid = gid if isinstance(gid, str) else gid.get("id") or gid.get("gold_condition_id")
            nid, c = gc[gid]
            cause = "+".join(diff[gid]) if gid in diff else ("FIELD_ELSEWHERE" if c["field"] in pf.get(nid, set()) else "NOT_FOUND")
            b = bucket(cause, c, nid)
            hits = [k for k, (f, rx) in comp.items() if f == c["field"] and rx.search(c["raw_text"])]
            out.append({"notice_id": nid, "gold_condition_id": gid, "condition_type": c["condition_type"], "field": c["field"],
                        "operator": c["operator"], "value": c["value"], "raw_text": c["raw_text"], "cause": cause, "bucket": b,
                        "patterns": hits, "doubt": doubt(nid, c["raw_text"])})
    return out


def summarize(rows: list[dict]) -> dict:
    by_bucket = Counter(r["bucket"] for r in rows)
    by_field: dict[str, Counter] = {}
    for r in rows:
        by_field.setdefault(str(r["field"]), Counter())[r["bucket"]] += 1
    return {"missed": len(rows), "by_bucket": dict(by_bucket),
            "by_field": {f: dict(c) for f, c in sorted(by_field.items(), key=lambda kv: -sum(kv[1].values()))}}


def analyse() -> dict:
    preds = v12.ev.read_jsonl(V4_PREDICTIONS)
    counts = pattern_counts(pool_rows())
    splits = {s: misses(s, preds) for s in ("train24", "test6")}
    covered = Counter(k for s in splits.values() for r in s for k in r["patterns"])
    cands = [{"pattern": k, "field": PATTERNS[k][0], "what": PATTERNS[k][2], **counts[k],
              "misses_matched": covered.get(k, 0), "next_rule": counts[k]["uncovered_by_v4"] >= MIN_POOL} for k in PATTERNS]
    return {"measured_at": date.today().isoformat(), "status": "사용자 결정(2026-11-29, 팀 검토 전). 진단용",
            "policy_version": v12.POLICY_VERSION, "predictions": V4_PREDICTIONS.relative_to(ROOT).as_posix(),
            "pool_size": len(pool_rows()), "min_pool": MIN_POOL,
            "summary": {s: summarize(r) for s, r in splits.items()},
            "rule_candidates": sorted(cands, key=lambda c: -c["uncovered_by_v4"]),
            "misses": splits}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    out = analyse()
    if not a.no_write:
        p = ROOT / "data" / "eval" / f"miss_analysis_v4_{date.today():%Y%m%d}.json"
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(out["summary"], ensure_ascii=False))
    print(json.dumps([(c["pattern"], c["pool_notices"], c["uncovered_by_v4"], c["misses_matched"]) for c in out["rule_candidates"]], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
