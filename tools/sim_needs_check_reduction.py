"""'확인 필요'를 줄이는 방법 시뮬레이션(읽기 전용, 2026-12-16 멘토링 2번 대응).

검수 큐(Supabase review_queue)에 이미 있는 자동 추출 후보(prefill_candidates: 규칙·모델)를 사람이 검수 없이 그대로 승인했다고
가정하고(검수 화면의 '후보 채택'과 같은 변환), 판정 분포와 정확도가 어떻게 바뀌는지 잰다. 운영 데이터·DB는 바꾸지 않는다.
결과 판정 입력은 --out 아래 임시 폴더에만 쓴다.

방법
- M0 지금(검수된 것만)
- M1 모든 후보 자동 승인, 후보 0개 공고는 그대로 미검수
- M2 M1 + 후보 0개 공고는 '원문에 자격 조건 없음'으로 처리
- M3 규칙 후보만 자동 승인(모델 후보 제외), 후보 0개 공고는 미검수

정확도 기준: 동료 47건(사람 기대 판정, 보완 프로필). 판정 분포: 모집 중 공고 × 시험 프로필.
실행(서버 파이프라인 컨테이너): python -m tools.sim_needs_check_reduction --cases cases.jsonl --out /tmp/ncsim
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

LABELS = ("ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK")
ATTR_FIELD = {"business_age": "BUSINESS_AGE", "founder_age": "REPRESENTATIVE_AGE", "region": "BUSINESS_LOCATION",
              "company_size": "BUSINESS_TYPE", "certification": "CERTIFICATION"}
PROFILES = {
    "빈 프로필": {},
    "서울 법인 3년 35세": {"region": "REGION:1100000000", "business_age_years": 3, "founder_age": 35, "applicant_type": "일반기업"},
    "부산 예비창업 29세": {"region": "REGION:2600000000", "pre_founder": True, "founder_age": 29, "applicant_type": "일반인"},
    "경기 중소기업 12년 50세": {"region": "REGION:4100000000", "business_age_years": 12, "founder_age": 50, "applicant_type": "일반기업",
                          "sme_status": "certified", "employees": 30, "revenue_krw": 3_000_000_000},
    # 멘토링 2번 '필수 입력'을 다 채운 경우(입력 칸을 모두 채움). 입력 부족이 얼마나 막는지 보려는 비교용
    "경기 중소기업 전부 입력": {"region": "REGION:4111000000", "business_age_years": 12, "business_start_date": "2014-03-01",
                          "founder_age": 50, "birth_date": "1976-05-01", "pre_founder": False, "applicant_type": "일반기업",
                          "sme_status": "certified", "sme_cert_valid_until": "2027-12-31", "employees": 30, "revenue_krw": 3_000_000_000,
                          "business_types": [], "certifications": ["벤처기업"]},
}


def blocker_counts(eng, prof) -> dict:
    """확인 필요 공고의 막힌 이유(tools/audit_needs_check.blockers)와 그 이유 하나만 막는 공고 수."""
    from tools.audit_needs_check import blockers
    allb, sole = Counter(), Counter()
    for e in eng.evaluate_all(prof):
        b = blockers(e)
        allb.update(b)
        if len(b) == 1:
            sole.update(b)
    return {"all": allb.most_common(12), "sole": sole.most_common(12)}


def candidate_to_input(c: dict, fields: dict) -> dict | None:
    """검수 화면 fromCandidate(web/app/admin/reviews/[id]/page.tsx)와 같은 변환. 우대 후보는 자격 요건이 아니라 뺀다."""
    if c.get("condition_type") == "PREFERENCE":
        return None
    ref = c.get("condition_reference") or c.get("evidence_reference")
    if not ref:
        return None
    v = c.get("value") if isinstance(c.get("value"), dict) else {}
    attr = c.get("attribute") or ""
    field = ATTR_FIELD.get(attr) or (attr if attr in fields else "OTHER")
    f = fields.get(field)
    base = {"condition_type": "EXCLUSION" if c.get("condition_type") == "EXCLUSION" else "ELIGIBILITY",
            "start_char": ref["start_char"], "end_char": ref["end_char"]}
    if f and f["kind"] == "number":
        n = c["value"] if isinstance(c.get("value"), (int, float)) and not isinstance(c.get("value"), bool) else v.get("value")
        if not isinstance(n, (int, float)) or isinstance(n, bool):
            return None
        op = c.get("operator") if c.get("operator") in ("LT", "LTE", "GT", "GTE", "EQ") else "LTE"
        return {**base, "field": field, "operator": op, "value": n}
    if f and f["kind"] == "labels":
        val = c.get("value")
        labels = [str(x) for x in val] if isinstance(val, list) else [val] if isinstance(val, str) else [str(v["label"])] if v.get("label") else []
        return {**base, "field": field, "operator": "IN", "value": labels} if labels else None
    if attr == "law_reference":
        return {**base, "field": "OTHER", "operator": "EQ", "value": f"{v.get('law') or ''} {v.get('article') or ''}".strip() or None}
    if attr == "exclusion":
        return {**base, "field": "OTHER", "operator": "EXISTS", "value": None}
    return {**base, "field": field, "operator": "EQ", "value": c.get("value") if isinstance(c.get("value"), str) else None}


def auto_verify(row: dict, methods: set[str], none_when_empty: bool, now: str) -> tuple[dict | None, int]:
    """후보를 승인한 검수 행(또는 None = 미검수 그대로). 두 번째 값은 변환하지 못해 버린 후보 수."""
    from api.routers.reviews import FIELD, ConditionIn, build_conditions, logic_roots

    items, dropped = [], 0
    for c in (row.get("prefill_candidates") or []):
        if c.get("extraction_method") not in methods:
            continue
        d = candidate_to_input(c, FIELD)
        if d is None:
            dropped += 1
            continue
        try:
            build_conditions(row, [ConditionIn(**d)], True)  # 하나씩 검사해 걸리는 것만 버린다
            items.append(ConditionIn(**d))
        except Exception:  # noqa: BLE001
            dropped += 1
    seen, uniq = set(), []
    for it in items:  # 같은 근거·종류는 한 번만(검수 화면도 중복을 막는다)
        k = (it.condition_type, it.start_char, it.end_char)
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    if not uniq and not none_when_empty:
        return None, dropped
    conds = build_conditions(row, uniq, True) if uniq else []
    return {**row, "gold_conditions": conds, "missed_condition_candidates": [], "gold_logic_roots": logic_roots(row["notice_id"], conds, "AND"),
            "whole_notice_conditions_complete": True, "reviewer": "sim-auto", "review_status": "VERIFIED",
            "adjudication_status": "REVIEWED_COMPLETE" if conds else "CONFIRMED_NONE_IN_PROVIDED_TEXT",
            "reviewed_at": now, "stale_source": False}, dropped


def score(rows: list[dict]) -> dict:
    m = {r: {p: sum(x["ref"] == r and x["act"] == p for x in rows) for p in LABELS} for r in LABELS}
    wrong_def = sum(x["act"] in ("ELIGIBLE", "NOT_ELIGIBLE") and x["act"] != x["ref"] for x in rows)
    return {"n": len(rows), "accuracy": round(sum(m[k][k] for k in LABELS) / len(rows), 3), "confusion": m,
            "decided": sum(x["act"] != "NEEDS_CHECK" for x in rows), "wrong_definitive": wrong_def,
            "wrong_eligible": sum(x["act"] == "ELIGIBLE" and x["ref"] != "ELIGIBLE" for x in rows)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)

    from api.dependencies import get_review_store
    from api.schemas.eligibility import ApplicantProfile
    from api.services.eligibility import EngineEligibilityService, _profile_for_engine
    from tools.requirement_review_queue import ingest

    store = get_review_store()
    db = getattr(store, "db", None)
    queue = [__import__("api.repositories.review_queue_supabase", fromlist=["from_db"]).from_db(r)
             for r in db.select("review_queue", "*")] if db else store.rows()
    cases = [json.loads(x) for x in a.cases.read_text(encoding="utf-8").splitlines() if x.strip()]
    svc = EngineEligibilityService(use_cleaned=True)
    eng = svc._engine
    eng._live = False
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    variants = {"M0 지금": None, "M1 모든 후보 승인": ({"rule", "llm"}, False),
                "M2 M1 + 후보 0개는 조건 없음": ({"rule", "llm"}, True), "M3 규칙 후보만": ({"rule"}, False)}
    methods_seen = Counter(c.get("extraction_method") for r in queue for c in (r.get("prefill_candidates") or []))
    out = {"made_at": now, "queue_rows": len(queue), "queue_verified": sum(r.get("review_status") == "VERIFIED" for r in queue),
           "candidate_methods": dict(methods_seen), "variants": {}}
    for name, spec in variants.items():
        root = a.out / name.split()[0]
        if spec is None:
            sim_rows = queue
            info = {}
        else:
            sim_rows, dropped, made = [], 0, 0
            for r in queue:
                if r.get("review_status") == "VERIFIED":
                    sim_rows.append(r)
                    continue
                v, d = auto_verify(r, spec[0], spec[1], now)
                dropped += d
                if v is not None:
                    made += 1
                sim_rows.append(v or r)
            info = {"auto_verified_notices": made, "dropped_candidates": dropped}
        rep = ingest(rows=sim_rows, out_dir=root / "service")
        eng.reload_reviews(service_root=root)
        info.update({"applied": rep["applied"], "rejected": len(rep["rejected"])})
        # 47건(기준일 12-04, 사람 기대 판정)
        eng._as_of = date.fromisoformat(cases[0]["as_of"])
        rows47 = []
        for c in cases:
            res = svc.judge_notice(c["notice_id"], ApplicantProfile(**c["profile_input"])).model_dump(mode="json")
            hit = [x for x in res.get("results", []) if x.get("notice_id") == c["notice_id"]][0]
            rows47.append({"case": c["case_id"], "ref": c["reference_verdict"], "act": hit["verdict"], "reasons": hit.get("reasons") or []})
        # 모집 중 공고 × 시험 프로필(오늘 기준)
        eng._as_of = date.today()
        dist = {}
        for pname, p in PROFILES.items():
            ev = [e for e in eng.evaluate_all(_profile_for_engine(ApplicantProfile(**p)))]
            dist[pname] = {"n": len(ev), **{k: sum(e["verdict"] == k for k in [k] for e in ev) for k in LABELS},
                           "top_reasons": Counter(x for e in ev if e["verdict"] == "NEEDS_CHECK" for x in e["reasons"]).most_common(4)}
        if name.startswith(("M0", "M1")):
            info["blockers"] = {pn: blocker_counts(eng, _profile_for_engine(ApplicantProfile(**pp)))
                                for pn, pp in PROFILES.items() if pn in ("경기 중소기업 12년 50세", "경기 중소기업 전부 입력")}
        out["variants"][name] = {**info, "cases47": score(rows47), "cases47_rows": rows47, "open_notices": dist}
    (a.out / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    brief = {k: {"auto": v.get("auto_verified_notices"), "acc47": v["cases47"]["accuracy"], "decided47": v["cases47"]["decided"],
                 "wrong_def47": v["cases47"]["wrong_definitive"], "wrong_elig47": v["cases47"]["wrong_eligible"],
                 "open": {p: (d["ELIGIBLE"], d["NOT_ELIGIBLE"], d["NEEDS_CHECK"]) for p, d in v["open_notices"].items()}}
             for k, v in out["variants"].items()}
    print(json.dumps({"queue_rows": out["queue_rows"], "verified": out["queue_verified"], "methods": out["candidate_methods"], **brief},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    raise SystemExit(main())
