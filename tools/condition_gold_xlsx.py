"""조건 정답 검수 엑셀 → 검수 패킷 JSONL(condition_review.jsonl · logic_review.jsonl).

엑셀 양식: 시트 '공고(20)'·'조건'·'예외·우대', 2행에 JSONL 필드 이름(검수_조건정답셋_평가20_*.xlsx).
- 근거 위치(start·end)와 gold ID는 엑셀 수식 값을 믿지 않고 원본 JSONL의 source_text에서 다시 계산한다.
- 논리식은 조건 번호(C1, C2…)와 AND·OR·NOT·괄호로 쓴다. 여러 뿌리는 ';'로 나눈다. 같은 연산자 연쇄는 하나의 그룹으로 편다.
- '미확정' 논리식은 그룹을 NEEDS_REVIEW로 두고 unresolved_relations에 사유를 남긴다.
- 조건 검수 상태가 REJECTED인 행은 정답에서 뺀다.

먼저 원본을 바꾸지 않고 임시 폴더에 써서 tools/ingest_condition_gold_reviews.py의 검증을 그대로 돌린다.
--write를 줄 때만 원본 JSONL과 읽기용 CSV(condition_review.csv · logic_review.csv)를 덮어쓴다(검증을 통과한 경우에만).
같은 엑셀로 다시 돌려도 revision_history에 기록이 쌓이지 않는다.

사용:
  python tools/condition_gold_xlsx.py --xlsx <검수 엑셀> --root data/goldsets/conditions/v1/20261126_balanced --split evaluation
  python tools/condition_gold_xlsx.py --xlsx <검수 엑셀> --root ... --split evaluation --write
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from build_condition_gold_review import write_csv  # noqa: E402
from ingest_condition_gold_reviews import make_id, read_jsonl, validate_review_packets, write_jsonl  # noqa: E402

# 읽기용 CSV 열(build_condition_gold_review.py와 같음). JSONL이 기준이고 CSV는 --write 때 함께 다시 쓴다
CSV_COLUMNS = {
    "evaluation": (
        ["notice_id", "source_system", "source_field", "source_text", "provided_text_scope", "source_text_completeness",
         "gold_conditions", "missed_condition_candidates", "review_status", "adjudication_status", "reviewer",
         "reviewed_at", "review_comment"],
        ["notice_id", "source_system", "source_text", "condition_gold_ids", "gold_logic_roots", "gold_exceptions",
         "gold_benefits", "unresolved_relations", "review_status", "adjudication_status", "reviewer", "reviewed_at",
         "review_comment"]),
    "development": (
        ["notice_id", "source_system", "source_field", "source_text", "existing_candidates", "gold_conditions",
         "missed_condition_candidates", "candidate_alignments", "review_status", "adjudication_status", "reviewer",
         "reviewed_at", "review_comment"],
        ["notice_id", "source_system", "source_text", "existing_condition_candidates", "existing_logic_roots",
         "existing_relation_candidates", "existing_qualifier_candidates", "condition_gold_ids", "gold_logic_roots",
         "gold_exceptions", "gold_benefits", "unresolved_relations", "review_status", "adjudication_status", "reviewer",
         "reviewed_at", "review_comment"]),
}

DEFAULT_ROOT = ROOT / "data/goldsets/conditions/v1/20261126_balanced"
KST = timezone(timedelta(hours=9))
SHEET_NOTICE, SHEET_COND, SHEET_EXTRA = "공고(20)", "조건", "예외·우대"
LOGIC_FIXED, LOGIC_OPEN, LOGIC_SINGLE = "확정", "미확정", "해당 없음(조건 1개)"


class SheetError(ValueError):
    pass


# ---------- 엑셀 읽기 ----------
def _sheet_rows(ws) -> list[dict[str, Any]]:
    """2행의 필드 이름으로 3행부터 읽는다. 같은 이름이 여러 번이면 첫 칸을 쓴다."""
    keys: dict[str, int] = {}
    for col in range(1, ws.max_column + 1):
        k = ws.cell(2, col).value
        if isinstance(k, str) and k.strip() and k not in keys:
            keys[k.strip()] = col
    out = []
    for r in range(3, ws.max_row + 1):
        row = {k: ws.cell(r, c).value for k, c in keys.items()}
        row["_row"] = r
        out.append(row)
    return out


def _text(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip() if not isinstance(v, str) else v.strip()
    return s or None


def _find_sheet(wb, prefix: str):
    for name in wb.sheetnames:
        if name.startswith(prefix):
            return wb[name]
    raise SheetError(f"시트 '{prefix}'를 찾지 못했습니다")


def read_workbook(path: Path) -> dict[str, Any]:
    from openpyxl import load_workbook

    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(path, data_only=True)
    return {"notices": _sheet_rows(_find_sheet(wb, "공고")), "conditions": _sheet_rows(wb[SHEET_COND]),
            "extras": _sheet_rows(wb[SHEET_EXTRA])}


# ---------- 값 변환 ----------
def parse_value(raw: Any, value_type: str) -> Any:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if value_type == "NUMBER":
        try:
            d = Decimal(str(raw).strip())
        except InvalidOperation as e:
            raise SheetError(f"숫자가 아닙니다: {raw!r}") from e
        return int(d) if d == d.to_integral_value() else float(d)
    if value_type == "ARRAY":
        return [x.strip() for x in str(raw).split(",") if x.strip()]
    if value_type == "BOOLEAN":
        s = str(raw).strip().upper()
        if s not in {"TRUE", "FALSE"}:
            raise SheetError(f"TRUE/FALSE가 아닙니다: {raw!r}")
        return s == "TRUE"
    if value_type == "RANGE":
        parts = re.split(r"\s*[~～]\s*", str(raw).strip())
        if len(parts) != 2:
            raise SheetError(f"범위는 '최소~최대'로 씁니다: {raw!r}")
        return {"min": parse_value(parts[0], "NUMBER") if parts[0] else None,
                "max": parse_value(parts[1], "NUMBER") if parts[1] else None}
    if value_type == "OBJECT":
        try:
            return json.loads(str(raw))
        except ValueError as e:
            raise SheetError(f"OBJECT 값은 JSON으로 씁니다: {raw!r}") from e
    if value_type == "NULL":
        return None
    return raw if isinstance(raw, (int, float)) and value_type == "UNKNOWN" else str(raw).strip()


def parse_bool(raw: Any) -> bool | None:
    if isinstance(raw, bool):
        return raw
    s = _text(raw)
    if s is None:
        return None
    if s.upper() in {"TRUE", "FALSE"}:
        return s.upper() == "TRUE"
    raise SheetError(f"구조화 가능은 TRUE/FALSE입니다: {raw!r}")


def to_iso(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return (raw if raw.tzinfo else raw.replace(tzinfo=KST)).isoformat()
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, tzinfo=KST).isoformat()
    s = str(raw).strip()
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as e:
        raise SheetError(f"검수일은 YYYY-MM-DD로 씁니다: {raw!r}") from e
    return (d if d.tzinfo else d.replace(tzinfo=KST)).isoformat()


def span(source: str, raw: str, where: str, warnings: list[str]) -> tuple[int, int]:
    n = source.count(raw)
    if n == 0:
        raise SheetError(f"{where}: 근거 문구가 원문에 없습니다: {raw!r}")
    if n > 1:
        warnings.append(f"{where}: 근거 문구가 원문에 {n}번 있어 첫 번째 위치를 씁니다: {raw!r}")
    start = source.find(raw)
    return start, start + len(raw)


# ---------- 논리식 ----------
TOKEN = re.compile(r"\s*(C\d+|AND|OR|NOT|\(|\)|;)", re.IGNORECASE)


def tokenize(expr: str) -> list[str]:
    tokens, pos = [], 0
    expr = expr.strip()
    while pos < len(expr):
        m = TOKEN.match(expr, pos)
        if not m:
            raise SheetError(f"논리식을 읽을 수 없습니다(위치 {pos}): {expr!r}")
        tokens.append(m.group(1).upper())
        pos = m.end()
    return tokens


def parse_logic(expr: str) -> list[dict[str, Any]]:
    """'C1 AND (C2 OR C3); C4' → 뿌리 목록. 노드는 {'ref': 'C1'} 또는 {'op': 'AND', 'children': [...]}. 우선순위 NOT > AND > OR."""
    tokens = tokenize(expr)
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else None

    def take(expected=None):
        nonlocal pos
        t = peek()
        if t is None or (expected and t != expected):
            raise SheetError(f"논리식 문법 오류({expected or '토큰'} 필요): {expr!r}")
        pos += 1
        return t

    def chain(op, sub):
        items = [sub()]
        while peek() == op:
            take(op)
            items.append(sub())
        if len(items) == 1:
            return items[0]
        flat = []
        for it in items:
            flat.extend(it["children"] if it.get("op") == op and not it.get("paren") else [it])
        return {"op": op, "children": flat}

    def atom():
        t = peek()
        if t == "NOT":
            take("NOT")
            return {"op": "NOT", "children": [atom()]}
        if t == "(":
            take("(")
            node = chain("OR", lambda: chain("AND", atom))
            take(")")
            return {**node, "paren": True} if "op" in node else node
        if t and t.startswith("C"):
            take()
            return {"ref": t}
        raise SheetError(f"논리식 문법 오류: {expr!r}")

    roots = []
    while True:
        roots.append(chain("OR", lambda: chain("AND", atom)))
        if peek() == ";":
            take(";")
            continue
        break
    if peek() is not None:
        raise SheetError(f"논리식 끝에 남는 토큰이 있습니다: {expr!r}")
    return roots


def to_expression(node: dict[str, Any], ids: dict[str, str], nid: str, status: str, counter: list[int]) -> dict[str, Any]:
    if "ref" in node:
        if node["ref"] not in ids:
            raise SheetError(f"{nid}: 논리식의 {node['ref']}가 조건 시트에 없습니다(또는 REJECTED)")
        return {"node_type": "CONDITION_REF", "condition_id": ids[node["ref"]]}
    counter[0] += 1
    return {"node_type": "LOGICAL_GROUP", "group_id": f"{nid}#G{counter[0]}", "operator": node["op"],
            "children": [to_expression(c, ids, nid, status, counter) for c in node["children"]],
            "review_status": status, "evidence": None}


def referenced(node: dict[str, Any]) -> list[str]:
    return [node["ref"]] if "ref" in node else [r for c in node["children"] for r in referenced(c)]


# ---------- 합치기 ----------
def build(sheet: dict[str, Any], cond_rows: list[dict], logic_rows: list[dict], source_name: str,
          now: datetime | None = None) -> tuple[list[dict], list[dict], dict[str, Any]]:
    now = now or datetime.now(KST)
    warnings: list[str] = []
    notices = {_text(r.get("notice_id")): r for r in sheet["notices"] if _text(r.get("notice_id"))}
    conds_by: dict[str, list[dict]] = {}
    for r in sheet["conditions"]:
        nid = _text(r.get("notice_id"))
        if nid and (_text(r.get("raw_text")) or _text(r.get("condition_type"))):
            conds_by.setdefault(nid, []).append(r)
    extras_by: dict[str, list[dict]] = {}
    for r in sheet["extras"]:
        nid = _text(r.get("notice_id"))
        if nid and _text(r.get("raw_text")):
            extras_by.setdefault(nid, []).append(r)
    known = {r["notice_id"] for r in cond_rows}
    unknown = (set(notices) | set(conds_by) | set(extras_by)) - known
    if unknown:
        raise SheetError(f"원본 패킷에 없는 공고 ID: {sorted(unknown)}")

    logic_by = {r["notice_id"]: r for r in logic_rows}
    out_c, out_l = [], []
    stats = {"notices": 0, "verified_notices": 0, "gold_conditions": 0, "rejected_conditions": 0,
             "exceptions": 0, "benefits": 0, "unresolved_relations": 0}
    for row in cond_rows:
        nid, src = row["notice_id"], row["source_text"]
        stats["notices"] += 1
        n = notices.get(nid, {})
        if _text(n.get("source_text")) and n["source_text"].strip() != src.strip():
            warnings.append(f"{nid}: 엑셀 원문이 원본 JSONL과 다릅니다(원본 기준으로 계산)")
        adjud = _text(n.get("adjudication_status")) or "PENDING"
        reviewer, reviewed_at = _text(n.get("reviewer")), to_iso(n.get("reviewed_at"))
        done = adjud != "PENDING"
        if done and not (reviewer and reviewed_at):
            raise SheetError(f"{nid}: 검수 완료({adjud})인데 검수자·검수일이 없습니다")

        golds, ids = [], {}
        for r in conds_by.get(nid, []):
            where = f"조건 {r['_row']}행({nid} {r.get('(C1, C2…)') or ''})"
            label = _text(r.get("(C1, C2…)"))
            status = _text(r.get("review_status")) or "UNREVIEWED"
            if status == "REJECTED":
                stats["rejected_conditions"] += 1
                continue
            raw = r.get("raw_text")
            if not isinstance(raw, str) or not raw:
                raise SheetError(f"{where}: 근거 문구가 비어 있습니다")
            ctype = _text(r.get("condition_type"))
            if not ctype:
                raise SheetError(f"{where}: 조건 유형이 비어 있습니다")
            start, end = span(src, raw, where, warnings)
            vtype = _text(r.get("value_type")) or "UNKNOWN"
            dp = parse_bool(r.get("decision_possible"))
            if dp is None:
                warnings.append(f"{where}: 구조화 가능이 비어 있어 FALSE로 둡니다")
                dp = False
            if done and status != "VERIFIED":
                warnings.append(f"{where}: 공고는 검수 완료인데 조건 상태가 {status}입니다")
            gid = make_id(nid, ctype, start, end, raw)
            if label:
                if label in ids:
                    raise SheetError(f"{where}: 조건 번호 {label}가 같은 공고에 두 번 있습니다")
                ids[label] = gid
            golds.append({
                "gold_condition_id": gid, "condition_type": ctype, "category": _text(r.get("category")),
                "field": _text(r.get("field")), "applicability_scope": _text(r.get("applicability_scope")),
                "operator": _text(r.get("operator")), "value": parse_value(r.get("value"), vtype), "value_type": vtype,
                "unit": _text(r.get("unit")), "reference_date": _text(r.get("reference_date")),
                "reference_date_type": _text(r.get("reference_date_type")) or "UNKNOWN", "raw_text": raw,
                "source_field": row["source_field"], "evidence_reference": {"start_char": start, "end_char": end},
                "source_completeness": row.get("source_text_completeness", "UNKNOWN"), "decision_possible": dp,
                "review_status": status, "review_comment": _text(r.get("review_comment")), "matched_candidate_ids": []})
        if adjud == "CONFIRMED_NONE_IN_PROVIDED_TEXT" and golds:
            raise SheetError(f"{nid}: 조건 없음(CONFIRMED_NONE)인데 조건이 {len(golds)}개 있습니다")
        stats["gold_conditions"] += len(golds)
        stats["verified_notices"] += done

        comment = _text(n.get("review_comment"))
        # 같은 엑셀로 다시 돌려도 이력이 쌓이지 않게 이전 기록을 바꾼다
        history = [h for h in (row.get("revision_history") or [])
                   if not (h.get("action") == "XLSX_MERGE" and h.get("source_file") == source_name)]
        if done:
            history.append({"revised_at": now.isoformat(), "revised_by": reviewer, "action": "XLSX_MERGE",
                            "source_file": source_name})
        new_c = {**row, "gold_conditions": golds, "missed_condition_candidates": [], "candidate_alignments": [],
                 "review_status": "VERIFIED" if done else "UNREVIEWED", "adjudication_status": adjud,
                 "reviewer": reviewer if done else None, "reviewed_at": reviewed_at if done else None,
                 "revision_history": history, "review_comment": comment}
        out_c.append(new_c)

        # ----- 논리 -----
        lrow = logic_by[nid]
        expr = _text(n.get("gold_logic_roots"))
        lstate = _text(n.get("(논리 상태)"))
        roots, refs, unresolved = [], [], []
        if expr:
            group_status = "NEEDS_REVIEW" if lstate == LOGIC_OPEN else "VERIFIED" if done else "UNREVIEWED"
            parsed = parse_logic(expr)
            counter = [0]
            roots = [to_expression(p, ids, nid, group_status, counter) for p in parsed]
            refs = list(dict.fromkeys(ids[x] for p in parsed for x in referenced(p)))
        elif golds and adjud != "CONFIRMED_NONE_IN_PROVIDED_TEXT":
            if len(golds) == 1:
                roots, refs = [{"node_type": "CONDITION_REF", "condition_id": golds[0]["gold_condition_id"]}], [golds[0]["gold_condition_id"]]
            elif done:
                raise SheetError(f"{nid}: 조건이 {len(golds)}개인데 논리식이 비어 있습니다")
        if lstate == LOGIC_OPEN:
            reason = _text(n.get("unresolved_relations.reason"))
            if not reason:
                raise SheetError(f"{nid}: 논리 미확정인데 사유가 없습니다")
            spans = [g["evidence_reference"] for g in golds if g["gold_condition_id"] in refs] or \
                    [g["evidence_reference"] for g in golds]
            if not spans:
                raise SheetError(f"{nid}: 논리 미확정 사유를 붙일 조건이 없습니다")
            unresolved.append({"relation_id": f"{nid}#U1", "gold_condition_ids": refs,
                               "evidence_reference": {"start_char": min(s["start_char"] for s in spans),
                                                      "end_char": max(s["end_char"] for s in spans)},
                               "reason": reason, "review_comment": None})
            stats["unresolved_relations"] += 1
        used = set(refs)
        missing = [g["gold_condition_id"] for g in golds if g["condition_type"] != "PREFERENCE" and g["gold_condition_id"] not in used]
        if missing and roots:
            warnings.append(f"{nid}: 논리식에 없는 자격·제외 조건이 {len(missing)}개 있습니다")

        exceptions, benefits = [], []
        for r in extras_by.get(nid, []):
            where = f"예외·우대 {r['_row']}행({nid})"
            status = _text(r.get("review_status")) or "UNREVIEWED"
            if status == "REJECTED":
                continue
            raw = r["raw_text"]
            start, end = span(src, raw, where, warnings)
            targets = [t.strip().upper() for t in re.split(r"[,\s]+", _text(r.get("applies_to / applies_when")) or "") if t.strip()]
            bad = [t for t in targets if t not in ids]
            if bad:
                raise SheetError(f"{where}: 대상 조건 {bad}가 조건 시트에 없습니다(또는 REJECTED)")
            tids = [ids[t] for t in targets]
            kind = _text(r.get("(예외/우대)"))
            if kind == "예외":
                link = _text(r.get("linkage_status")) or ("LINKED" if tids else "UNRESOLVED")
                if link == "LINKED" and not tids:
                    raise SheetError(f"{where}: LINKED인데 대상 조건이 없습니다")
                exceptions.append({"raw_text": raw, "evidence_reference": {"start_char": start, "end_char": end},
                                   "applies_to_gold_ids": tids, "linkage_status": link, "review_status": status,
                                   "review_comment": _text(r.get("review_comment"))})
            elif kind == "우대":
                v = r.get("value")
                if isinstance(v, str):
                    try:
                        v = parse_value(v, "NUMBER")
                    except SheetError:
                        v = v.strip() or None
                benefits.append({"benefit_type": _text(r.get("benefit_type")) or "UNKNOWN", "value": v,
                                 "unit": _text(r.get("unit")), "raw_text": raw,
                                 "evidence_reference": {"start_char": start, "end_char": end},
                                 "applies_when_gold_ids": tids, "review_status": status,
                                 "review_comment": _text(r.get("review_comment"))})
            else:
                raise SheetError(f"{where}: 종류는 '예외' 또는 '우대'입니다")
        stats["exceptions"] += len(exceptions)
        stats["benefits"] += len(benefits)
        out_l.append({**lrow, "condition_gold_ids": refs, "gold_logic_roots": roots, "gold_exceptions": exceptions,
                      "gold_benefits": benefits, "unresolved_relations": unresolved,
                      "review_status": "VERIFIED" if done else "UNREVIEWED", "adjudication_status": adjud,
                      "reviewer": reviewer if done else None, "reviewed_at": reviewed_at if done else None,
                      "revision_history": history, "review_comment": comment})
    return out_c, out_l, {"stats": stats, "warnings": warnings}


def merge(xlsx: Path, root: Path, split: str, write: bool = False) -> dict[str, Any]:
    directory = root / split
    cond_rows = read_jsonl(directory / "condition_review.jsonl")
    logic_rows = read_jsonl(directory / "logic_review.jsonl")
    if {r.get("schema_version") for r in cond_rows} != {"1.0"}:
        raise SheetError("이 도구는 검수 패킷 v1.0만 다룹니다")
    out_c, out_l, info = build(read_workbook(xlsx), cond_rows, logic_rows, xlsx.name)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for name in ("development", "evaluation"):
            if (root / name / "condition_review.jsonl").exists():
                (tmp_root / name).mkdir()
                shutil.copy(root / name / "condition_review.jsonl", tmp_root / name / "condition_review.jsonl")
                shutil.copy(root / name / "logic_review.jsonl", tmp_root / name / "logic_review.jsonl")
        write_jsonl(tmp_root / split / "condition_review.jsonl", out_c)
        write_jsonl(tmp_root / split / "logic_review.jsonl", out_l)
        _, _, report = validate_review_packets(tmp_root, split)
    if write:
        write_jsonl(directory / "condition_review.jsonl", out_c)
        write_jsonl(directory / "logic_review.jsonl", out_l)
        cond_cols, logic_cols = CSV_COLUMNS[split]
        write_csv(directory / "condition_review.csv", out_c, cond_cols)
        write_csv(directory / "logic_review.csv", out_l, logic_cols)
    return {"written": write, "validation": report, **info}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xlsx", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--split", choices=["development", "evaluation"], required=True)
    ap.add_argument("--write", action="store_true", help="검증을 통과하면 원본 JSONL을 덮어쓴다")
    a = ap.parse_args(argv)
    try:
        result = merge(a.xlsx, a.root, a.split, a.write)
    except (SheetError, ValueError) as e:
        print(f"실패: {e}")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not a.write:
        print("미리보기만 했습니다. 원본에 쓰려면 --write를 붙이세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
