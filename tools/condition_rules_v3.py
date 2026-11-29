"""조건 추출 규칙 v3 실험: 규칙 v2 실험 E 위에 범용 후처리 규칙을 얹는다. 고정 기준선 v1과 v2 파일은 건드리지 않는다.

- 규칙은 정답을 읽지 않는다(입력 원문만 본다). 규칙을 고를 때는 SFT 학습 묶음 24건만 보고,
  SFT 시험 6건(`data/sft/conditions_v1/manifest.json`의 split.test)은 끝에 한 번 재서 보고한다(미리 보지 않은 공고)
- 규칙(모두 사용자 결정 2026-11-29, 팀 검토 전):
  R1 법령 인용 포함: 기업 유형 앞에 붙은 「법」(제N조)(에 따른|에 의한|상의)를 근거 범위에 넣는다. 항목 앞 "-"와 바로 뒤 괄호 단서도 넣는다
  R2 사회적경제 기업 유형: 사회적기업·예비사회적기업·(사회적)협동조합·마을기업·자활기업·소셜벤처기업 등을 가장 긴 말로 잡는다. "(예비)X"는 IN [X, 예비X]
  R3 지역 이름 정식화: 대구·대구시 → 대구광역시, 경남 → 경상남도 등(행정구역 정식 명칭)
  R4 시·군 소재: "칠곡군 내 사업장", "홍천군 관내 소재지" 같은 시·군 + (관내|내) 표현을 사업장 소재지 조건으로
  R5 연령 범위: "19세 이상 45세 이하" → APPLICANT_AGE BETWEEN {lower, upper}
  R6 인원: "5인 이상" → EMPLOYEE_COUNT GTE 5 PERSON
  R7 같은 필드·같은 값이 한 공고에 여러 번이면 앞의 것만 남긴다
  R8 업종: "…산업", "…서비스업", "제조업"을 INDUSTRY EQ로. 바로 뒤 괄호 설명은 근거에 넣고, 괄호 속 하위 업종·"N대 전략산업"·기관 이름은 뺀다
  R9 도 단위 소재: "경남 도내에 소재하고 있는" → 사업장 소재지 EQ 정식 시·도 이름
  R10 붙여 쓴 기업 유형: "중소ㆍ중견기업" → IN [중소기업, 중견기업], "중ㆍ소기업" → IN [중기업, 소기업]
  (R8~R10은 재현율 계획 5번, 2026-11-29 추가. train24에서만 골랐다)
- 출력: 예측 파일은 `data/evaluations/conditions/v1.1/20261126/development/rule_v3/development_conditions.jsonl`(개발 80건),
  비교 요약은 `data/eval/rules_v3_<날짜>.json`(v1·E·v3를 학습 24·시험 6·전체 30에서)

사용: python tools/condition_rules_v3.py [--rules R1,R2,...]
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
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import evaluate_condition_pipeline_v11 as ev  # noqa: E402
import extract_condition_candidates_rules_v2 as v2  # noqa: E402

OUT = ROOT / "data/evaluations/conditions/v1.1/20261126/development/rule_v3"
SFT_MANIFEST = ROOT / "data/sft/conditions_v1/manifest.json"
ALL_RULES = ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10")

SIDO = {"서울": "서울특별시", "부산": "부산광역시", "대구": "대구광역시", "인천": "인천광역시", "광주": "광주광역시", "대전": "대전광역시",
        "울산": "울산광역시", "세종": "세종특별자치시", "경기": "경기도", "강원": "강원특별자치도", "충북": "충청북도", "충남": "충청남도",
        "전북": "전북특별자치도", "전남": "전라남도", "경북": "경상북도", "경남": "경상남도", "제주": "제주특별자치도"}
SOCIAL_TYPES = ("소비자생활협동조합", "사회적협동조합", "예비사회적기업", "사회적기업", "예비마을기업", "마을기업", "소셜벤처기업",
                "자활기업", "협동조합")
CITATION_RE = re.compile(
    r"(?:-\s*)?(?:[「｢][^」｣\n]{1,40}[」｣]|[가-힣]{2,20}법)\s*"
    r"(?:(?:시행령\s*)?제\d+조(?:제\d+항)?(?:의\d+)?(?:\s*및\s*시행령\s*제\d+조(?:제\d+항)?)?\s*)?"
    r"(?:에\s*(?:따른|의한)|상의?)\s*(?:\(예비\)\s*)?$")
TYPE_RE = re.compile(r"(\(예비\)\s*)?(" + "|".join(SOCIAL_TYPES) + ")")
SIGUNGU_RE = re.compile(r"(?<![가-힣])([가-힣]{1,3}[시군])\s*(?:관내|내)(?:\s*(?:사업장|소재지))?")
NOT_SIGUNGU = {"당시", "동시", "수시", "상시", "즉시", "표시", "제시", "개시", "일시", "지시", "적시", "역시", "혹시", "공시", "게시"}
AGE_RANGE_RE = re.compile(r"(\d{1,3})\s*세\s*이상\s*(\d{1,3})\s*세\s*(이하|미만)")
PERSON_RE = re.compile(r"(?<![\d,])(\d{1,4})\s*인\s*(이상|이하|미만|초과)")


def _loc(c: dict) -> tuple[int, int]:
    loc = c["source"]["location"]
    return loc["start_char"], loc["end_char"]


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return max(a[0], b[0]) < min(a[1], b[1])


def _respan(row: dict, c: dict, start: int, end: int) -> dict:
    """근거 범위를 바꾼 새 후보(ID도 새 범위로)."""
    return v2._make(row, c.get("field"), c.get("value"), c.get("operator"), c.get("unit"), start, end,
                    kind=c["condition_type"], category=c.get("category_id"), value_type=c.get("value_type"))


def _citation_start(text: str, start: int) -> int:
    """start 바로 앞 같은 줄에 법령 인용이 붙어 있으면 그 시작 위치."""
    left = max(text.rfind("\n", 0, start), text.rfind("※", 0, start), text.rfind(",", 0, start)) + 1
    m = CITATION_RE.search(text[left:start])
    return left + m.start() if m else start


def _paren_end(text: str, end: int) -> int:
    m = re.match(r"\([^()\n]{1,20}\)", text[end:])
    return end + m.end() if m else end


def _inside_brackets(text: str, s: int) -> int | None:
    """s가 「…」/｢…｣ 법령 이름 안이면 닫는 괄호 뒤 위치, 아니면 None."""
    open_at = max(text.rfind("「", 0, s), text.rfind("｢", 0, s))
    if open_at < 0:
        return None
    close = min((p for p in (text.find("」", open_at), text.find("｣", open_at)) if p >= 0), default=-1)
    return close + 1 if close >= s else None


def r1_citation(row: dict, preds: list[dict]) -> list[dict]:
    text, out = row["raw_text"], []
    for c in preds:
        if c.get("field") == "BUSINESS_TYPE":
            s, e = _loc(c)
            after = _inside_brackets(text, s)
            if after is not None:  # 법령 이름 속 낱말(「중소기업기본법」의 중소기업)은 조건이 아니다 → 인용 뒤 같은 낱말로 옮긴다
                line_end = text.find("\n", after)
                at = text.find(text[s:e], after, line_end if line_end >= 0 else len(text))
                if at < 0:
                    continue
                s, e = at, at + (e - s)
            ns = _citation_start(text, s)
            ne = _paren_end(text, e) if ns < s else e
            if (ns, ne) != _loc(c):
                c = _respan(row, c, ns, ne)
        out.append(c)
    return out


def r2_social(row: dict, preds: list[dict]) -> list[dict]:
    text, out = row["raw_text"], list(preds)
    for m in TYPE_RE.finditer(text):
        s, e = m.start(), m.end()
        if _inside_brackets(text, s) is not None:  # 법령 이름 속 낱말
            continue
        if any(c.get("field") == "BUSINESS_TYPE" and _overlaps(_loc(c), (s, e)) for c in out):
            continue
        name = m.group(2)
        value, op = ([name, "예비" + name], "IN") if m.group(1) else (name, "EQ")
        ns = _citation_start(text, s)
        out.append(v2._make(row, "BUSINESS_TYPE", value, op, None, ns, _paren_end(text, e) if ns < s else e,
                            category="BUSINESS_TYPE", value_type="ARRAY" if op == "IN" else "STRING"))
    return out


def _official(name: Any) -> Any:
    if not isinstance(name, str):
        return name
    base = re.sub(r"(특별시|광역시|특별자치시|특별자치도|시|도)$", "", name)
    return SIDO.get(base, SIDO.get(name, name))


def r3_region(row: dict, preds: list[dict]) -> list[dict]:
    out = []
    for c in preds:
        if c.get("field") == "BUSINESS_LOCATION" and _official(c.get("value")) != c.get("value"):
            c = {**c, "value": _official(c["value"])}
        out.append(c)
    return out


def r4_sigungu(row: dict, preds: list[dict]) -> list[dict]:
    text, out = row["raw_text"], list(preds)
    for m in SIGUNGU_RE.finditer(text):
        name = m.group(1)
        if name in NOT_SIGUNGU:
            continue
        span = (m.start(), m.end())
        out = [c for c in out if not (c.get("field") == "BUSINESS_LOCATION" and _overlaps(_loc(c), span))]
        value = _official(name) if name[:-1] in SIDO else name
        out.append(v2._make(row, "BUSINESS_LOCATION", value, "EQ", None, *span, category="BUSINESS_LOCATION"))
    return out


def r5_age_range(row: dict, preds: list[dict]) -> list[dict]:
    text, out = row["raw_text"], list(preds)
    for m in AGE_RANGE_RE.finditer(text):
        span = (m.start(), m.end())
        out = [c for c in out if not (c.get("field") in {"APPLICANT_AGE", "REPRESENTATIVE_AGE"} and _overlaps(_loc(c), span))]
        value = {"lower": {"value": int(m.group(1)), "inclusive": True},
                 "upper": {"value": int(m.group(2)), "inclusive": m.group(3) == "이하"}}
        out.append(v2._make(row, "APPLICANT_AGE", value, "BETWEEN", "YEAR", *span, category="APPLICANT_AGE", value_type="RANGE"))
    return out


def r6_person(row: dict, preds: list[dict]) -> list[dict]:
    text, out = row["raw_text"], list(preds)
    for m in PERSON_RE.finditer(text):
        span = (m.start(), m.end())
        if any(c.get("field") == "EMPLOYEE_COUNT" and _overlaps(_loc(c), span) for c in out):
            continue
        out.append(v2._make(row, "EMPLOYEE_COUNT", int(m.group(1)), v2.OPERATOR[m.group(2)], "PERSON", *span,
                            category="EMPLOYEE_COUNT", value_type="NUMBER"))
    return out


def r7_dedupe(row: dict, preds: list[dict]) -> list[dict]:
    seen, out = set(), []
    for c in sorted(preds, key=lambda c: _loc(c)):
        key = (c["condition_type"], c.get("field"), c.get("operator"), json.dumps(c.get("value"), ensure_ascii=False, sort_keys=True))
        if c.get("field") and key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


INDUSTRY_RE = re.compile(r"(?<![가-힣A-Za-z])([가-힣A-Za-z·]{1,12}(?:산업|서비스업)|제조업)(?=[^가-힣]|$|분야|[을를의에과와이은는및등])"
                         r"(\([^()\n]{1,40}\))?")  # "한국산업기술진흥원" 같은 기관 이름 속 "산업"은 뺀다
NOT_INDUSTRY = {"전략산업", "산업", "서비스업", "대상산업", "해당산업", "관련산업"}
SIDO_DONAE_RE = re.compile(r"(" + "|".join(sorted(set(SIDO) | set(SIDO.values()), key=len, reverse=True)) + r")\s*도내에?\s*소재하(?:고\s*있는|는)")
COMPOUND_TYPES = ((re.compile(r"중소\s*[ㆍ·]\s*중견기업"), ["중소기업", "중견기업"]), (re.compile(r"(?<![가-힣])중\s*[ㆍ·]\s*소기업"), ["중기업", "소기업"]))


def _inside_parens(text: str, s: int) -> bool:
    return text.rfind("(", 0, s) > text.rfind(")", 0, s)


def r8_industry(row: dict, preds: list[dict]) -> list[dict]:
    """업종 이름(…산업, …서비스업, 제조업). 바로 뒤 괄호 설명은 근거에 넣고, 괄호 안의 하위 업종·"N대 전략산업"은 따로 잡지 않는다."""
    text, out = row["raw_text"], list(preds)
    for m in INDUSTRY_RE.finditer(text):
        name = m.group(1)
        if name in NOT_INDUSTRY or name.endswith("전략산업") or _inside_parens(text, m.start()) or _inside_brackets(text, m.start()) is not None:
            continue
        if re.search(r"\d+\s*대\s*$", text[max(0, m.start() - 4):m.start()]):
            continue
        span = (m.start(), m.end())
        if any(c.get("field") == "INDUSTRY" and _overlaps(_loc(c), span) for c in out):
            continue
        out.append(v2._make(row, "INDUSTRY", name, "EQ", None, *span, category="INDUSTRY"))
    return out


def r9_sido_donae(row: dict, preds: list[dict]) -> list[dict]:
    """"경남 도내에 소재하고 있는" → 사업장 소재지 = 정식 시·도 이름."""
    text, out = row["raw_text"], list(preds)
    for m in SIDO_DONAE_RE.finditer(text):
        span = (m.start(), m.end())
        out = [c for c in out if not (c.get("field") == "BUSINESS_LOCATION" and _overlaps(_loc(c), span))]
        out.append(v2._make(row, "BUSINESS_LOCATION", _official(m.group(1)), "EQ", None, *span, category="BUSINESS_LOCATION"))
    return out


def r10_compound_type(row: dict, preds: list[dict]) -> list[dict]:
    """붙여 쓴 기업 유형 묶음("중소ㆍ중견기업", "중ㆍ소기업") → IN 목록. 겹치는 낱개 유형 예측은 뺀다."""
    text, out = row["raw_text"], list(preds)
    for rx, values in COMPOUND_TYPES:
        for m in rx.finditer(text):
            span = (m.start(), m.end())
            out = [c for c in out if not (c.get("field") == "BUSINESS_TYPE" and _overlaps(_loc(c), span))]
            out.append(v2._make(row, "BUSINESS_TYPE", values, "IN", None, *span, category="BUSINESS_TYPE", value_type="ARRAY"))
    return out


RULES = {"R1": r1_citation, "R2": r2_social, "R3": r3_region, "R4": r4_sigungu, "R5": r5_age_range, "R6": r6_person, "R7": r7_dedupe,
         "R8": r8_industry, "R9": r9_sido_donae, "R10": r10_compound_type}
ORDER = ("R2", "R10", "R1", "R3", "R4", "R9", "R5", "R6", "R8", "R7")  # R2·R10이 넣은 유형에도 R1 범위 규칙이 들어간다


def extract(row: dict, base: list[dict], rules: tuple[str, ...] = ALL_RULES) -> list[dict]:
    preds = v2.extract_experiment(row, base, "E")
    for r in ORDER:
        if r in rules:
            preds = RULES[r](row, preds)
    return preds


def generate(rules: tuple[str, ...] = ALL_RULES) -> tuple[list[dict], list[dict]]:
    """(v3 예측, E 예측). 개발 80건. 정답은 읽지 않는다."""
    rows = {r["notice_id"]: r for r in v2.load_jsonl(v2.INPUTS)}
    dev = [r["notice_id"] for r in v2.load_jsonl(v2.SAMPLES) if r.get("split") == "DEVELOPMENT"]
    base: dict[str, list[dict]] = defaultdict(list)
    for c in v2.load_jsonl(v2.BASELINE):
        base[c["notice_id"]].append(c)
    v3, e = [], []
    for nid in dev:
        e += v2.extract_experiment(rows[nid], base.get(nid, []), "E")
        v3 += extract(rows[nid], base.get(nid, []), rules)
    return v3, e


def score(preds: list[dict], ids: set[str]) -> dict:
    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    gold_dir = ROOT / cfg["gold_dir"]
    gold = [r for r in ev.read_jsonl(gold_dir / "reviewed_condition_gold.jsonl") if r["notice_id"] in ids]
    logic = [r for r in ev.read_jsonl(gold_dir / "reviewed_logic_gold.jsonl") if r["notice_id"] in ids]
    m = ev.evaluate_records(gold, logic, [p for p in preds if p["notice_id"] in ids], [])["common"]["micro"]
    return {k: (round(m[k], 4) if isinstance(m[k], float) else m[k]) for k in ("tp", "fp", "fn", "precision", "recall", "f1")}


def compare(rules: tuple[str, ...] = ALL_RULES) -> dict:
    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    v1 = ev.read_jsonl(ROOT / cfg["condition_predictions"])
    v3, e = generate(rules)
    split = json.loads(SFT_MANIFEST.read_text(encoding="utf-8"))["split"]
    test = set(split["test"])
    all_ids = {r["notice_id"] for r in ev.read_jsonl(ROOT / cfg["gold_dir"] / "reviewed_condition_gold.jsonl")}
    sets = {"train24": all_ids - test, "test6_heldout": test, "all30": all_ids}
    table = {name: {s: score(p, ids) for s, ids in sets.items()} for name, p in (("v1", v1), ("v2_E", e), ("v3", v3))}
    ablation = {r: score(generate(tuple(x for x in rules if x != r))[0], sets["train24"])["f1"] for r in rules}
    return {"measured_at": date.today().isoformat(), "status": "사용자 결정(2026-11-29, 팀 검토 전)", "rules": list(rules),
            "policy_version": "1.1.0", "split_source": "data/sft/conditions_v1/manifest.json(split.test = 시험 6건)",
            "scores": table, "ablation_train24_f1_without": ablation,
            "note": "규칙 선택은 train24만 보고 했다. test6은 공고가 6건뿐이라 공고 하나로 F1이 크게 흔들린다"}, v3


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rules", default=",".join(ALL_RULES))
    ap.add_argument("--no-write", action="store_true")
    a = ap.parse_args(argv)
    rules = tuple(r.strip() for r in a.rules.split(",") if r.strip())
    summary, v3 = compare(rules)
    if not a.no_write:
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / "development_conditions.jsonl"
        p.write_text("".join(json.dumps(c, ensure_ascii=False, separators=(",", ":")) + "\n" for c in v3), encoding="utf-8", newline="\n")
        summary["predictions"] = {"path": p.relative_to(ROOT).as_posix(), "count": len(v3), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        out = ROOT / "data" / "eval" / f"rules_v3_{date.today():%Y%m%d}.json"
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: {s: v["f1"] for s, v in t.items()} for k, t in summary["scores"].items()}, ensure_ascii=False))
    print(json.dumps(summary["ablation_train24_f1_without"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
