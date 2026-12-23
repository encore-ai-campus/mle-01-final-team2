"""정리 층(data/cleaned/<날짜>/)에서 공고·구조화 조건·청크를 읽는다. 엔진이 원본 파서 대신 이 층을 쓰게 한다.

조건 규칙(hard/soft)은 data.py와 같다. 정리 층에는 정규화 확정값이 없고 `*_raw` 문자열만 있으므로 여기서 옵션 목록을 읽는다.

마감 공고 분리(2026-11-30 사용자 결정·팀 검토 전): 일일 파이프라인(tools/pipeline/daily.py)이 마감된 공고를 스냅숏에서 빼
`data/archive/closed/`(notices.jsonl·chunks.jsonl)로 옮긴다. 정답셋·검수 기록·판정 기록이 가리키는 공고가 사라지지 않게
보관 공고도 ID로는 찾을 수 있게 읽되(is_open=False), 검색 청크는 최근 ARCHIVE_CHUNK_DAYS일 안에 마감된 것만 싣는다.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .amount import support_amount
from .evaluator import (
    parse_age_options,
    parse_applicant_options,
    parse_business_age_options,
)
from .individual import individual_hint
from .regions import REPO, RegionGraph
from .text_guard import age_mismatch_hit, fingerprint, varies_hit

CLEANED = REPO / "data" / "cleaned"
ARCHIVE = REPO / "data" / "archive" / "closed"


def select_search_chunks(chunks: list[dict], metadata: list[dict]) -> tuple[list[dict], dict[str, int]]:
    """Join reviewed privacy metadata to exact source text; never infer eligibility.

    Consume the normalizer's sanitized text, not the potentially sensitive cleaned
    text. Attachment approval is deliberately unsupported by the current contract.
    Counts record one exclusion reason per chunk, in validation order.
    """
    by_id: dict[str, dict] = {}
    duplicates: set[str] = set()
    for record in metadata:
        cid = record.get("chunk_id")
        if not isinstance(cid, str) or not cid:
            continue
        if cid in by_id:
            duplicates.add(cid)
        by_id[cid] = record
    selected = []
    counts: Counter[str] = Counter()
    for chunk in chunks:
        cid = chunk.get("chunk_id")
        record = by_id.get(cid)
        text = chunk.get("text")
        reason = None
        if cid in duplicates:
            reason = "duplicate_metadata"
        elif record is None:
            reason = "missing_metadata"
        elif not isinstance(text, str) or not text.strip():
            reason = "invalid_source_text"
        elif (
            record.get("source_content_hash") != hashlib.sha256(text.encode("utf-8")).hexdigest()
            or record.get("notice_id") != chunk.get("notice_id")
            or record.get("source_system") != chunk.get("source_system")
            or record.get("origin") != chunk.get("origin")
            or record.get("section_original") != chunk.get("section")
        ):
            reason = "source_mismatch"
        elif str(chunk.get("origin") or "").upper() != "API":
            reason = "unsupported_origin"
        elif record.get("search_eligible") is not True:
            reason = "search_not_eligible"
        elif record.get("privacy_status") != "CLEARED":
            reason = "privacy_not_cleared"
        elif record.get("content_review_status") != "UNREVIEWED":
            reason = "unsupported_review_status"
        elif not isinstance(record.get("text"), str) or not record["text"].strip():
            reason = "invalid_search_text"
        if reason:
            counts[reason] += 1
            continue
        safe_text = record["text"]
        selected.append({**chunk, "text": safe_text,
                         "content_hash": hashlib.sha256(safe_text.encode("utf-8")).hexdigest(),
                         "source_content_hash": record["source_content_hash"],
                         "search_eligible": True, "privacy_status": "CLEARED",
                         "content_review_status": record["content_review_status"]})
        counts["eligible"] += 1
    return selected, dict(counts)


def available() -> bool:
    return (CLEANED / "LATEST").exists() and (CLEANED / (CLEANED / "LATEST").read_text().strip() / "notices.jsonl").exists()


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").split("\n") if l.strip()]


def archive_rows(archive: Path | None = None) -> list[dict]:
    """마감 보관 공고(원본 모양). 없으면 빈 목록."""
    p = (archive or ARCHIVE) / "notices.jsonl"
    return _jsonl(p) if p.exists() else []


def raw_rows(d: Path | None = None, archive: Path | None = None) -> list[dict]:
    """지금 스냅숏 공고 + 스냅숏에 없는 마감 보관 공고(is_open=False). 같은 ID는 스냅숏이 이긴다."""
    d = d or CLEANED / (CLEANED / "LATEST").read_text().strip()
    rows = _jsonl(d / "notices.jsonl")
    have = {r["notice_id"] for r in rows}
    return rows + [{**r, "is_open": False} for r in archive_rows(archive) if r["notice_id"] not in have]


def _archived_chunk_ids(rows: list[dict], snap: str, days: int) -> set[str]:
    """보관 공고 중 스냅숏 날짜 기준 days일 안에 보관된 공고 ID(검색 청크를 실을 공고)."""
    try:
        ref = date(int(snap[:4]), int(snap[4:6]), int(snap[6:8]))
    except ValueError:
        ref = date.today()
    cut = (ref - timedelta(days=days)).isoformat()
    return {r["notice_id"] for r in rows if (r.get("archived_at") or "9999") >= cut}


def load_cleaned(rg: RegionGraph | None = None, archive: Path | None = None) -> dict:
    rg = rg or RegionGraph()
    d = CLEANED / (CLEANED / "LATEST").read_text().strip()
    skipped: Counter = Counter()
    notices = []
    active = _jsonl(d / "notices.jsonl")
    have = {r["notice_id"] for r in active}
    archived = [{**r, "is_open": False} for r in archive_rows(archive) if r["notice_id"] not in have]
    for r in active + archived:
        nid, st = r["notice_id"], r.get("structured") or {}
        conds = []
        if r["region_concept_ids"]:
            conds.append({"cond_id": f"{nid}#C-region", "attribute": "region", "strength": "soft", "value": {"concept_id": r["region_concept_ids"][0]},
                          "source_field": r["region_source"], "evidence": f"{r['region_source']}={r.get('region_raw') or r['org_raw']}"})
        elif r["source_system"] == "KSTARTUP":
            skipped["kstartup_region_unmapped"] += 1
        else:
            skipped[f"{r['source_system'].lower()}_no_region_condition"] += 1
        if r["source_system"] == "KSTARTUP":
            ba = parse_business_age_options(st.get("business_age_raw"))
            if ba:
                conds.append({"cond_id": f"{nid}#C-business_age", "attribute": "business_age", "strength": "hard", "value": ba,
                              "source_field": "biz_enyy", "evidence": f"biz_enyy={st['business_age_raw']}"})
            else:
                skipped["kstartup_business_age_unparsed"] += 1
            ag = parse_age_options(st.get("founder_age_raw"))
            if ag:
                conds.append({"cond_id": f"{nid}#C-founder_age", "attribute": "founder_age", "strength": "soft", "value": {"ranges": ag},
                              "source_field": "biz_trgt_age", "evidence": f"biz_trgt_age={st['founder_age_raw']}"})
            else:
                skipped["kstartup_age_unparsed"] += 1
            ap = parse_applicant_options(st.get("applicant_target_raw"))
            if ap:
                conds.append({"cond_id": f"{nid}#C-applicant_type", "attribute": "applicant_type", "strength": "soft", "value": {"options": ap},
                              "source_field": "aply_trgt", "evidence": f"aply_trgt={st['applicant_target_raw']}"})
            else:
                skipped["kstartup_target_unparsed"] += 1
        notices.append({"notice_id": nid, "source": r["source_system"], "title": r["title"], "org": (r["org_names"] or [None])[0],
                        "executor": r.get("executor_org_name"), "category": r.get("category_major"), "category_mid": r.get("category_medium"),
                        "deadline": r.get("application_end"), "apply_status_kind": r["apply_status_kind"], "is_open": r["is_open"],
                        "detail_url": r["detail_url"], "fetched_at": r["fetched_at"], "conditions": conds, "text_requirements": "unparsed",
                        "text_sources": {"api": True, "attachment": bool((r.get("attachments") or {}).get("text_extracted"))},
                        "related_group_id": r.get("related_group_id"),
                        # 검색 필터(결정 C-6 ②, region_filter.py)와 목록 정렬용. 판정에는 쓰지 않는다
                        "region_concept_ids": r.get("region_concept_ids") or [], "region_scope_hint": r.get("region_scope_hint"),
                        "region_tags_hint": r.get("region_tags_hint") or [], "published_at": r.get("published_at"),
                        "application_start": r.get("application_start"),
                        # 에이전트 메타 답변(접수 기간·문의처)과 목록 카드의 지원 대상용. 판정에는 쓰지 않는다
                        "start": r.get("application_start"), "apply_url": r.get("apply_url"), "contact_text": r.get("contact_text"),
                        "contact_phone_raw": r.get("contact_phone_raw"),
                        "target": st.get("target_group_text") or st.get("applicant_target_raw"),
                        # 목록 '지원 금액 큰 순' 정렬·카드 표시용 어림값(amount.py). 판정에는 쓰지 않는다
                        "support_amount_max": support_amount(r.get("support_text"), r.get("body_text")),
                        # 개인 신청 가능 추정(individual.py). 검색의 '개인 창업자 공고만' 거르기에만 쓰고 판정에는 쓰지 않는다
                        "individual_hint": individual_hint(r["title"], r.get("eligibility_text"), st.get("target_group_text"))
                        if r["source_system"] in ("BIZINFO", "SMES24") else None,
                        "eligibility_sha256": fingerprint(r.get("eligibility_text")),
                        "scope_varies": varies_hit(r.get("eligibility_text"), r.get("body_text")),
                        "age_mismatch": age_mismatch_hit(st.get("business_age_raw"), r.get("eligibility_text"), r.get("body_text"))
                        if r["source_system"] == "KSTARTUP" else None})
    chunks = [{**c, "source": c["source_system"]} for c in _jsonl(d / "chunks.jsonl")]
    if archived:
        keep = _archived_chunk_ids(archived, d.name, int(os.environ.get("ARCHIVE_CHUNK_DAYS", "90")))
        ap = (archive or ARCHIVE) / "chunks.jsonl"
        if keep and ap.exists():
            chunks += [{**c, "source": c["source_system"], "is_open": False} for c in _jsonl(ap) if c["notice_id"] in keep]
        skipped["archived_notices"] = len(archived)
    return {"rg": rg, "notices": notices, "chunks": chunks, "skipped": dict(skipped), "cleaned_dir": str(d)}
