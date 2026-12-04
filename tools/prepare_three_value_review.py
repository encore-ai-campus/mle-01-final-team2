"""Freeze a blind local review packet. Does not generate answers or run predictions.

IDs mentioned in prior training, gold, evaluation and review artifacts are excluded.
Related-program IDs, normalized title families and identical eligibility text are
also excluded when identifiable from the local corpus. Semantic novelty is not guaranteed.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata
from collections import Counter
from datetime import date

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from graphrag.engine import Engine  # noqa: E402
from graphrag.duplicates import title_key  # noqa: E402

OUT = ROOT / "data/reviews/three_value_holdout/20261203"
SEED = "three-value-blind-20261203-v1"
PAT = re.compile(r"(?:BIZINFO:PBLN_\d+|KSTARTUP:\d+)")
AS_OF = date(2026, 12, 3)
SECTIONS = {"eligibility_api", "att_eligibility", "att_exclusion"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def norm(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def family(s: str) -> str:
    return re.sub(r"\d+", "#", title_key(s))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build():
    if (OUT / "manifest.json").exists():
        raise SystemExit("이미 고정한 평가셋이 있습니다. 덮어쓰지 않습니다.")
    engine = Engine(as_of=AS_OF)
    by_chunks = {}
    for c in engine.chunks:
        by_chunks.setdefault(c["notice_id"], []).append(c)
    excluded, scanned = set(), []
    for root in ("data/goldset", "data/goldsets", "data/sft", "data/eval", "data/evaluations", "data/reviews", "docs/reviews"):
        for p in sorted((ROOT / root).rglob("*")):
            if not p.is_file() or p.suffix.lower() not in {".json", ".jsonl", ".csv", ".txt", ".md"} or OUT in p.parents:
                continue
            raw = p.read_bytes()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeError:
                raise SystemExit(f"기존 자료를 읽지 못했습니다: {p}")
            found = set(PAT.findall(text))
            excluded.update(found)
            scanned.append({"path": str(p.relative_to(ROOT)), "sha256": sha(raw), "notice_ids": len(found)})
    old = [n for n in engine.notices if n["notice_id"] in excluded]
    families = {family(n["title"]) for n in old}
    groups = {n["related_group_id"] for n in old if n.get("related_group_id")}

    def primary(nid):
        return "\n".join(c["text"] for c in by_chunks.get(nid, []) if c["section"].split("@")[0] in SECTIONS)

    old_texts = {sha(norm(primary(n["notice_id"])).encode()) for n in old if primary(n["notice_id"])}
    reasons, pools = Counter(), {"BIZINFO": [], "KSTARTUP": []}
    for n in engine.notices:
        if not engine.is_listed(n):
            continue
        text = primary(n["notice_id"])
        reason = None
        if n["notice_id"] in excluded:
            reason = "prior_id"
        elif family(n["title"]) in families:
            reason = "prior_title_family"
        elif n.get("related_group_id") and n["related_group_id"] in groups:
            reason = "prior_program_group"
        elif sha(norm(text).encode()) in old_texts:
            reason = "prior_exact_eligibility_text"
        elif len(norm(text)) < 50:
            reason = "insufficient_local_eligibility_excerpt"
        if reason:
            reasons[reason] += 1
        else:
            pools[n["source"]].append(n)
    chosen, seen_families, seen_groups, seen_text = [], set(), set(), set()
    for src in ("BIZINFO", "KSTARTUP"):
        ranked = sorted(pools[src], key=lambda n: sha((SEED + n["notice_id"]).encode()))
        # Static source-text strata, not evaluator outcomes. Seek 5 numeric/date and 5 other.
        buckets = {True: [], False: []}
        for n in ranked:
            quant = bool(re.search(r"\d+\s*(?:년|세|명|인|억|개월)|공고일|마감일|신청일", primary(n["notice_id"])))
            buckets[quant].append(n)
        selected = []
        for candidates, cap in ((buckets[True], 5), (buckets[False], 5), (ranked, 10)):
            added = 0
            for n in candidates:
                if len(selected) == 10 or added == cap:
                    break
                f, g = family(n["title"]), n.get("related_group_id")
                t = sha(norm(primary(n["notice_id"])).encode())
                if f in seen_families or (g and g in seen_groups) or t in seen_text:
                    continue
                selected.append(n)
                seen_families.add(f)
                if g:
                    seen_groups.add(g)
                seen_text.add(t)
                added += 1
        if len(selected) != 10:
            raise SystemExit(f"새 공고가 부족합니다: {src} {len(selected)}/10. 기존 기준은 완화하지 않았습니다.")
        chosen.extend(selected)

    # Fixed generic scenarios, specified independently of individual notice conditions.
    profile_rows = [
        ("P01", "서울 제조업 2년 기업", "서울특별시", "REGION:1100000000", "2024-12-03", "1996-12-03", 5, 100_000_000, [], "제조업 C26"),
        ("P02", "부산 도소매업 10년 기업", "부산광역시", "REGION:2600000000", "2016-12-03", "1981-12-03", 12, 2_000_000_000, [], "도소매업 G46"),
        ("P03", "서울 예비창업자 25세", "서울특별시", "REGION:1100000000", None, "2001-12-03", 0, 0, [], "창업 예정 업종 미입력"),
        ("P04", "경기 정보통신업 7년 기업", "경기도", "REGION:4100000000", "2019-12-03", "1986-12-03", 9, 500_000_000, [], "정보통신업 J62"),
        ("P05", "대구 벤처 제조업 3년 기업", "대구광역시", "REGION:2700000000", "2023-12-03", "1991-12-03", 15, 1_000_000_000, ["벤처기업"], "제조업 C26"),
        ("P06", "부산 예비창업자 45세", "부산광역시", "REGION:2600000000", None, "1981-12-03", 0, 0, [], "창업 예정 업종 미입력"),
    ]
    profiles = []
    for pid, label, region_name, rid, start, birth, workers, sales, certs, industry in profile_rows:
        pre = start is None
        prof = {"region": rid, "business_start_date": start, "birth_date": birth,
                "pre_founder": pre, "applicant_type": "예비창업자" if pre else "일반기업",
                "sme_status": None if pre else "certified", "sme_cert_valid_until": None if pre else "2027-03-31",
                "business_types": [], "certifications": certs, "employees": workers, "revenue_krw": sales}
        summary = f"{label}\n사업 개시일: {start or '사업자등록 전'} / 생년월일: {birth}\n근로자 {workers}명 / 매출 {sales:,}원\n중소기업확인서: {'없음(사업자등록 전)' if pre else '보유, 2027-03-31까지'}\n추가 인증: {', '.join(certs) or '없음'} / 업종: {industry}\n국세·지방세 체납 없음, 휴폐업 아님. 그 외 이력·소재 세부 주소·인허가·업종 상세 등은 미입력."
        profiles.append({"profile_id": pid, "label": label, "region_name": region_name, "profile": prof,
                         "review_only_facts": {"industry": industry, "tax_arrears": False, "closed_business": False,
                                               "other_facts": "UNKNOWN", "founding_history": "UNKNOWN"}, "summary": summary})
    notices = []
    for i, n in enumerate(chosen, 1):
        chunks = sorted(by_chunks[n["notice_id"]], key=lambda c: (0 if c["section"].split("@")[0] in SECTIONS else 1, c["chunk_id"]))
        ns = {k: n.get(k) for k in ("notice_id", "source", "title", "detail_url", "deadline", "published_at", "application_start", "org")}
        ns.update({"case_id": f"N{i:02}", "profile_ids": ["P01", "P02", "P03"] if i % 2 else ["P04", "P05", "P06"],
                   "source_completeness": "UNKNOWN", "chunks": [{k: c.get(k) for k in ("chunk_id", "section", "origin", "text")} for c in chunks]})
        notices.append(ns)
    OUT.mkdir(parents=True, exist_ok=True)
    packet = {"schema_version": "three-value-blind-review-1", "dataset_id": "three_value_holdout_20261203_v1",
              "as_of": str(AS_OF), "profiles": profiles, "notices": notices}
    write_json(OUT / "packet.json", packet)
    manifest = {"dataset_id": packet["dataset_id"], "created_on": str(AS_OF), "as_of": str(AS_OF), "seed": SEED,
                "snapshot": (ROOT / "data/cleaned/LATEST").read_text().strip(), "state": "FROZEN_AWAITING_HUMAN_REVIEW",
                "selection": "10 per source; seek 5 numeric/date excerpts + 5 other, deterministic hash order with shortfall filled from remaining pool",
                "prior_scanned_files": len(scanned), "prior_unique_ids": len(excluded), "excluded_listed_counts": dict(reasons),
                "candidate_pool_by_source": {k: len(v) for k, v in pools.items()}, "notice_ids": [n["notice_id"] for n in notices],
                "notice_count": 20, "judgment_count": 60, "selected_prior_id_overlap": len(excluded & {n["notice_id"] for n in notices}),
                "packet_sha256": sha((OUT / "packet.json").read_bytes()),
                "limitations": ["同一 snapshot corpus previously used in aggregate diagnostics; new human labels, not a claim that the source corpus was never seen.",
                    "No current model predictions or proposed answers shown. No automatic service-review ingestion.",
                    "Whole-notice completeness unconfirmed; reviewer must verify full original and attachments or mark insufficient material.",
                    "ID/title/program/exact-text exclusion does not prove absence of semantic duplicates or undocumented past usage.",
                    "Balanced challenge sample, not an estimate of actual source/user frequencies."],
                "source_sha256": {p: sha((ROOT / p).read_bytes()) for p in ("tools/graphrag/evaluator.py", "tools/graphrag/gold_bridge.py")}}
    write_json(OUT / "exclusion_inventory.json", scanned)
    write_json(OUT / "manifest.json", manifest)
    print(json.dumps({k: manifest[k] for k in ("notice_count", "judgment_count", "candidate_pool_by_source", "selected_prior_id_overlap", "prior_scanned_files")}, ensure_ascii=False))


if __name__ == "__main__":
    build()
