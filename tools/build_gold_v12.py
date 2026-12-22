"""조건 정답 v1.2 만들기: v1.1 정답(final30)을 고치지 않고, 표기 관례를 기계적으로 적용한 새 판을 따로 쓴다.

결정: 사용자 결정(2026-11-29, 팀 검토 전). 근거는 `docs/condition/DECISIONS_조건정답_v1.2_정책1.2.0_v0.1.md`.
적용하는 관례(조건마다 바뀐 것은 `v12_changes`에 남긴다):
  N1  범위 값: BETWEEN의 배열 [a, b] → {"lower": {a, 포함}, "upper": {b, 포함}}
  N3  필드 목록: field·category를 닫힌 목록 18개(configs/condition_field_map_v1.json)로. 원래 이름은 field_v11·category_v11
  S1  근거 앞 항목 기호("-", "○", "•", "※", "1.", "가.")와 공백을 뺀다
  S2  수량 조건(업력·나이·매출·인원) 근거 앞의 기준 시점 문구("공고일 기준", "… 기준으로", "… 현재")를 뺀다
  S3  수량 조건 근거 뒤의 일반 명사("기업", "의 기업", "인 기업", "초기 기업")를 뺀다
  N4  지역 값을 행정표준코드 현재 이름으로(강원도 → 강원특별자치도, 전라북도 → 전북특별자치도). 결정 시트 1-1 ①
  S4  유형·인증 조건 근거 끝의 괄호 단서("(비영리사업자 가능)")를 뺀다. 결정 시트 3-1 ①
  N5  사회적경제 기업(사회적기업·마을기업·자활기업과 그 예비) 기업 유형 → 인증(CERTIFICATION). 결정 시트 1-2 ①
  (N4·S4·N5는 사용자 결정 2026-12-01, 팀 검토 전)
조건 ID·논리 정답은 그대로다(근거 범위만 바뀌므로 논리 구조는 같다).

사용: python tools/build_gold_v12.py [--check]
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_recall_analysis as ra  # noqa: E402
from graphrag.social_economy import social_economy_field  # noqa: E402

SRC = ROOT / "data/goldsets/conditions/v1.1/20261126/final30/development"
OUT = ROOT / "data/goldsets/conditions/v1.2/20261129/final30/development"
QUANT = {"BUSINESS_AGE", "APPLICANT_AGE", "REVENUE", "EMPLOYEE_COUNT"}  # 닫힌 목록 기준
BULLET_RE = re.compile(r"^(?:[-–○●•▪◦※ㆍ·]|\d{1,2}[.)]|[가-하][.)])\s*")
REFDATE_RE = re.compile(r"^.{0,60}(?:기준\s*으로|기준|현재)\s+(?=\S)")  # 가장 뒤의 기준 시점 표시까지
TRAIL_RE = re.compile(r"(이내|이하|미만|이상|초과|경과|지나지\s*아니한\*?)(?:\s*(?:의|인))?\s*(?:초기\s*)?(?:기업|사업자)$")
QUANT_HINT = re.compile(r"\d")
TERM_FIELDS = {"BUSINESS_TYPE", "CERTIFICATION"}  # S4를 쓰는 필드(닫힌 목록 기준)
TRAIL_PAREN_RE = re.compile(r"(?<=[^\s(（])\s*[(（][^()（）]{1,40}[)）]$")
OLD_REGION_NAMES = {"강원도": "강원특별자치도", "전라북도": "전북특별자치도"}
REGION_FIELDS = {"BUSINESS_LOCATION", "APPLICANT_ADDRESS"}


def _span(text: str, s: int, e: int) -> tuple[int, int, list[str]]:
    changes = []
    seg = text[s:e]
    m = BULLET_RE.match(seg)
    if m and m.end() < len(seg):
        s += m.end()
        changes.append("S1")
    return s, e, changes


def respan(text: str, s: int, e: int, field: str | None) -> tuple[int, int, list[str]]:
    s, e, changes = _span(text, s, e)
    if field in QUANT:
        seg = text[s:e]
        m = REFDATE_RE.match(seg)
        if m and QUANT_HINT.search(seg[m.end():]):
            s += m.end()
            changes.append("S2")
        seg = text[s:e]
        m = TRAIL_RE.search(seg)
        if m:
            e = s + m.end(1)
            changes.append("S3")
    if field in TERM_FIELDS:
        m = TRAIL_PAREN_RE.search(text[s:e])
        if m:
            e = s + m.start()
            changes.append("S4")
    while s < e and text[s].isspace():
        s += 1
    while e > s and text[e - 1].isspace():
        e -= 1
    return s, e, changes


def convert(row: dict, fm: dict[str, str]) -> tuple[dict, list[dict]]:
    out, log = copy.deepcopy(row), []
    text = out["source_text"]
    for c in out["gold_conditions"]:
        changes = []
        if c.get("operator") == "BETWEEN" and isinstance(c.get("value"), list):
            c["value"] = ra.n1_range(c["value"])
            c["value_type"] = "RANGE"
            changes.append("N1")
        if c.get("field"):
            new = fm.get(c["field"], fm["__default__"])
            if (new, new) != (c["field"], c.get("category")):
                c["field_v11"], c["category_v11"] = c["field"], c.get("category")
                c["field"] = c["category"] = new
                changes.append("N3")
        new = social_economy_field(c.get("field"), c.get("value"))
        if new != c.get("field"):
            c.setdefault("field_v11", c["field"])
            c.setdefault("category_v11", c.get("category"))
            c["field"] = c["category"] = new
            changes.append("N5")
        if c.get("field") in REGION_FIELDS:
            v = c.get("value")
            new_v = [OLD_REGION_NAMES.get(x, x) for x in v] if isinstance(v, list) else OLD_REGION_NAMES.get(v, v)
            if new_v != v:
                c["value_v11"], c["value"] = v, new_v
                changes.append("N4")
        ref = c.get("evidence_reference") or {}
        if ref.get("start_char") is not None and ref.get("end_char") is not None:
            s, e, span_changes = respan(text, ref["start_char"], ref["end_char"], c.get("field"))
            if (s, e) != (ref["start_char"], ref["end_char"]):
                before = text[ref["start_char"]:ref["end_char"]]
                c["evidence_reference"] = {**ref, "start_char": s, "end_char": e}
                c["raw_text"] = text[s:e]
                for er in c.get("evidence_references") or []:
                    if er.get("role") == "PRIMARY" and (er.get("start_char"), er.get("end_char")) == (ref["start_char"], ref["end_char"]):
                        er.update({"start_char": s, "end_char": e, "evidence_text": text[s:e]})
                changes += span_changes
                log.append({"gold_condition_id": c["gold_condition_id"], "before": before, "after": text[s:e]})
        if changes:
            c["v12_changes"] = changes
    out["evaluation_version"] = "1.2"
    return out, log


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build(src: Path = SRC, out: Path = OUT, write: bool = True) -> dict:
    fm = ra.field_map()
    rows = [json.loads(x) for x in (src / "reviewed_condition_gold.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    new_rows, span_log, counts = [], [], {}
    for r in rows:
        nr, log = convert(r, fm)
        new_rows.append(nr)
        span_log += [{"notice_id": r["notice_id"], **x} for x in log]
        for c in nr["gold_conditions"]:
            for ch in c.get("v12_changes", []):
                counts[ch] = counts.get(ch, 0) + 1
    manifest = {"version": "1.2", "created_at": date.today().isoformat(),
                "status": "사용자 결정(2026-11-29, N4·S4·N5는 2026-12-01, 팀 검토 전). v1.1을 기계적으로 바꾼 판이며 사람 재검수는 하지 않았다",
                "source": {"dir": src.relative_to(ROOT).as_posix(), "reviewed_condition_gold.jsonl": sha(src / "reviewed_condition_gold.jsonl"),
                           "reviewed_logic_gold.jsonl": sha(src / "reviewed_logic_gold.jsonl")},
                "field_map": ra.FIELD_MAP.relative_to(ROOT).as_posix(), "transforms": ["N1", "N3", "S1", "S2", "S3", "N4", "S4", "N5"],
                "notices": len(new_rows), "conditions": sum(len(r["gold_conditions"]) for r in new_rows),
                "changed_conditions_by_transform": counts, "span_changes": span_log,
                "decisions": "docs/condition/DECISIONS_조건정답_v1.2_정책1.2.0_v0.1.md"}
    if write:
        out.mkdir(parents=True, exist_ok=True)
        (out / "reviewed_condition_gold.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new_rows),
                                                          encoding="utf-8", newline="\n")
        (out / "reviewed_logic_gold.jsonl").write_bytes((src / "reviewed_logic_gold.jsonl").read_bytes())
        manifest["files"] = {n: sha(out / n) for n in ("reviewed_condition_gold.jsonl", "reviewed_logic_gold.jsonl")}
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="쓰지 않고 바뀌는 것만 본다")
    a = ap.parse_args(argv)
    m = build(write=not a.check)
    print(json.dumps({k: m[k] for k in ("notices", "conditions", "changed_conditions_by_transform")}, ensure_ascii=False))
    for x in m["span_changes"]:
        print(f"  {x['notice_id'][-6:]} {x['before']!r} -> {x['after']!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
