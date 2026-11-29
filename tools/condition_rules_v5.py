"""조건 추출 규칙 v5: 규칙 v4 위에, 놓친 조건 분석(`tools/condition_miss_analysis_v4.py`)에서 공고 풀에 40건 넘게 되풀이되고
v4가 못 잡는 표현만 더한다.

- R18 시·도 + "에 소재/사업장/본사/본점/공장/지사"(v4 미포착 110) → BUSINESS_LOCATION 정식 명칭
- R19 "N년 이내/미만/이하 (의) (창업)기업"(앞에 '창업' 낱말 없음, v4 미포착 94) → BUSINESS_AGE. 졸업·폐업·수혜·선정 같은 말이 바로 앞에 있으면 업력이 아니라 뺀다
- R21 "도내 소재/사업장/거주"(v4 미포착 49) → 제목에 도(道)가 하나만 있으면 그 도. 시·군·구 단위 "관내"는 기관 지역을 알 수 없어 뺀다
- 뺀 후보: "기업부설연구소"는 대부분 소재지 나열이고 "…를 보유"꼴은 6건뿐이라 만들지 않았다
- 규칙 선택은 학습 24만 보고 한다(정책 1.2.0). 시험 6은 끝에 한 번. "도내"·"시·도에 소재"는 시험 6에도 나오지만 고른 근거는 공고 풀 수다
- 사용자 결정(2026-11-29, 팀 검토 전). v1~v4 파일은 건드리지 않는다

사용: python tools/condition_rules_v5.py [--rules R18,R19,R21] [--no-write]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_rules_v3 as r3  # noqa: E402
import condition_rules_v4 as r4  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402

v2 = r4.v2
OUT = ROOT / "data/evaluations/conditions/v1.2/20261129/development/rule_v5"
NEW_RULES = ("R18", "R19", "R21")
SIDO_E_RE = re.compile(rf"(?<![가-힣])({r4.SIDO_ALT})(시|도)?\s*에\s*(?:소재|사업장|본사|본점|공장|지사)")
AGE_BARE_RE = re.compile(r"(?<![가-힣\d])(\d{1,2})\s*년\s*(이내|미만|이하)\s*(?:의\s*)?(?:창업\s*)?기업")
NOT_AGE_BEFORE = re.compile(r"(졸업|폐업|수혜|선정|협약|지원\s*받|이전|최근|과거|휴업|체납|매출|투자)[^\n]{0,8}$")
DONAE_RE = re.compile(r"(?<![가-힣])도내(?=\s*(?:에\s*)?(소재|사업장|본사|주소|거주))")
DO_NAMES = {name for name in r3.SIDO.values() if name.endswith("도")}


def r18_sido_e(row, preds):
    text, out = row["raw_text"], list(preds)
    for m in SIDO_E_RE.finditer(text):
        span = (m.start(), m.end())
        if any(c.get("field") == "BUSINESS_LOCATION" and r3._overlaps(r3._loc(c), span) for c in out):
            continue
        out.append(v2._make(row, "BUSINESS_LOCATION", r3._official(m.group(1)), "EQ", None, *span, category="BUSINESS_LOCATION"))
    return out


def r19_age_bare(row, preds):
    text, out = row["raw_text"], list(preds)
    for m in AGE_BARE_RE.finditer(text):
        span = (m.start(), m.start(2) + len(m.group(2)))
        if NOT_AGE_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
            continue
        if any(c.get("field") == "BUSINESS_AGE" and r3._overlaps(r3._loc(c), (m.start() - 8, m.end())) for c in out):
            continue
        out.append(v2._make(row, "BUSINESS_AGE", int(m.group(1)), v2.OPERATOR[m.group(2)], "YEAR", *span, category="BUSINESS_AGE",
                            value_type="NUMBER"))
    return out


def title_do(title: str | None) -> str | None:
    """제목에 나온 도(道)가 하나뿐이면 그 정식 명칭."""
    names = {r3._official(m.group(1)) for m in re.finditer(rf"(?<![가-힣])({r4.SIDO_ALT})", title or "")}
    names = {n for n in names if n in DO_NAMES}
    return next(iter(names)) if len(names) == 1 else None


def r21_donae(row, preds):
    text, out = row["raw_text"], list(preds)
    value = title_do(row.get("title"))
    if not value:
        return out
    for m in DONAE_RE.finditer(text):
        field = "APPLICANT_ADDRESS" if m.group(1) in {"주소", "거주"} else "BUSINESS_LOCATION"
        span = (m.start(), m.end())
        if any(c.get("field") == field and r3._overlaps(r3._loc(c), span) for c in out):
            continue
        out.append(v2._make(row, field, value, "EQ", None, *span, category=field))
    return out


RULES = {"R18": r18_sido_e, "R19": r19_age_bare, "R21": r21_donae}


def extract(row: dict, base: list[dict], rules: tuple[str, ...] = NEW_RULES) -> list[dict]:
    preds = r4.extract(row, base)
    for r in NEW_RULES:
        if r in rules:
            preds = RULES[r](row, preds)
    return r4.c1_conventions(row, preds)


def generate(rules: tuple[str, ...] = NEW_RULES) -> list[dict]:
    rows = {r["notice_id"]: r for r in v2.load_jsonl(v2.INPUTS)}
    ids = [r["notice_id"] for r in v2.load_jsonl(v2.SAMPLES) if r.get("split") == "DEVELOPMENT"]
    base = defaultdict(list)
    for c in v2.load_jsonl(v2.BASELINE):
        base[c["notice_id"]].append(c)
    return [c for nid in ids for c in extract(rows[nid], base.get(nid, []), rules)]


def silver_score(rules: tuple[str, ...]) -> dict | None:
    if not r4.SILVER.exists():
        return None
    import extract_condition_candidates as ec
    gold = v12.ev.read_jsonl(r4.SILVER)
    inputs = {r["notice_id"]: r for r in v2.load_jsonl(v2.INPUTS)}
    preds = []
    for g in gold:
        row = dict(inputs[g["notice_id"]])
        row.setdefault("evidence", [])
        preds += extract(row, ec.extract_one(row), rules)
    for p in preds:
        p["source"] = {**p["source"], "source_field": "raw_text"}
    texts = {g["notice_id"]: g["source_text"] for g in gold}
    res = v12.ev.evaluate_records(gold, [{"notice_id": g["notice_id"], "gold_logic_roots": []} for g in gold],
                                  v12.normalize_predictions(preds, texts), [])
    m = res["common"]["micro"]
    return {k: (round(m[k], 4) if isinstance(m[k], float) else m[k]) for k in ("tp", "fp", "fn", "precision", "recall", "f1")}


def compare(rules: tuple[str, ...] = NEW_RULES) -> tuple[dict, list[dict]]:
    gold, _ = v12.load_gold()
    sets = {s: v12.split_ids(s, gold) for s in ("train24", "test6", "all30")}
    v4 = v12.ev.read_jsonl(r4.OUT / "development_conditions.jsonl")
    v5 = generate(rules)
    table = {name: {s: v12.score(p, ids) for s, ids in sets.items()} for name, p in (("v4", v4), ("v5", v5))}
    ablation = {r: v12.score(generate(tuple(x for x in rules if x != r)), sets["train24"])["f1"] for r in rules}
    silver = {"v4": r4.silver_score(r4.NEW_RULES), "v5": silver_score(rules)}
    return {"measured_at": date.today().isoformat(), "status": "사용자 결정(2026-11-29, 팀 검토 전)", "rules": ["R1~R17", *rules, "C1"],
            "policy_version": v12.POLICY_VERSION, "gold": v12.GOLD_DIR.relative_to(ROOT).as_posix(), "scores_policy_1_2_0": table,
            "ablation_train24_f1_without": ablation, "silver24_check": silver,
            "dropped_candidates": {"R20 기업부설연구소": "'…를 보유'꼴이 공고 풀 6건뿐(기준 40)"},
            "note": "규칙 선택은 train24만 보고 했다. 시험 6의 정답은 이전 오류 분석에서 본 적이 있다. 은 라벨 24건은 AI 라벨이다"}, v5


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rules", default=",".join(NEW_RULES))
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    rules = tuple(r.strip() for r in a.rules.split(",") if r.strip())
    summary, v5 = compare(rules)
    if not a.no_write:
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / "development_conditions.jsonl"
        p.write_text("".join(json.dumps(c, ensure_ascii=False, separators=(",", ":")) + "\n" for c in v5), encoding="utf-8", newline="\n")
        summary["predictions"] = {"path": p.relative_to(ROOT).as_posix(), "count": len(v5), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        out = ROOT / "data" / "eval" / f"rules_v5_{date.today():%Y%m%d}.json"
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: {s: v["f1"] for s, v in t.items()} for k, t in summary["scores_policy_1_2_0"].items()}, ensure_ascii=False))
    print("ablation(train24 F1 without):", json.dumps(summary["ablation_train24_f1_without"]))
    print("silver24:", json.dumps(summary["silver24_check"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
