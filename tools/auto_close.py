#!/usr/bin/env python3
"""공고 단위 자동 처리: 확실한 조건만 판정에 쓰고 나머지는 '확인 필요'로 남겨, 사람이 볼 공고를 줄인다(ADR-0020).

`auto_review.auto_row`는 후보가 모두 GREEN이어야 공고를 닫는다. 하나라도 애매하면 공고 전체가 사람에게 가서 모집 중 공고의
약 1%만 자동으로 끝났다. 여기서는 공고를 조건별로 나눠 처리한다.

1. gpt-6-luna가 원문 전체를 읽어 조건과 조건 사이 논리(AND/OR)의 초안을 쓴다(`tools/review_draft.py`).
2. 초안 조건 가운데 9B나 규칙이 같은 값을 찾은 것만 값을 쓴다. 나머지는 원문 근거만 남긴 '모름'으로 둔다.
   값이 같아도 원문의 뜻과 다르면(`tools/source_check.py`: 근로자 나이, 대출만기, 앞으로 이전할 지역 등) 역시 '모름'이다.
3. '신청 가능'은 내지 않는다(`whole_notice_conditions_complete`는 늘 False).
4. 초안이 없거나, 원문이 바뀌었거나, 답이 잘렸거나, 조건을 못 찾은 공고만 사람에게 남긴다.

스위치: `config/auto_review_policy.json`의 `auto_close.enabled`. 엔진에서 바로 끄려면 `AUTO_REVIEW=off`.
사람이 검수한 공고는 건드리지 않고, 판정에서도 사람 검수가 먼저다.

사용:
  python -m tools.auto_close            # 있는 초안으로 자동 처리(모델을 부르지 않음)
  python -m tools.auto_close --draft    # 초안이 없는 모집 중 공고의 초안을 만든 뒤 처리(OpenAI 비용)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import auto_review as ar  # noqa: E402
from tools import source_check  # noqa: E402

REVIEWER = "auto-close"
SINGLE_VALUE = ("LOCATION", "BUSINESS_AGE", "AGE", "EMPLOYEE_COUNT")  # 값이 둘 이상이면 대상별 기준일 수 있다
MANY_TYPES = 3  # '모두 충족' 묶음에 유형·인증이 이만큼 있으면 실제로는 '그중 하나'인 나열로 본다
# 줄 앞머리가 전체 대상을 가리키는 말. '기업'은 앞말이 있을 때만이다('사회적기업:'은 일부 대상)
GENERAL_HEAD = re.compile(r"((지원|신청|참여|모집|사업)?\s*(대상|자격|요건|조건|소재지|지역|공통|기준)|(지원|신청|참여|모집)\s*기업)[)\]\s]*$")
REGION_TAIL = re.compile(r"\s*(지역|소재|관내)$")


def as_candidate(c: dict) -> dict:
    """초안 조건을 검수 후보 모양으로(값 정규화를 함께 쓰려고)."""
    return {**{k: c.get(k) for k in ("condition_type", "operator", "value", "unit", "evidence_reference", "raw_text")},
            "attribute": c.get("field")}


def _clean_region(c: dict) -> dict:
    if c.get("field") != "BUSINESS_LOCATION" or not c.get("value"):
        return c
    many = isinstance(c["value"], list)
    vals = [v if ar._region(str(v)) else REGION_TAIL.sub("", str(v)) for v in (c["value"] if many else [c["value"]])]
    return {**c, "value": vals if many else vals[0]}


def supported(c: dict, candidates: list[dict]) -> bool:
    """9B나 규칙이 같은 값을 찾았나. 지역과 유형은 다른 줄에서 찾은 것도 인정한다(같은 말이 되풀이된다)."""
    x = as_candidate(c)
    anywhere = ar.group(x) in ("LOCATION", "TYPE")
    return any(o.get("condition_type") == x["condition_type"] and ar.same_condition(o, x)
               and (anywhere or ar.overlaps(ar.span(o), ar.span(x))) for o in candidates)


def partial_scope(c: dict, text: str) -> bool:
    """'사회적기업: 강동구 소재'처럼 줄 앞머리가 일부 대상만 가리키나."""
    s, e = c["evidence_reference"]["start_char"], c["evidence_reference"]["end_char"]
    line = text[text.rfind("\n", 0, s) + 1:e]
    if ":" not in line:
        return False
    head = re.sub(r"[*□○◦ㅇ▷❍#\-\s]+$", "", line[:line.rindex(":")])
    return not GENERAL_HEAD.search(head)


def mandatory(node: dict, ok: bool = True) -> set[str]:
    """OR를 거치지 않고 닿는 조건 id(모두 충족해야 하는 조건)."""
    if node.get("node_type") == "CONDITION_REF":
        return {node["condition_id"]} if ok else set()
    return set().union(*(mandatory(k, ok and node.get("operator") == "AND") for k in node.get("children") or []), set())


def _verified(node: dict) -> dict:
    if node.get("node_type") == "CONDITION_REF":
        return dict(node)
    return {**node, "review_status": "VERIFIED", "children": [_verified(k) for k in node["children"]]}


def decide(row: dict, draft: dict) -> tuple[list[dict], list[dict], Counter]:
    """초안 → (조건, 논리, 사유별 수). 값을 쓰지 못하는 조건은 operator·value를 비운다."""
    text, cands = row.get("source_text") or "", row.get("prefill_candidates") or []
    conds = [_clean_region(c) for c in draft["gold_conditions"]]
    must = set().union(*(mandatory(t) for t in draft["gold_logic_roots"]), set())
    values: dict[str, set] = {}
    kinds: set[str] = set()
    for c in conds:
        x = as_candidate(c)
        vals = ar.canon_values(x)
        if c["condition_type"] != "ELIGIBILITY" or c["gold_condition_id"] not in must or not vals:
            continue
        values.setdefault(ar.group(x), set()).add((ar.canon_op(x), vals))
        if ar.group(x) == "TYPE" or c["field"] == "CERTIFICATION":
            kinds.update(vals)

    def reason(c: dict) -> str:
        x = as_candidate(c)
        if ar.canon_op(x) is None or ar.canon_values(x) is None:
            return "값 없음"
        if not supported(c, cands):
            return "한 모델만 찾음"
        if doubt := source_check.doubt(c, text):
            return f"원문과 다름({doubt})"
        if partial_scope(c, text):
            return "일부 대상만"
        if ar.group(x) in SINGLE_VALUE and len(values.get(ar.group(x), ())) > 1:
            return "값이 여럿"
        return "ok"

    out: dict[str, dict] = {}
    why: Counter = Counter()
    for c in conds:
        cid, r = c["gold_condition_id"], reason(c)
        why[r] += 1
        new = {**{k: v for k, v in c.items() if k != "strength"}, "source_field": row.get("source_field"),
               "reference_date_type": "UNKNOWN", "review_status": "VERIFIED", "verification_method": "AUTO",
               "auto_class": f"close:{r}", "review_comment": "자동 처리(모델 일치)" if r == "ok" else f"자동 처리: 확인 필요({r})"}
        if r != "ok":
            new.update(operator=None, value=None, unit=None)
        old = out.get(cid)
        if old is None:
            out[cid] = new
        elif (old["field"], old["operator"], old["value"]) != (new["field"], new["operator"], new["value"]):
            # 같은 문구에 조건이 둘이면 id도 같다. 모두 충족 자리에서 하나만 확실하면 그것을, 아니면 모름으로 둔다
            sure = [k for k in (old, new) if k["operator"] is not None]
            out[cid] = sure[0] if cid in must and len(sure) == 1 else {**old, "operator": None, "value": None, "unit": None}
    logic = [] if len(kinds) >= MANY_TYPES else [_verified(t) for t in draft["gold_logic_roots"]]
    return list(out.values()), logic, why


def close_row(row: dict, rec: dict | None) -> tuple[dict | None, str, Counter]:
    """(자동 처리 행, 사유, 조건별 수). 행이 None이면 사람에게 남긴다."""
    from tools.requirement_review_queue import check_row
    if not rec or rec.get("error"):
        return None, "초안 없음", Counter()
    draft = rec["row"]
    if draft.get("source_hash") != row.get("source_hash"):
        return None, "원문이 바뀜", Counter()
    if (rec.get("draft") or {}).get("truncated"):
        return None, "초안이 잘림", Counter()
    if not any(c["condition_type"] in ("ELIGIBILITY", "EXCLUSION") for c in draft["gold_conditions"]):
        return None, "조건을 못 찾음", Counter()
    conds, logic, why = decide(row, draft)
    closed = {**row, "gold_conditions": conds, "missed_condition_candidates": [], "gold_logic_roots": logic,
              "whole_notice_conditions_complete": False, "review_status": "VERIFIED", "adjudication_status": "REVIEWED_COMPLETE",
              "reviewer": REVIEWER, "verification_method": "AUTO",
              "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "review_comment": f"자동 처리: 조건 {len(conds)}개 중 {sum(c['operator'] is not None for c in conds)}개를 판정에 씀"}
    if check_row(closed):
        return None, "검사 실패", why
    return closed, "자동 처리", why


def enabled(policy: dict) -> bool:
    return policy.get("enabled") is not False and (policy.get("auto_close") or {}).get("enabled") is True


def apply(rows: list[dict], drafts: dict[str, dict], out_dir: Path) -> dict:
    """모집 중이고 사람이 손대지 않은 행을 처리한다. 자동 확인 파일에 더하고 행에 `auto_review.closed`를 적는다(행을 바꾼다)."""
    from tools.requirement_review_queue import read_jsonl, touched, write_jsonl
    path = out_dir / "auto_condition_gold.jsonl"
    out = {r["notice_id"]: r for r in read_jsonl(path) if r.get("reviewer") != REVIEWER}  # auto_row가 만든 행은 그대로 둔다
    results: Counter = Counter()
    why: Counter = Counter()
    used = 0
    for r in rows:
        if touched(r) or r.get("stale_source") or not r.get("is_open"):
            continue
        summary = r.get("auto_review")
        if not isinstance(summary, dict):
            summary = r["auto_review"] = {"tier": None}
        if r["notice_id"] in out:
            result = "자동 확인"
        else:
            closed, result, w = close_row(r, drafts.get(r["notice_id"]))
            why += w
            if closed:
                out[r["notice_id"]] = {k: closed.get(k) for k in ar.INGEST_KEYS}
                used += any(c["operator"] is not None for c in closed["gold_conditions"])
        results[result] += 1
        summary["closed"], summary["close_result"] = result in ("자동 확인", "자동 처리"), result
    write_jsonl(path, list(out.values()))
    total, done = sum(results.values()), results["자동 확인"] + results["자동 처리"]
    return {"open_untouched": total, "closed": done, "closed_share": round(done / total, 4) if total else None,
            "closed_with_value": used, "human": total - done, "results": dict(results), "conditions": dict(why)}


def main(argv: list[str] | None = None) -> int:
    from tools import review_draft as rd
    from tools.requirement_review_queue import QUEUE, SERVICE_SPLIT, read_jsonl, touched, write_jsonl
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--queue", type=Path, default=QUEUE)
    ap.add_argument("--drafts", type=Path, default=rd.DRAFT_DIR)
    ap.add_argument("--draft", action="store_true", help="없는 초안을 만든다(OpenAI 비용)")
    ap.add_argument("--limit", type=int, default=None, help="한 번에 만들 초안 수(기본: 정책의 max_drafts_per_run)")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    policy = ar.load_policy()
    if not enabled(policy):
        print(json.dumps({"enabled": False}))
        return 0
    rows, made = read_jsonl(a.queue), None
    if a.draft:
        have = rd.latest("luna", a.drafts)
        todo = [r for r in rows if r.get("is_open") and not touched(r) and not r.get("stale_source")
                and ((have.get(r["notice_id"]) or {}).get("row") or {}).get("source_hash") != r.get("source_hash")]
        limit = a.limit if a.limit is not None else int(policy["auto_close"].get("max_drafts_per_run", 200))
        try:
            made = rd.run("luna", todo[:limit], a.drafts, workers=4) | {"left": max(0, len(todo) - limit)}
        except (Exception, SystemExit) as e:  # noqa: BLE001 — 모델에 닿지 못해도 있는 초안으로 처리한다
            made = {"error": type(e).__name__}
    report = {"enabled": True, "drafts": made, **apply(rows, rd.latest("luna", a.drafts), a.queue.parent / SERVICE_SPLIT)}
    write_jsonl(a.queue, rows)
    (a.queue.parent / "auto_close_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
