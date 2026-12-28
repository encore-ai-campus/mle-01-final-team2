"""사람 검수 없는 네 구분 자동 판정(tools/auto_table.py, ADR-0021)을 서비스 판정에 쓴다.

`tools/auto_table_run.py`가 만든 `service/auto_tables.jsonl`의 공고만 새 판정으로 바꾼다. 아래는 예전 판정 그대로다.
- 스위치가 꺼졌거나(정책 `auto_table.enabled`, .env `AUTO_TABLE=off`) 파일이 없거나 읽지 못할 때
- 사람이 검수한 공고, 읽은 뒤 원문이 바뀐 공고, 판정하다 오류가 난 공고
"""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

from tools.graphrag import gold_bridge
from tools.graphrag.evaluator import ELIGIBLE, NEEDS_CHECK, NOT_ELIGIBLE, SAT, UNK, UNSUPPORTED_REASON_PREFIX, CondResult, evaluate_notice

log = logging.getLogger("jiwongak.auto_table")
DEFAULT = Path(__file__).resolve().parents[2] / "data/reviews/requirements/service/auto_tables.jsonl"
LABEL = {"other": "자격 조건"}  # 화면은 모르는 속성 이름을 그대로 보인다


def _any_adult(cond: dict) -> bool:
    """20세부터 끝까지 모두 받는 나이 항목인가(K-Startup은 제한이 없어도 나이대를 모두 골라 둔다)."""
    at = 20
    for lo, hi in sorted((cond.get("value") or {}).get("ranges") or []):
        at = max(at, hi) if lo <= at else at
    return at >= 100


def form_facts(notice: dict, prof, rg, today) -> tuple[bool, list[CondResult], list[CondResult]]:
    """공고 글이 아니라 신청 양식 항목(K-Startup 지역·업력·대상·나이)만의 판정: (탈락, 확인된 조건, 어긋나거나 모르는 조건)."""
    r = evaluate_notice(notice, prof, rg, today=today)
    by_id = {c.cond_id: c for c in r["conditions"]}
    free = {c["cond_id"] for c in notice.get("conditions", []) if c.get("attribute") == "founder_age" and _any_adult(c)}
    good, gaps = [], []
    for q in r["requirements"]:
        for c in (by_id[i] for i in q["cond_ids"] if i in by_id):
            if c.status == SAT:
                good.append(c)
            elif q["status"] != SAT and not (c.status == UNK and c.cond_id in free):
                gaps.append(c)
    return r["verdict"] == NOT_ELIGIBLE, good, gaps


def result(base: dict, judge, prof, facts: tuple = (False, [], [])) -> dict:
    """기존 판정 결과 모양에 새 판정을 담는다. 신청 양식 항목(facts)에 어긋나면 글이 맞아도 통과시키지 않는다. 직접 확인할 개별 조건은 기존 표시(basic_conditions_met)가 알아보는 사유로 적는다."""
    from tools import auto_table as at

    v, why, looks = judge.decide(prof)
    shown = next((x[2] for x in looks if x[0] == v), [])
    conds = []
    for n, c in enumerate(shown):
        status = c["status"]
        if v == at.BASIC and status != SAT:
            status = UNK
        alone = v == at.BASIC and status == UNK
        reason = f"{UNSUPPORTED_REASON_PREFIX}: 직접 확인" if alone else f"직접 확인 — {' '.join(c['evidence'].split())[:80]}" if status == UNK and c["reason"] == c["evidence"] else c["reason"]
        if c["attribute"] == "industry" and status == UNK and not alone:  # 업종을 안 넣었으면 화면이 업종 칸을 안내한다(evaluator.missing_inputs)
            known = prof.industry_sectors or (prof.sme_facts or {}).get("main_industry_ksic")
            reason = f"{'입력한 업종과 맞는지 직접 확인' if known else '업종 미입력'} — {' '.join(c['evidence'].split())[:80]}"
        conds.append(CondResult(f"auto:{n}", LABEL.get(c["attribute"], c["attribute"]), status, "soft" if alone else "hard", reason, c["evidence"] or (c["reason"] if alone else ""), c["path"]))
    if v in (at.BASIC, at.ASK) and not any(c.status != SAT for c in conds):  # 읽을 때마다 달랐거나 제목 지역이 다른 경우
        text = why[0] if why else "신청 대상을 공고에서 확인"
        region = at.TITLE_REGION in text
        conds.append(CondResult("auto:note", "region" if region else LABEL["other"], UNK, "soft" if v == at.BASIC else "hard",
                                f"{UNSUPPORTED_REASON_PREFIX}: 직접 확인" if v == at.BASIC else text, text))
    out, good, gaps = facts
    v = at.BAD if out else at.ASK if gaps and v in (at.OK, at.BASIC) else v
    conds = [*good, *(replace(c, strength="hard") for c in gaps), *conds]
    verdict = {at.OK: ELIGIBLE, at.BAD: NOT_ELIGIBLE}.get(v, NEEDS_CHECK)
    # 요건 묶음은 조건마다 하나로 적는다(설명용). 미충족은 엔진이 이미 갈래를 따져 낸 결론이다
    reqs = [{"req_id": c.cond_id, "logic": "AND", "status": c.status, "cond_ids": [c.cond_id]} for c in conds]
    return {**base, "verdict": verdict, "structured": {ELIGIBLE: "PASS", NOT_ELIGIBLE: "FAIL"}.get(verdict, "UNKNOWN"),
            "reasons": ["UNKNOWN_CONDITION"] if verdict == NEEDS_CHECK else [], "conditions": conds, "requirements": reqs,
            "individual": list(dict.fromkeys(" ".join(c.evidence.split()) for c in conds if c.status == UNK)) if v == at.BASIC else [],
            "filter_conditions": base["conditions"]}  # 개인 신청자 거르기는 기존 신청 대상 값으로 한다


class Overlay:
    """엔진 하나에 붙은 자동 판정."""

    def __init__(self, engine, judges: dict):
        self.engine, self.judges, self.forms = engine, judges, {}
        for nid in judges:
            n = dict(engine.by_id[nid])
            gold_bridge.detach([n])  # 글에서 읽은 조건은 새 판정이 맡으므로 양식 항목만 남긴다
            if n.get("conditions"):
                self.forms[nid] = n

    def apply(self, base: dict, prof) -> dict:
        nid = base["notice_id"]
        judge = self.judges.get(nid)
        if judge is None or (self.engine.by_id[nid].get("gold_review") or {}).get("verification_method") == "HUMAN":
            return base  # 사람이 검수한 공고는 사람 검수가 먼저다
        try:
            judge.today = self.engine.reference_date
            form = self.forms.get(nid)
            return result(base, judge, prof, form_facts(form, prof, self.engine.rg, judge.today) if form else (False, [], []))
        except Exception as e:  # noqa: BLE001 — 한 공고의 오류로 목록 전체가 멈추지 않게 예전 판정을 낸다
            log.warning("auto table verdict failed: %s %s", nid, type(e).__name__)
            return base


def attach(engine, path: Path | None = None) -> int:
    """엔진에 자동 판정을 붙이고 붙은 공고 수를 돌려준다. 어떤 문제든 예전 판정으로 계속 서비스한다."""
    from tools import auto_table_run

    engine.auto_table = None
    try:
        if not auto_table_run.enabled():
            return 0
        path = path or DEFAULT
        if not path.exists():
            return 0
        from tools.auto_table import judges as build
        from tools.requirement_review_queue import compose_source, read_jsonl, source_hash

        rows = {r["notice_id"]: r for r in read_jsonl(path) if r["notice_id"] in engine.by_id}
        chunks: dict[str, list[dict]] = {}
        for c in engine.chunks:
            if c["notice_id"] in rows:
                chunks.setdefault(c["notice_id"], []).append(c)
        same = [r for nid, r in rows.items() if source_hash(compose_source(chunks.get(nid, []))[0]) == r["source_hash"]]
        judges, failed = build(same, engine.reference_date)
        log.info("auto table verdicts: %d of %d notices (failed %d)", len(judges), len(rows), failed)
    except Exception as e:  # noqa: BLE001
        log.error("auto table verdicts off: %s", type(e).__name__)
        return 0
    over = engine.auto_table = Overlay(engine, judges)
    old = engine.evaluate_all
    engine.evaluate_all = lambda prof, *a, **k: [over.apply(e, prof) for e in old(prof, *a, **k)]
    return len(judges)
