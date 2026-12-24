"""정의의 판정 기준(`Definition.rule_json`) 초안. 지금은 중소기업 하나다.

원칙(기초 설계서 §474, 온톨로지 설계서 §660): 법령 기준 숫자는 기억으로 쓰지 않는다. 업종별 규모 기준은 수집한 별표 원문
(`data/지원사업_법령/별표.jsonl`, 중소기업기본법 시행령 별표 1·3)의 표를 행으로 풀어 만들고, 근거 조문은 원문 해시와 함께 남긴다.

초안이다(`status=draft`, `needs_review=true`). 판정 해석은 팀이 정한다(`docs/architecture/RULES_판정_정규화_검토목록_v0.1.md` §5 E-1~E-5).
평가기는 검수 정답의 기업 유형 조건(`business_type` = 중소기업)에만 이 기준을 쓴다. 프로필에 `sme_facts`가 없으면 UNKNOWN이다.
검수 조건은 soft라 불충족이어도 NOT_ELIGIBLE을 만들지 않는다. 구조화 필드 조건 중 중소기업을 가리키는 것은 0개다.

사용: python tools/graphrag/definition_rules.py   -> data/graph/definition_rules.json (기준 초안과 별표 행 점검 결과)
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from graphrag.concepts_laws import LAW_DIR, _jsonl, sha  # noqa: E402

SAT, UNSAT, UNK = "SATISFIED", "UNSATISFIED", "UNKNOWN"
DECREE = "중소기업기본법 시행령"
ASSET_LIMIT_EOK = 5000  # 시행령 제3조제1항제1호나목 "자산총액이 5천억원 미만". 아래 rule에서 조문 원문에 이 문구가 있는지 검사한다
ASSET_PHRASE = "자산총액이 5천억원 미만일 것"
_ITEM = re.compile(r"^\s*(\d+)\.\s*(.*)$")
_LIMIT = re.compile(r"([\d,]+)억원\s*이하")
_CODE = re.compile(r"^([A-Z]\d*)(?:\(([A-Z]\d+)\s*제외\))?$")


def appendix(table_no: str) -> dict:
    rows = [r for r in _jsonl(LAW_DIR / "별표.jsonl") if r.get("doc_name") == DECREE and r.get("table_no") == table_no]
    if len(rows) != 1:
        raise ValueError(f"{DECREE} 별표 {table_no}가 {len(rows)}개")
    return rows[0]


def parse_size_table(text: str) -> list[dict]:
    """별표 1·3의 상자 표를 행으로 푼다. 규모 기준 칸은 묶음(가로줄 ┼ 두 개로 끊긴 구간)의 첫 행에만 있으므로 묶음 단위로 나눠 준다."""
    groups: list[dict] = [{"items": [], "limit": None}]
    for line in text.splitlines():
        if line.startswith("├") and line.count("┼") == 2:  # 세 칸을 모두 끊는 줄 = 새 묶음
            groups.append({"items": [], "limit": None})
            continue
        m = _LIMIT.search(line)
        if m and line.startswith(("├", "│")):
            groups[-1]["limit"] = int(m.group(1).replace(",", ""))
        if not line.startswith("│"):
            continue
        cells = [c.strip() for c in line.strip("│").split("│")]
        if len(cells) != 3 or cells[0].startswith("해당 기업"):
            continue
        it = _ITEM.match(cells[0])
        if it:
            groups[-1]["items"].append({"no": int(it.group(1)), "industry": it.group(2), "code": cells[1]})
        elif groups[-1]["items"]:  # 업종 이름·분류기호가 두 줄에 걸친 경우
            last = groups[-1]["items"][-1]
            last["industry"] += cells[0]
            last["code"] += cells[1]
    rows = []
    for g in groups:
        for it in g["items"]:
            m = _CODE.match(it["code"].replace(" ", ""))
            if not m or g["limit"] is None:
                raise ValueError(f"별표 행을 풀지 못함: {it} limit={g['limit']}")
            rows.append({"no": it["no"], "industry": it["industry"], "ksic": m.group(1), "ksic_excluded": m.group(2),
                         "max_avg_sales_eok": g["limit"]})
    return sorted(rows, key=lambda r: r["no"])


def match_industry(rows: list[dict], ksic: str) -> list[dict]:
    """한국표준산업분류 코드(예: C2811, J58, F) -> 맞는 별표 행. 가장 긴 접두 코드가 이긴다(E36이 E보다 먼저)."""
    k = ksic.strip().upper() if isinstance(ksic, str) else ''
    if not re.fullmatch(r'[A-U](?:[0-9]{2,5})?', k):
        return []
    hits = [r for r in rows if k.startswith(r["ksic"]) and not (r["ksic_excluded"] and k.startswith(r["ksic_excluded"]))]
    if not hits:
        return []
    best = max(len(r["ksic"]) for r in hits)
    return [r for r in hits if len(r["ksic"]) == best]


def _notes(text: str) -> str:
    return text[text.index("비고"):] if "비고" in text else ""


def sme_rule() -> dict:
    """중소기업 판정 기준 초안. 숫자는 별표·조문 원문에서 읽고, 읽은 원문의 해시를 남긴다."""
    t1, t3 = appendix("0001"), appendix("0003")
    arts = {r["article_no"]: r for r in _jsonl(LAW_DIR / "조문.jsonl") if r.get("doc_name") == DECREE and r.get("level") == "article"}
    a3 = arts["3"]["text"]
    if ASSET_PHRASE not in a3:
        raise ValueError("시행령 제3조 원문에서 자산총액 기준 문구를 찾지 못함")
    n1, n3 = _notes(t1["text"]), _notes(t3["text"])
    return {
        "rule_id": "RULE:중소기업:v0.1", "term": "중소기업", "status": "draft", "needs_review": True, "checked_at": "2026-11-26",
        "basis": [
            {"law": "중소기업기본법", "article": "제2조 제1항~제3항"},
            {"law": DECREE, "article": "제3조", "text_hash": sha(a3), "effective": arts["3"]["effective"]},
            {"law": DECREE, "article": "제8조", "text_hash": sha(arts["8"]["text"])},
            {"law": DECREE, "appendix": "별표 1", "title": t1["title"], "text_hash": sha(t1["text"]), "effective": t1["effective"]},
            {"law": DECREE, "appendix": "별표 3", "title": t3["title"], "text_hash": sha(t3["text"]), "effective": t3["effective"]},
        ],
        # 법 제2조제1항제1호(영리기업) 경로만 숫자로 판정한다. 제2호~제5호(사회적기업·협동조합 등)와 독립성·공시대상기업집단은 입력이 있어야 본다
        "logic": {"op": "AND", "children": [
            {"id": "S1", "fact": "avg_sales_eok", "by": "main_industry_ksic", "op": "LTE", "table": "size_table", "basis": "시행령 제3조제1항제1호가목, 별표 1"},
            {"id": "S2", "fact": "total_assets_eok", "op": "LT", "value": ASSET_LIMIT_EOK, "basis": "시행령 제3조제1항제1호나목"},
            {"id": "S3", "fact": "independence_ok", "op": "EQ", "value": True, "basis": "법 제2조제1항제1호나목, 시행령 제3조제1항제2호"},
            {"id": "S4", "fact": "disclosure_group_member", "op": "EQ", "value": False, "basis": "법 제2조제1항 단서(공시대상기업집단)"},
        ]},
        # 사회적기업·협동조합 등도 규모·자산 기준(시행령 제3조제1항제1호)은 같다(제3조제2항제1호, 제3항~제5항이 제2항 준용). 다른 것은 독립성 기준(S3)이다
        "alternatives": [{"id": "ALT1", "text": "사회적기업·협동조합 등(법 제2조제1항제2호~제5호, 시행령 제3조제2항~제5항). S1·S2는 같고 S3 대신 제3조제1항제2호나목만 본다",
                          "evaluable": "input_only"}],
        "grace": {"text": "규모가 커져 중소기업이 아니게 된 다음 연도부터 5년간 중소기업으로 본다(법 제2조제3항, 제외 사유 시행령 제9조)",
                  "fact": "in_grace_period", "evaluable": "input_only"},
        "size_table": parse_size_table(t1["text"]),
        "size_table_notes": n1,
        "small_table": parse_size_table(t3["text"]),
        "small_table_notes": n3,
        "special_cases": [  # 별표 비고 2: 분류기호 안의 일부 품목만 기준이 달라 코드만으로는 정할 수 없다
            {"ksic": "C30393", "max_avg_sales_eok": 1500, "partial": False, "source": "별표 1 비고 2"},
            {"ksic": "C31202", "max_avg_sales_eok": 1500, "partial": True, "item": "철도 차량용 의자 제조업", "source": "별표 1 비고 2"},
            {"ksic": "C31322", "max_avg_sales_eok": 1500, "partial": True, "item": "항공기용 의자 제조업", "source": "별표 1 비고 2"},
        ],
        "small_special_cases": [  # 별표 3 비고 2
            {"ksic": "C31202", "max_avg_sales_eok": 120, "partial": True, "item": "철도 차량용 의자 제조업", "source": "별표 3 비고 2"},
            {"ksic": "C31322", "max_avg_sales_eok": 120, "partial": True, "item": "항공기용 의자 제조업", "source": "별표 3 비고 2"},
        ],
        "units": {"avg_sales_eok": "억원(평균매출액등, 시행령 제7조 산정)", "total_assets_eok": "억원(직전 사업연도 말 자산총계, 시행령 제7조의2)"},
    }


def _special(rule: dict, ksic: str) -> dict | None:
    k = ksic.strip().upper()
    return next((s for s in rule["special_cases"] if k.startswith(s["ksic"])), None)


def _sales_step(industry: str, limit: float, sales: float, margin: float) -> tuple[str, str]:
    """매출 기준 비교. E-2 ②: 기준의 ±margin 안이면 산정 방식·기준일 차이로 결과가 바뀔 수 있어 UNKNOWN이다."""
    if margin and abs(sales - limit) <= limit * margin:
        return UNK, f"{industry} {limit:,}억원 이하, 입력 {sales:g}억원은 기준의 ±{margin:.0%} 안이라 확인 필요(E-2)"
    return (SAT if sales <= limit else UNSAT), f"{industry} {limit:,}억원 이하, 입력 {sales:g}억원"


def evaluate_sme(rule: dict, facts: dict, sales_margin: float = 0.05) -> dict:
    """사업자 사실(facts) -> 중소기업 여부 3값. 모르는 값은 UNKNOWN이고, '제한 없음'으로 바꾸지 않는다.

    facts: main_industry_ksic(str), avg_sales_eok(float), total_assets_eok(float), independence_ok(bool),
           disclosure_group_member(bool), in_grace_period(bool). 없으면 입력하지 않은 것이다.
    sales_margin: 매출 기준 경계(E-2 ②, 기본 ±5%). 0이면 '이하'를 그대로 비교한다.
    """
    steps = []
    def valid_number(value):
        try:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
        except OverflowError:
            return False

    k, sales = facts.get("main_industry_ksic"), facts.get("avg_sales_eok")
    k = k.strip().upper() if isinstance(k, str) else ''
    if not re.fullmatch(r'[A-U](?:[0-9]{2,5})?', k) or not valid_number(sales):
        steps.append(("S1", UNK, "주된 업종 코드 또는 평균매출액등이 없거나 유효하지 않음"))
    else:
        sp = _special(rule, k)
        rows = match_industry(rule["size_table"], k)
        if sp and sp["partial"]:
            steps.append(("S1", UNK, f"{k}는 별표 1 비고 2에 따라 {sp['item']}만 기준이 다름. 코드만으로 정할 수 없음"))
        elif sp:
            steps.append(("S1", *_sales_step(f"{k} 비고 2 기준", sp["max_avg_sales_eok"], sales, sales_margin)))
        elif len({r["max_avg_sales_eok"] for r in rows}) != 1:
            steps.append(("S1", UNK, f"업종 코드 {k}를 별표 1 행에 대응시키지 못함(별표에 없는 업종은 UNKNOWN, E-1)"))
        else:
            r = rows[0]
            steps.append(("S1", *_sales_step(f"{r['industry']}({r['ksic']})", r["max_avg_sales_eok"], sales, sales_margin)))
    a = facts.get("total_assets_eok")
    steps.append(("S2", UNK, "자산총액 미입력 또는 유효하지 않은 값") if not valid_number(a) else
                 ("S2", SAT if a < ASSET_LIMIT_EOK else UNSAT, f"자산총액 {a:g}억원, 기준 {ASSET_LIMIT_EOK:,}억원 미만"))
    ind = facts.get("independence_ok")
    ind = ind if isinstance(ind, bool) else None
    steps.append(("S3", UNK if ind is None else (SAT if ind else UNSAT), "독립성 기준(관계기업·대기업 출자) " + ("미입력" if ind is None else "입력값")))
    grp = facts.get("disclosure_group_member")
    grp = grp if isinstance(grp, bool) else None
    steps.append(("S4", UNK if grp is None else (UNSAT if grp else SAT), "공시대상기업집단 소속 " + ("미입력" if grp is None else ("예" if grp else "아니오"))))
    st = [s for _, s, _ in steps]
    status = UNSAT if UNSAT in st else (SAT if all(s == SAT for s in st) else UNK)
    if status == UNSAT and facts.get("in_grace_period") is True and grp is not True:
        status, steps = UNK, steps + [("GRACE", UNK, "유예기간(법 제2조제3항) 입력. 시행령 제9조 제외 사유 확인 필요")]
    return {"status": status, "steps": [{"id": i, "status": s, "reason": r} for i, s, r in steps], "rule_id": rule["rule_id"]}


RULES_FILE = Path(__file__).resolve().parents[2] / "data" / "graph" / "definition_rules.json"
_CACHE: dict[tuple[str, str], tuple[tuple[int, int], dict | None]] = {}


def _valid_rule(rule) -> bool:
    """실행에 필요한 필드·행·수치 형식만 확인한다. 법적 유효성을 인증하는 검사가 아니다."""
    def number(value):
        try:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
        except OverflowError:
            return False

    def code(value):
        return isinstance(value, str) and bool(re.fullmatch(r'[A-U](?:[0-9]{2,5})?', value))

    if not isinstance(rule, dict) or not isinstance(rule.get('rule_id'), str) or not rule['rule_id'].strip():
        return False
    rows, specials = rule.get('size_table'), rule.get('special_cases')
    if not isinstance(rows, list) or not rows or not isinstance(specials, list):
        return False
    for row in rows:
        if (not isinstance(row, dict) or not code(row.get('ksic'))
                or not number(row.get('max_avg_sales_eok'))
                or not isinstance(row.get('industry'), str)
                or 'ksic_excluded' not in row
                or (row['ksic_excluded'] is not None and not code(row['ksic_excluded']))):
            return False
    for special in specials:
        if (not isinstance(special, dict) or not code(special.get('ksic'))
                or not number(special.get('max_avg_sales_eok'))
                or not isinstance(special.get('partial'), bool)
                or (special['partial'] and not isinstance(special.get('item'), str))):
            return False
    return True


def load_rule(def_id: str = "DEF:중소기업", path: Path = RULES_FILE) -> dict | None:
    """저장한 판정 기준(`run()`이 만든 파일)을 읽는다. 별표 원문 없이도 평가할 수 있게 파일을 쓴다. 없으면 None."""
    path = Path(path)
    key = (os.path.abspath(path), def_id)  # resolve()는 부를 때마다 디스크를 봐서 판정마다 수천 번 부르면 느리다
    try:
        stat = path.stat()
        version = (stat.st_mtime_ns, stat.st_size)
        cached = _CACHE.get(key)
        if cached and cached[0] == version:
            return cached[1]
        rule = json.loads(path.read_text(encoding="utf-8")).get(def_id)
        if rule is not None and not _valid_rule(rule):
            raise ValueError('판정 기준의 필드·행·수치가 유효하지 않음')
    except (OSError, ValueError, AttributeError):
        _CACHE.pop(key, None)
        return None  # 없는 파일·갱신 중 깨진 파일은 이전 기준으로 확정하지 않는다.
    _CACHE[key] = (version, rule)
    return rule


def run() -> dict:
    rule = sme_rule()
    out = Path(__file__).resolve().parents[2] / "data" / "graph" / "definition_rules.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"DEF:중소기업": rule}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"size_rows": len(rule["size_table"]), "small_rows": len(rule["small_table"]),
            "size_limits": sorted({r["max_avg_sales_eok"] for r in rule["size_table"]}, reverse=True),
            "small_limits": sorted({r["max_avg_sales_eok"] for r in rule["small_table"]}, reverse=True), "out": str(out)}


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
