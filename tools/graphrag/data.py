"""정리 파일을 읽어 공고·구조화 조건·검색 청크를 만든다.

입력:
- 기업마당: data/bizinfo/parsed/<run>/notices.jsonl (+ 로컬 전용 extracted/ 첨부 텍스트가 있으면 청크에 포함)
- K-Startup: data/kstartup/processed/kstartup_cleaned.jsonl (동료 정리본, 수정 요청 반영 전)
  (+ 사람이 받은 첨부를 읽은 attachment_extractions/manual/ 이 있으면 청크에 포함. tools/import_kstartup_attachments.py)

원칙: 원문에 없는 값을 만들지 않는다. 읽지 못한 값은 조건을 만들지 않고 `skipped`에 기록한다.
"""
from __future__ import annotations

import glob
import json
import re
from collections import Counter
from pathlib import Path

from .evaluator import parse_age_options, parse_applicant_options, parse_business_age_options
from .regions import REPO, RegionGraph
from .text_guard import age_mismatch_hit, fingerprint, varies_hit

BIZ = REPO / "data" / "bizinfo"
KST = REPO / "data" / "kstartup" / "processed" / "kstartup_cleaned.jsonl"
# 사람이 공고 화면에서 받은 첨부만 읽은 결과(tools/import_kstartup_attachments.py). robots.txt 때문에 자동 수집하지 않는다
KST_EXTRACTED = REPO / "data" / "kstartup" / "attachment_extractions" / "manual"
ATT_LABELS = ("ELIGIBILITY", "EXCLUSION", "CRITERION", "BENEFIT", "PERIOD", "METHOD")
MIN_CHUNK = 20
MAX_CHUNK = 900
REDACT = re.compile(r"\[REDACTED[^\]]*\]")


def _jsonl(path: Path) -> list[dict]:
    # str.splitlines()는 문자열 안의 특수 줄바꿈에서 줄을 나누므로 \n으로만 나눈다
    return [json.loads(l) for l in path.read_text(encoding="utf-8").split("\n") if l.strip()]


def _split(text: str) -> list[str]:
    """문단 단위로 나누되 MAX_CHUNK를 넘으면 줄 단위로 합쳐 자른다."""
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > MAX_CHUNK and cur:
            out.append(cur.strip())
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur.strip())
    return out


def _chunk(notice_id: str, source: str, section: str, origin: str, text: str, start: int = 0) -> list[dict]:
    res = []
    for i, t in enumerate(_split(text)):
        if len(REDACT.sub("", t).strip()) < MIN_CHUNK:  # 대체 문자열만 있거나 너무 짧은 청크는 만들지 않는다
            continue
        res.append({"chunk_id": f"{notice_id}#{section}:{start + i}", "notice_id": notice_id, "source": source,
                    "section": section, "origin": origin, "text": t})
    return res


def load_bizinfo(rg: RegionGraph, skipped: Counter) -> tuple[list[dict], list[dict]]:
    run = (BIZ / "raw" / "LATEST").read_text().strip()
    rows = _jsonl(BIZ / "parsed" / run / "notices.jsonl")
    ext_dirs = sorted(glob.glob(str(BIZ / "extracted" / "*")))
    att: dict[str, list[dict]] = {}
    ed = Path(ext_dirs[-1]) if ext_dirs else None
    if ed and (ed / "extraction_report.json").exists():
        for it in json.loads((ed / "extraction_report.json").read_text(encoding="utf-8"))["items"]:
            if it["status"] in ("OK", "OK_OCR"):
                att.setdefault(it["notice_id"], []).append(it)
    notices, chunks = [], []
    for r in rows:
        nid = r["notice_id"]
        conds = []
        code = r.get("jurisdiction_sido_code")
        if code and f"REGION:{code}" in rg.nodes:  # 소관 기관이 시도일 때만. 해시태그는 근거로 쓰지 않는다(전 시도 태그 27%)
            conds.append({"cond_id": f"{nid}#C-region", "attribute": "region", "strength": "soft",
                          "value": {"concept_id": f"REGION:{code}"}, "source_field": "jrsdInsttNm",
                          "evidence": f"소관 기관 {r['jurisdiction_org_name']}"})
        else:
            skipped["bizinfo_no_region_condition"] += 1
        notices.append({"notice_id": nid, "source": "BIZINFO", "title": r["title"], "org": r.get("jurisdiction_org_name"),
                        "executor": r.get("executor_org_name") if r.get("executor_kind") == "ORG" else None,
                        "category": r.get("support_category_major"), "category_mid": r.get("support_category_medium"),
                        "deadline": (r.get("deadline_at") or "")[:10] or None, "apply_status_kind": r["apply_status_kind"],
                        "is_open": True, "detail_url": r["detail_url"], "fetched_at": r["fetched_at"],
                        "conditions": conds, "text_requirements": "unparsed",
                        "text_sources": {"api": True, "attachment": nid in att},
                        "eligibility_sha256": fingerprint(r.get("eligibility_criteria_text")),
                        "scope_varies": varies_hit(r.get("eligibility_criteria_text"), r.get("summary"))})
        # 청크: API 요약·자격 문구, 첨부의 자격·제외·기준·기간·방법·혜택 구간
        chunks += _chunk(nid, "BIZINFO", "title_summary", "API", r["title"] + "\n" + (r.get("summary") or ""))
        chunks += _chunk(nid, "BIZINFO", "eligibility_api", "API", r.get("eligibility_criteria_text") or "")
        for it in att.get(nid, []):
            tp = ed / it["text_file"]
            try:
                t = tp.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for s in it["sections"]:
                if s["label"] in ("ELIGIBILITY", "EXCLUSION", "CRITERION", "BENEFIT", "PERIOD", "METHOD"):
                    chunks += _chunk(nid, "BIZINFO", f"att_{s['label'].lower()}", "ATTACHMENT_OCR" if it["status"] == "OK_OCR" else "ATTACHMENT",
                                     t[s["start"]:s["end"]])
    return notices, chunks


def read_extraction(ed: Path) -> tuple[Path | None, dict[str, list[dict]]]:
    """첨부 추출 폴더 하나(ed/extraction_report.json) → (폴더, 공고별 읽은 파일 목록). 없으면 빈 목록."""
    att: dict[str, list[dict]] = {}
    if (ed / "extraction_report.json").exists():
        for it in json.loads((ed / "extraction_report.json").read_text(encoding="utf-8"))["items"]:
            if it["status"] in ("OK", "OK_OCR") and it.get("notice_id"):
                att.setdefault(it["notice_id"], []).append(it)
    return ed, att


def attachment_sections(ed: Path | None, items: list[dict], labels=ATT_LABELS):
    """공고 하나의 첨부 구간 (label, origin, 시작 위치, 글). 같은 공고문을 HWP·PDF로 함께 올린 경우가 많아 같은 글은 한 번만 낸다."""
    seen: set[str] = set()
    for it in items:
        try:
            t = (ed / it["text_file"]).read_text(encoding="utf-8", errors="ignore")
        except (OSError, TypeError):
            continue
        for s in it["sections"]:
            if s["label"] not in labels:
                continue
            seg = t[s["start"]:s["end"]]
            key = re.sub(r"\s+", "", seg)
            if not key or key in seen:
                continue
            seen.add(key)
            yield s["label"], ("ATTACHMENT_OCR" if it["status"] == "OK_OCR" else "ATTACHMENT"), s["start"], seg


def load_kstartup(rg: RegionGraph, skipped: Counter) -> tuple[list[dict], list[dict]]:
    notices, chunks = [], []
    ed, att = read_extraction(KST_EXTRACTED)
    for r in _jsonl(KST):
        nid = f"KSTARTUP:{r['announcement_id']}"
        s = r["source_api_fields"]
        conds = []
        rid = rg.resolve_abbr(r.get("support_region_raw"))
        if rid:
            conds.append({"cond_id": f"{nid}#C-region", "attribute": "region", "strength": "soft", "value": {"concept_id": rid},
                          "source_field": "supt_regin", "evidence": f"supt_regin={r['support_region_raw']}"})
        else:
            skipped["kstartup_region_unmapped"] += 1
        ba = parse_business_age_options(r.get("business_age_raw"))
        if ba:
            conds.append({"cond_id": f"{nid}#C-business_age", "attribute": "business_age", "strength": "hard", "value": ba,
                          "source_field": "biz_enyy", "evidence": f"biz_enyy={r['business_age_raw']}"})
        else:
            skipped["kstartup_business_age_unparsed"] += 1
        ag = parse_age_options(s.get("biz_trgt_age"))
        if ag:
            conds.append({"cond_id": f"{nid}#C-founder_age", "attribute": "founder_age", "strength": "soft", "value": {"ranges": ag},
                          "source_field": "biz_trgt_age", "evidence": f"biz_trgt_age={s.get('biz_trgt_age')}"})
        else:
            skipped["kstartup_age_unparsed"] += 1
        ap = parse_applicant_options(r.get("support_target_raw"))
        if ap:
            conds.append({"cond_id": f"{nid}#C-applicant_type", "attribute": "applicant_type", "strength": "soft", "value": {"options": ap},
                          "source_field": "aply_trgt", "evidence": f"aply_trgt={r['support_target_raw']}"})
        else:
            skipped["kstartup_target_unparsed"] += 1
        notices.append({"notice_id": nid, "source": "KSTARTUP", "title": r["title"], "org": r.get("organization"),
                        "executor": None, "category": (r.get("support_category_raw") or "").replace("&amp;", "&"), "category_mid": None,
                        "deadline": r.get("application_end"), "apply_status_kind": "DATE_RANGE", "start": r.get("application_start"),
                        "is_open": r.get("application_status_raw") == "Y", "detail_url": r.get("detail_url"),
                        "fetched_at": "2026-11-24", "conditions": conds, "text_requirements": "unparsed",
                        "text_sources": {"api": True, "attachment": nid in att},
                        "eligibility_sha256": fingerprint(r.get("eligibility_text")),
                        "scope_varies": varies_hit(r.get("eligibility_text"), r.get("announcement_body")),
                        "age_mismatch": age_mismatch_hit(r.get("business_age_raw"), r.get("eligibility_text"), r.get("announcement_body"))})
        t = r["title"] + "\n" + (r.get("announcement_body") or "")
        chunks += _chunk(nid, "KSTARTUP", "title_body", "API", t)
        for field, sec in (("eligibility_text", "eligibility_api"), ("support_details", "support_details"), ("evaluation_criteria", "evaluation")):
            chunks += _chunk(nid, "KSTARTUP", sec, "API", (r.get(field) or "").replace("\r\n", "\n").replace("\r", "\n"))
        n_sec: Counter = Counter()  # 같은 구역이 여러 파일·여러 곳에서 나와도 청크 ID가 겹치지 않게 번호를 이어 붙인다
        for label, origin, _, seg in attachment_sections(ed, att.get(nid, [])):  # 첨부 공고문(대부분 HWP)의 자격·제외 등 구간
            sec = f"att_{label.lower()}"
            n_sec[sec] += len(_split(seg))
            chunks += _chunk(nid, "KSTARTUP", sec, origin, seg, start=n_sec[sec] - len(_split(seg)))
    return notices, chunks


def load_all(rg: RegionGraph | None = None) -> dict:
    rg = rg or RegionGraph()
    skipped: Counter = Counter()
    bn, bc = load_bizinfo(rg, skipped)
    kn, kc = load_kstartup(rg, skipped)
    return {"rg": rg, "notices": bn + kn, "chunks": bc + kc, "skipped": dict(skipped)}
