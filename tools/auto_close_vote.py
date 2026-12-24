"""공고 단위 자동 처리(tools/auto_close.py)에 '여러 번 읽고 합의'를 더한다. 로컬 실험, 운영에서 부르지 않는다.

같은 모델도 읽을 때마다 필수·논리를 다르게 적어 '신청 불가'가 흔들린다. 그래서
1. 초안을 여러 벌 받아, 필수(OR를 거치지 않는) 자리에 **읽을 때마다 같은 값**이 나온 조건만 판정에 쓴다. 9B·규칙과의 일치와 원문 대조는 그대로 거친다.
2. 지역 이름에 다른 말이 붙어 못 읽은 값('도내 본사')은, 규칙이 같은 자리에서 읽은 지역으로 바꾼다.
3. 도와 그 안의 시·군처럼 한쪽이 다른 쪽을 담는 지역은 서로 어긋난 값으로 보지 않는다.
4. 유형을 여럿 나열한 공고는 유형만 쓰지 않는다(지역·나이까지 버리지 않는다).
나머지 조건은 원문 근거만 남긴 '모름'이고 '신청 가능'은 내지 않는다.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone

from tools import auto_close as ac
from tools import auto_review as ar
from tools import source_check

# 뽑힌 뒤 지킬 일. 지금 그 지역에 없어도 된다
KEEP_LATER = re.compile(r"(?:창업|선정|협약|입주|지원)\s*후.{0,30}유지|유지\s*(?:가|이)?\s*(?:가능|할\s*수)|유지\s*(?:하여야|해야)")
GWANGJU_METRO = re.compile(r"광주광역시|전남광주|\[광주\]")
GWANGJU_GYEONGGI = re.compile(r"경기도|\[경기\]|경기\s*광주")


def settle_gwangju(row: dict, recs: list[dict | None]) -> tuple[dict, list[dict | None]]:
    """'광주시'는 두 곳이다. 제목과 본문에 한쪽 단서만 있으면 그 이름으로 바꾸고, 아니면 그대로 두어 모름으로 남긴다."""
    text = f"{(row.get('notice_meta') or {}).get('title') or row.get('title') or ''}\n{row['source_text']}"
    old, gg = GWANGJU_METRO.search(text), GWANGJU_GYEONGGI.search(text)
    if not re.search(r"광주시", text) or bool(old) == bool(gg):
        return row, recs
    name = "광주광역시" if old else "경기도 광주시"

    def fix(v):
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        return [fix(x) for x in v] if isinstance(v, list) else name if isinstance(v, str) and v.strip() == "광주시" else v

    def conds(cs: list[dict]) -> list[dict]:
        return [{**c, "value": fix(c.get("value"))} if ar.group(ac.as_candidate(c) if "field" in c else c) == "LOCATION" else c for c in cs]
    return ({**row, "prefill_candidates": conds(row.get("prefill_candidates") or [])},
            [{**r, "row": {**r["row"], "gold_conditions": conds(r["row"]["gold_conditions"])}} if r and r.get("row") else r for r in recs])


def read_region(c: dict, cands: list[dict]) -> dict:
    """초안이 지역 조건이라고 했지만 이름을 못 읽으면, 규칙이 같은 자리에서 읽은 지역 하나를 쓴다."""
    c = ac._clean_region(c)
    if c.get("field") != "BUSINESS_LOCATION" or c.get("operator") not in ("EQ", "IN") or ar.canon_values(ac.as_candidate(c)):
        return c
    here = {v for o in cands if o.get("extraction_method") == "rule" and ar.group(o) == "LOCATION" and o.get("condition_type") == c["condition_type"]
            and ar.overlaps(ar.span(o), ar.span(ac.as_candidate(c))) for v in ar.raw_values(o)}
    return {**c, "operator": "IN", "value": list(here)} if len(here) == 1 else c


def inside(a: tuple, b: tuple) -> bool:
    """지역 a가 모두 지역 b 안에 있나."""
    from tools.graphrag.label_eval import rg
    g = rg()
    return all(any(y in g.ancestors(x) for y in b) for x in a)


def key(c: dict) -> tuple | None:
    x = ac.as_candidate(c)
    vals, op = ar.canon_values(x), ar.canon_op(x)
    return (c["condition_type"], ar.group(x), op, vals, str(c.get("unit") or "")) if ar.group(x) and op and vals else None


def required(node: dict, keys: dict[str, set]) -> set:
    """꼭 맞아야 하는 조건 값. '본사 또는 공장이 춘천시'처럼 '또는'의 모든 갈래가 같은 값을 요구하면 그 값도 필수다."""
    if node.get("node_type") == "CONDITION_REF":
        return keys.get(node["condition_id"], set())
    parts = [required(k, keys) for k in node.get("children") or []]
    if not parts or node.get("operator") not in ("AND", "OR"):
        return set()
    return set.union(*parts) if node["operator"] == "AND" else set.intersection(*parts)


MARK = re.compile(r"^\s*([-·∙ㆍ•○◦❍▪*]|\d+[.)]|[①-⑳])\s*")
APPLICANTS = re.compile(r"(?:기업|업체|사업자|소상공인|법인|단체|자)(?:\([^)]*\))?\s*$")


def one_of(c: dict, text: str) -> bool:
    """'- 신규 고용 기업 / - 창업 3년 이내 기업 / - …'처럼 대상을 셋 이상 늘어놓은 목록의 한 줄인가. 하나만 맞으면 되는지 알 수 없다."""
    if not (at := ar.span(c)):
        return False

    def mark(k: int) -> str | None:
        m = MARK.match(lines[k]) if 0 <= k < len(lines) else None
        return m and (m.group(1) if m.group(1) in "-·∙ㆍ•○◦❍▪*" else "1" if m.group(1)[0].isdigit() else "①")
    lines = text.split("\n")
    lo = hi = text.count("\n", 0, at[0])
    if not (kind := mark(lo)):
        return False
    while mark(lo - 1) == kind:
        lo -= 1
    while mark(hi + 1) == kind:
        hi += 1
    intro = lines[lo - 1] if lo else ""
    return hi - lo >= 2 and not re.search("모두|전부|충족하는", intro) and all(APPLICANTS.search(x) for x in lines[lo:hi + 1])


def usable(c: dict, row: dict) -> str:
    """'ok' 또는 쓰지 않는 까닭. 합의와 상관없이 조건 하나만 본다."""
    if key(c) is None:
        return "값 없음"
    if not ac.supported(c, row.get("prefill_candidates") or []):
        return "한 모델만 찾음"
    if d := source_check.doubt(c, row["source_text"]):
        return f"원문과 다름({d})"
    if ar.group(ac.as_candidate(c)) == "LOCATION" and KEEP_LATER.search(c["raw_text"]):
        return "앞으로 지킬 일"
    if c["condition_type"] == "ELIGIBILITY" and ar.group(ac.as_candidate(c)) in ("BUSINESS_AGE", "AGE", "EMPLOYEE_COUNT") and one_of(c, row["source_text"]):
        return "여러 대상 중 하나"
    return "일부 대상만" if ac.partial_scope(c, row["source_text"]) else "ok"


def close_row(row: dict, recs: list[dict | None], need: int | None = None) -> tuple[dict | None, str, Counter]:
    from tools.requirement_review_queue import check_row
    row, recs = settle_gwangju(row, recs)
    good = [r["row"] for r in recs if r and not r.get("error") and not (r.get("draft") or {}).get("truncated")
            and r["row"].get("source_hash") == row.get("source_hash")]
    if len(good) < 2:
        return None, "초안 부족", Counter()
    if not any(c["condition_type"] in ("ELIGIBILITY", "EXCLUSION") for d in good for c in d["gold_conditions"]):
        return None, "조건을 못 찾음", Counter()
    need, votes, asked, kinds, first = need or len(recs), Counter(), Counter(), Counter(), {}
    for d in good:
        conds, keys = [read_region(c, row.get("prefill_candidates") or []) for c in d["gold_conditions"]], {}
        for c in conds:
            keys.setdefault(c["gold_condition_id"], set()).update({key(c)} - {None})
        must = set().union(*(required(t, keys) for t in d["gold_logic_roots"]), set())
        ok, said, types = set(), set(), set()
        for c in conds:
            k = key(c)
            if k is None or c["condition_type"] == "PREFERENCE" or c["condition_type"] == "ELIGIBILITY" and k not in must:
                continue
            said.add(k)
            if k[0] == "ELIGIBILITY" and (k[1] == "TYPE" or c["field"] == "CERTIFICATION"):
                types.update(k[3])
            if usable(c, row) == "ok":
                ok.add(k)
                first.setdefault(k, c)
        votes.update(ok)
        asked.update(said)
        kinds[len(types) >= ac.MANY_TYPES] += 1
    core = [k for k in first if votes[k] >= need]
    for g in ac.SINGLE_VALUE:  # 과반이 필수로 적은 값끼리 어긋나면 대상별 기준일 수 있다
        vals = [k for k in asked if k[0] == "ELIGIBILITY" and k[1] == g and asked[k] >= len(recs) // 2 + 1]
        if any(a[2:] != b[2:] and not (g == "LOCATION" and (inside(a[3], b[3]) or inside(b[3], a[3]))) for a in vals for b in vals):
            core = [k for k in core if k[0] != "ELIGIBILITY" or k[1] != g]
    if kinds[True]:
        core = [k for k in core if k[0] != "ELIGIBILITY" or k[1] not in ("TYPE", "CERTIFICATION")]
    core.sort(key=lambda k: k[1] != "LOCATION")  # 같은 문구(id)에 둘이 걸리면 지역을 남긴다
    out, why = {}, Counter()
    for k in core:
        out.setdefault(first[k]["gold_condition_id"], first[k])
    must_ids = [i for i, c in out.items() if c["condition_type"] == "ELIGIBILITY"]
    for c in good[0]["gold_conditions"]:  # 나머지는 첫 초안의 근거만 남긴다
        c = read_region(c, row.get("prefill_candidates") or [])
        used = c["gold_condition_id"] in out
        why["ok" if used else (usable(c, row) if usable(c, row) != "ok" else "합의·필수 아님")] += 1
        out.setdefault(c["gold_condition_id"], {**c, "operator": None, "value": None, "unit": None})
    refs = [{"node_type": "CONDITION_REF", "condition_id": i} for i in must_ids]
    logic = [] if not refs else refs if len(refs) == 1 else [{"node_type": "LOGICAL_GROUP", "operator": "AND", "review_status": "VERIFIED", "children": refs}]
    conds = [{**{k: v for k, v in c.items() if k != "strength"}, "source_field": row.get("source_field"), "reference_date_type": "UNKNOWN",
              "review_status": "VERIFIED", "verification_method": "AUTO", "auto_class": "close:vote" if c["operator"] else "close:unknown",
              "review_comment": "자동 처리(합의)" if c["operator"] else "자동 처리: 확인 필요"} for c in out.values()]
    closed = {**row, "gold_conditions": conds, "missed_condition_candidates": [], "gold_logic_roots": logic, "whole_notice_conditions_complete": False,
              "review_status": "VERIFIED", "adjudication_status": "REVIEWED_COMPLETE", "reviewer": ac.REVIEWER, "verification_method": "AUTO",
              "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "review_comment": "자동 처리(합의)"}
    return (None, "검사 실패", why) if check_row(closed) else (closed, "자동 처리", why)
