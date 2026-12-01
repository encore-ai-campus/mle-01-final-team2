"""조건 추출 규칙 v4: 규칙 v3(R1~R10) 위에 **여러 공고에 걸친 표현**만 규칙으로 더하고, 출력을 정답 v1.2 관례에 맞춘다.

- 규칙 후보는 공고 4,220건(시험 6·평가 20 제외, 원문 중복 제거)에서 자주 나오는 표현만 골랐다(괄호는 나온 공고 수):
  R11 업종 "X 분야"(597), R12 유형 나열 "A 및/또는 B"(239), R13 "(예비)창업자"(138), R14 "시·도 + 소재"(452),
  R15 "설립 후 N년"(62), R16 나이 "A~B세"(42)·"만 N세 이상/이하"(164), R17 "시·도 + 거주"(61)
- C1 관례 맞춤: 근거 범위에 정답 v1.2 규칙(S1 항목 기호, S2 기준 시점, S3 뒤 일반 명사)을 적용하고 필드를 닫힌 목록 이름으로 낸다
- 규칙 선택은 학습 24만 보고 한다(정책 1.2.0 채점). 시험 6은 끝에 한 번. 은 라벨 24건은 따로 점검용으로만 잰다
- 사용자 결정(2026-11-29, 팀 검토 전). v1·v2·v3 파일은 건드리지 않는다

사용: python tools/condition_rules_v4.py [--rules R11,R12,...] [--no-write]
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

import build_gold_v12 as g12  # noqa: E402
import condition_recall_analysis as ra  # noqa: E402
import condition_rules_v3 as r3  # noqa: E402
from graphrag.social_economy import social_economy_field  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402

v2 = r3.v2
OUT = ROOT / "data/evaluations/conditions/v1.2/20261129/development/rule_v4"
SILVER = ROOT / "data/goldsets/conditions/expansion_v1/silver_labels.jsonl"
NEW_RULES = ("R11", "R12", "R13", "R14", "R15", "R16", "R17")
TYPE_WORDS = ("중소기업", "중견기업", "소상공인", "스타트업", "창업기업", "예비창업자", "초기창업자", "기창업자", "개인사업자", "법인사업자",
              "소기업", "벤처기업")
TYPE_ALT = "|".join(sorted(TYPE_WORDS, key=len, reverse=True))
TYPE_LIST_RE = re.compile(rf"(?<![가-힣])({TYPE_ALT})((?:[ \t]*(?:,|ㆍ|및|또는|·)[ \t]*(?:{TYPE_ALT}))+)([ \t]*등)?")  # 줄을 넘지 않는다(항목 기호 "·"와 구분)
YEBI_RE = re.compile(r"\(예비\)\s*(창업자|창업기업|기업)")
SIDO_ALT = "|".join(sorted(set(r3.SIDO) | set(r3.SIDO.values()), key=len, reverse=True))
SIDO_SOJAE_RE = re.compile(rf"(?<![가-힣])({SIDO_ALT})(시|도)?\s*(?:내\s*)?소재")
SIDO_GEOJU_RE = re.compile(rf"(?<![가-힣])({SIDO_ALT})(시|도)?\s*(?:에\s*)?(?:거주\s*(?:중인|하는)?|주소를?\s*둔)")
FOUND_RE = re.compile(r"설립\s*(?:후\s*)?(\d+)\s*년\s*(이내|미만|이하)")
AGE_SPAN_RE = re.compile(r"(만\s*)?(\d{1,2})\s*[~∼]\s*(\d{1,2})\s*세(\s*(?:이하|미만))?")
AGE_ONE_RE = re.compile(r"만\s*(\d{1,2})\s*세\s*(이상|이하|미만)")
FIELD_RE = re.compile(r"(?<![가-힣A-Za-z·])([가-힣A-Za-z·]{2,10})\s*분야(?=\s|의|에서|를|,|$)")
NOT_FIELD = {"지원", "해당", "신청", "사업", "전문", "관련", "각", "기타", "모든", "특정", "다양한", "우대", "세부", "주요", "중점",
             "기술", "산업", "컨설팅", "희망", "참여", "공모", "모집", "선정", "지정", "신산업", "전", "동일", "타"}


def _drop_overlap(preds: list[dict], fields: set[str], span: tuple[int, int]) -> list[dict]:
    return [c for c in preds if not (c.get("field") in fields and r3._overlaps(r3._loc(c), span))]


def r11_field(row, preds):
    text, out = row["raw_text"], list(preds)
    for m in FIELD_RE.finditer(text):
        name = m.group(1)
        if name in NOT_FIELD or r3._inside_parens(text, m.start()):
            continue
        span = (m.start(), m.end())
        if any(c.get("field") == "INDUSTRY" and r3._overlaps(r3._loc(c), span) for c in out):
            continue
        out.append(v2._make(row, "INDUSTRY", name, "EQ", None, *span, category="INDUSTRY"))
    return out


def r12_type_list(row, preds):
    text, out = row["raw_text"], list(preds)
    for m in TYPE_LIST_RE.finditer(text):
        values = list(dict.fromkeys(re.findall(TYPE_ALT, m.group(0))))
        if len(values) < 2 or r3._inside_brackets(text, m.start()) is not None:
            continue
        span = (m.start(), m.end())
        out = _drop_overlap(out, {"BUSINESS_TYPE", "APPLICANT_TYPE"}, span)
        out.append(v2._make(row, "BUSINESS_TYPE", values, "IN", None, *span, category="BUSINESS_TYPE", value_type="ARRAY"))
    return out


def r13_yebi(row, preds):
    text, out = row["raw_text"], list(preds)
    for m in YEBI_RE.finditer(text):
        span = (m.start(), m.end())
        if any(c.get("field") == "BUSINESS_TYPE" and c.get("operator") == "IN" and r3._overlaps(r3._loc(c), span) for c in out):
            continue
        out = _drop_overlap(out, {"BUSINESS_TYPE"}, span)
        out.append(v2._make(row, "BUSINESS_TYPE", [m.group(1), "예비" + m.group(1)], "IN", None, *span, category="BUSINESS_TYPE",
                            value_type="ARRAY"))
    return out


def _sido_rule(rx, field):
    def rule(row, preds):
        text, out = row["raw_text"], list(preds)
        for m in rx.finditer(text):
            span = (m.start(), m.end())
            out = _drop_overlap(out, {field}, span)
            out.append(v2._make(row, field, r3._official(m.group(1)), "EQ", None, *span, category=field))
        return out
    return rule


def r15_found(row, preds):
    text, out = row["raw_text"], list(preds)
    for m in FOUND_RE.finditer(text):
        span = (m.start(), m.end())
        out = _drop_overlap(out, {"BUSINESS_AGE"}, span)
        out.append(v2._make(row, "BUSINESS_AGE", int(m.group(1)), v2.OPERATOR[m.group(2)], "YEAR", *span, category="BUSINESS_AGE",
                            value_type="NUMBER"))
    return out


def r16_age(row, preds):
    text, out = row["raw_text"], list(preds)
    taken = []
    for m in AGE_SPAN_RE.finditer(text):
        span = (m.start(), m.end())
        if any(c.get("field") in {"APPLICANT_AGE", "REPRESENTATIVE_AGE"} and c.get("operator") == "BETWEEN" and r3._overlaps(r3._loc(c), span)
               for c in out):
            continue
        out = _drop_overlap(out, {"APPLICANT_AGE", "REPRESENTATIVE_AGE"}, span)
        value = {"lower": {"value": int(m.group(2)), "inclusive": True},
                 "upper": {"value": int(m.group(3)), "inclusive": "미만" not in (m.group(4) or "")}}
        out.append(v2._make(row, "APPLICANT_AGE", value, "BETWEEN", "YEAR", *span, category="APPLICANT_AGE", value_type="RANGE"))
        taken.append(span)
    for m in AGE_ONE_RE.finditer(text):
        span = (m.start(), m.end())
        if any(r3._overlaps(span, t) for t in taken) or any(
                c.get("field") in {"APPLICANT_AGE", "REPRESENTATIVE_AGE"} and r3._overlaps(r3._loc(c), span) for c in out):
            continue
        out.append(v2._make(row, "APPLICANT_AGE", int(m.group(1)), v2.OPERATOR[m.group(2)], "YEAR", *span, category="APPLICANT_AGE",
                            value_type="NUMBER"))
    return out


def c1_conventions(row, preds):
    """정답 v1.2 관례에 맞춘 근거 범위와 닫힌 필드 이름."""
    fm, text, out = ra.field_map(), row["raw_text"], []
    for c in preds:
        field = fm.get(c["field"], fm["__default__"]) if c.get("field") else None
        field = social_economy_field(field, c.get("value"))  # 결정 시트 1-2 ①: 사회적경제 기업은 인증(2026-12-01)
        s, e = r3._loc(c)
        ns, ne, _ = g12.respan(text, s, e, field)
        value = ra.n1_range(c.get("value")) if c.get("operator") == "BETWEEN" else c.get("value")
        if (ns, ne, field, value) != (s, e, c.get("field"), c.get("value")):
            c = v2._make(row, field, value, c.get("operator"), c.get("unit"), ns, ne, kind=c["condition_type"],
                         category=field or c.get("category_id"), value_type=c.get("value_type"))
        out.append(c)
    return r3.r7_dedupe(row, out)


RULES = {"R11": r11_field, "R12": r12_type_list, "R13": r13_yebi, "R14": _sido_rule(SIDO_SOJAE_RE, "BUSINESS_LOCATION"),
         "R15": r15_found, "R16": r16_age, "R17": _sido_rule(SIDO_GEOJU_RE, "APPLICANT_ADDRESS")}
ORDER = ("R12", "R13", "R14", "R17", "R15", "R16", "R11")


def extract(row: dict, base: list[dict], rules: tuple[str, ...] = NEW_RULES) -> list[dict]:
    preds = r3.extract(row, base, r3.ALL_RULES)
    for r in ORDER:
        if r in rules:
            preds = RULES[r](row, preds)
    return c1_conventions(row, preds)


def generate(rules: tuple[str, ...] = NEW_RULES, rows: dict[str, dict] | None = None, ids: list[str] | None = None,
             base: dict[str, list[dict]] | None = None) -> list[dict]:
    """개발 80건(기본) 또는 주어진 공고. 정답은 읽지 않는다."""
    if rows is None:
        rows = {r["notice_id"]: r for r in v2.load_jsonl(v2.INPUTS)}
        ids = [r["notice_id"] for r in v2.load_jsonl(v2.SAMPLES) if r.get("split") == "DEVELOPMENT"]
    if base is None:
        base = defaultdict(list)
        for c in v2.load_jsonl(v2.BASELINE):
            base[c["notice_id"]].append(c)
    return [c for nid in ids for c in extract(rows[nid], base.get(nid, []), rules)]


def silver_score(rules: tuple[str, ...], with_v3_only: bool = False) -> dict | None:
    """은 라벨 24건(사람 검수 전) 점검 점수. 기존 추출기 후보를 바탕으로 만든다(개발 경로와 같다)."""
    if not SILVER.exists():
        return None
    import extract_condition_candidates as ec
    gold = v12.ev.read_jsonl(SILVER)
    inputs = {r["notice_id"]: r for r in v2.load_jsonl(v2.INPUTS)}
    preds = []
    for g in gold:
        row = dict(inputs[g["notice_id"]])
        row.setdefault("evidence", [])
        base = ec.extract_one(row)
        preds += r3.extract(row, base, r3.ALL_RULES) if with_v3_only else extract(row, base, rules)
    for p in preds:  # 은 라벨은 근거 출처 칸을 raw_text로 적었다
        p["source"] = {**p["source"], "source_field": "raw_text"}
    texts = {g["notice_id"]: g["source_text"] for g in gold}
    res = v12.ev.evaluate_records(gold, [{"notice_id": g["notice_id"], "gold_logic_roots": []} for g in gold],
                                  v12.normalize_predictions(preds, texts), [])
    m = res["common"]["micro"]
    return {k: (round(m[k], 4) if isinstance(m[k], float) else m[k]) for k in ("tp", "fp", "fn", "precision", "recall", "f1")}


def compare(rules: tuple[str, ...] = NEW_RULES) -> tuple[dict, list[dict]]:
    gold, _ = v12.load_gold()
    sets = {s: v12.split_ids(s, gold) for s in ("train24", "test6", "all30")}
    cfg = json.loads(v12.ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    v1 = v12.ev.read_jsonl(ROOT / cfg["condition_predictions"])
    v3 = v12.ev.read_jsonl(ROOT / "data/evaluations/conditions/v1.1/20261126/development/rule_v3/development_conditions.jsonl")
    v4 = generate(rules)
    table = {name: {s: v12.score(p, ids) for s, ids in sets.items()} for name, p in (("v1", v1), ("v3", v3), ("v4", v4))}
    ablation = {r: v12.score(generate(tuple(x for x in rules if x != r)), sets["train24"])["f1"] for r in rules}
    silver = {"v3": silver_score(rules, with_v3_only=True), "v4": silver_score(rules)}
    return {"measured_at": date.today().isoformat(), "status": "사용자 결정(2026-11-29, 팀 검토 전)", "rules": ["R1~R10", *rules, "C1"],
            "policy_version": v12.POLICY_VERSION, "gold": v12.GOLD_DIR.relative_to(ROOT).as_posix(), "scores_policy_1_2_0": table,
            "ablation_train24_f1_without": ablation, "silver24_check": silver,
            "note": "규칙 선택은 train24만 보고 했다. 시험 6의 정답 조건은 이전 오류 분석에서 사람이 본 적이 있다(완전한 미관측 시험이 아니다). "
                    "은 라벨 24건은 AI 라벨이며, 규칙을 만들 때 원문을 읽었다"}, v4


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rules", default=",".join(NEW_RULES))
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    rules = tuple(r.strip() for r in a.rules.split(",") if r.strip())
    summary, v4 = compare(rules)
    if not a.no_write:
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / "development_conditions.jsonl"
        p.write_text("".join(json.dumps(c, ensure_ascii=False, separators=(",", ":")) + "\n" for c in v4), encoding="utf-8", newline="\n")
        summary["predictions"] = {"path": p.relative_to(ROOT).as_posix(), "count": len(v4), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        out = ROOT / "data" / "eval" / f"rules_v4_{date.today():%Y%m%d}.json"
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: {s: v["f1"] for s, v in t.items()} for k, t in summary["scores_policy_1_2_0"].items()}, ensure_ascii=False))
    print("ablation(train24 F1 without):", json.dumps(summary["ablation_train24_f1_without"]))
    print("silver24:", json.dumps(summary["silver24_check"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
