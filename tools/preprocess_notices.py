#!/usr/bin/env python3
"""기업마당·K-Startup 원본을 공통 스키마의 '정리 층'으로 만든다 (표준 라이브러리 + tools/graphrag만 사용).

원칙
- 원본(raw)과 파싱 결과(parsed)는 바꾸지 않고 새 폴더(data/cleaned/<날짜>/)에 쓴다. 같은 입력이면 같은 결과(멱등).
- 정리는 **되돌릴 수 있는 것**만 한다: 줄바꿈·HTML 엔티티·공백, 필드 이름·ID 규칙, 기관명 분리, 날짜 형식, 상태 계산.
- 값을 추론하거나 정규화를 확정하지 않는다(나이·업력·업종 값, 옵션 관계, 요건 승인은 골든셋 뒤). 원문 값은 `*_raw`로 보존한다.
- 공공기관 연락처는 가리지 않는다(팀 결정). `[REDACTED…]` 같은 대체 문자열을 만들지 않는다.
- K-Startup은 동료 정리본이 아니라 원본(data/kstartup/raw/<날짜>_full)에서 다시 정리한다.
- 모집 중인 K-Startup 공고는 접수 시작일이 1년 이전이어도 포함한다.
- 중소벤처24는 기업마당·K-Startup과 겹치지 않는 공고만 고른 파일(data/smes24/notices.jsonl)을 읽는다. SMES24_ENABLED=1일 때만 넣는다
  (2026-12-23 사용자 결정·팀 검토 전). 끄면 이미 들어간 공고는 마감으로 이어진다(carry_closed).
- 기업마당 API는 마감 안 된 공고만 준다. 이전 정리층에 있었는데 이번 수집에 없는 기업마당 공고는 지우지 않고 CLOSED로 이어 둔다
  (사용자 결정 2026-11-29, 팀 검토 전, DATA-1: 정답셋·그래프·판정 기록이 가리키는 공고가 사라지지 않게. K-Startup은 원본에 마감 공고가 있다).

사용: python tools/preprocess_notices.py [--kstartup-raw data/kstartup/raw/<날짜>_full] [--today YYYY-MM-DD] [--no-latest]
      기본값: K-Startup은 가장 최근 *_full 폴더, 기준일(TODAY)은 기업마당 raw/LATEST 수집 날짜(같은 입력이면 같은 결과)
출력: data/cleaned/<날짜>/notices.jsonl, chunks.jsonl, cleaning_report.json, org_split_review.csv, related_groups.csv (로컬 전용)
"""
from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import html
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from attachment_sections import repair_sections  # noqa: E402
from graphrag.regions import REPO, RegionGraph  # noqa: E402

BIZ = REPO / "data" / "bizinfo"
KST_ATT = REPO / "data" / "kstartup" / "attachment_extractions" / "manual"  # 사람이 받은 K-Startup 첨부(import_kstartup_attachments.py)
SMES24 = REPO / "data" / "smes24" / "notices.jsonl"  # tools/collect_smes24.py select가 만든다
TODAY = "2026-11-24"  # main()이 기업마당 수집 날짜(--today)로 바꾼다
MIN_CHUNK, MAX_CHUNK = 20, 900
ENTITY = re.compile(r"&(?:[a-zA-Z]{2,8}|#\d{1,5});")
REDACT = re.compile(r"\[REDACTED[^\]]*\]")
APPLY_LABELS = {"aply_mthd_onli_rcpt_istc": "온라인 접수", "aply_mthd_eml_rcpt_istc": "이메일 접수", "aply_mthd_vst_rcpt_istc": "방문 접수",
                "aply_mthd_pssr_rcpt_istc": "우편 접수", "aply_mthd_fax_rcpt_istc": "팩스 접수", "aply_mthd_etc_istc": "기타 접수"}
ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍﻿"), None)


def _write_latest(path: Path, value: str) -> None:
    """LATEST 포인터를 원자적으로 바꾼다(같은 폴더 임시 파일 → os.replace). 반쯤 쓰인 LATEST를 다른 도구가 읽지 않게 한다.
    tools/pipeline/daily.write_latest와 같다(이 스크립트는 파일로 바로 돌아 패키지를 가져오지 않는다)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def sha(obj) -> str:
    b = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(b).hexdigest()


def clean_text(s: str | None) -> str | None:
    """줄바꿈·엔티티·공백만 정리한다. 내용은 바꾸지 않는다."""
    if s is None:
        return None
    s = html.unescape(s).translate(ZERO_WIDTH).replace(" ", " ").replace("\r\n", "\n").replace("\r", "\n")
    s = "\n".join(line.rstrip() for line in s.split("\n"))
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s or None


def norm_for_fidelity(s: str | None) -> str:
    """원본과 정리본이 '공백·엔티티 차이'만 있는지 비교하는 기준."""
    return re.sub(r"\s+", " ", html.unescape(s or "").replace(" ", " ").translate(ZERO_WIDTH)).strip()


def iso_date(d: str | None) -> str | None:
    if not d:
        return None
    d = d.strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(d[:10] if fmt == "%Y-%m-%d" else d, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def split_org(raw: str | None) -> dict:
    """K-Startup 기관 문자열 -> 기관 목록과 직함. 규칙으로만 나누고 원문은 보존한다."""
    raw = (raw or "").strip()
    names, roles, flags = [], [], []
    # 기관 여럿은 쉼표·빗금·세미콜론으로 나열된다(예: "중소벤처기업부 / 중소벤처기업진흥공단", 2026-12-03 빗금 추가 ORG-1)
    # 직함은 여기서 떼지 않는다. 예전에는 띄어 쓴 마지막 낱말 전체를 직함으로 봐서 "재단법인 서울창조경제혁신센터장"이
    # 기관 "재단법인"이 됐다. 직함 떼기는 split_org_titles(ORG-1, org_names.py)가 한 곳에서 한다(2026-12-03).
    for part in [p.strip() for p in re.split(r"[,/;]", raw) if p.strip()]:
        names.append(part)
        roles.append(None)
    if len(names) > 1:
        flags.append("multiple_orgs")
    return {"org_raw": raw, "org_names": names, "org_role_titles": roles, "org_flags": sorted(set(flags))}


def norm_title_key(title: str) -> str:
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title)
    t = re.sub(r"20\d\d\s*년?|제?\s*\d+\s*(?:차|회|기|분기)|상반기|하반기|연장|재공고|재모집|추가\s*모집|모집\s*공고|공고|모집|안내|\s+", "", t)
    return t


def signals(title: str) -> list[str]:
    return [k for k in ("연장", "재공고", "재모집", "추가모집", "추가 모집", "정정", "변경") if k in title]


# 첨부에서 가져오는 구역 → 구역 이름. 제출 서류(documents)와 어느 구역에도 들지 못한 글(rest)은 따로 documents.jsonl에 둔다(split_documents)
ATT_SECTIONS = {"ELIGIBILITY": "eligibility", "EXCLUSION": "exclusion", "CRITERION": "criterion", "BENEFIT": "benefit",
                "PERIOD": "period", "METHOD": "method", "DOCUMENT": "documents"}
APART = ("att_documents@", "att_rest@")


def with_rest(sections: list[dict], length: int) -> list[dict]:
    """구역 목록에 어느 구역에도 들지 못한 글(첫 제목 앞, 문의처 제목 뒤)을 REST로 더한다.
    구역은 다음 제목까지라 문의처 뒤의 유의사항, 제목을 못 알아본 글의 지원 금액까지 버려졌다. 원문만 보고 쓴 질문 120개 중 35개의 답이
    이렇게 빠지거나 서류를 물을 때만 쓰는 구역에 묻혀 있었다(2027-01-01)."""
    out, at = [], 0
    for s in sorted((s for s in sections if s["label"] in ATT_SECTIONS), key=lambda s: s["start"]):
        if s["start"] > at:
            out.append({"label": "REST", "start": at, "end": s["start"]})
        out.append(s)
        at = max(at, s["end"])
    return out + ([{"label": "REST", "start": at, "end": length}] if at < length else [])


def split_documents(chunks: list[dict]) -> tuple[list[dict], list[dict]]:
    """(나머지 청크, 제출 서류·구역 밖 청크). 2027-01-01까지 제출 서류 구역은 버려져 "이 공고 제출 서류 알려줘"에 답하지 못했다.
    chunks.jsonl에 섞으면 이미 검수한 공고가 "원문 바뀜"이 되고 검색 색인도 다시 만들어야 해서 파일을 나눈다."""
    docs = [c for c in chunks if c["section"].startswith(APART)]
    return [c for c in chunks if not c["section"].startswith(APART)], docs


def split_long_line(line: str) -> list[str]:
    """MAX_CHUNK보다 긴 한 줄(줄바꿈이 사라진 중소벤처24 글)을 빈칸에서 나눈다. 그보다 짧은 줄은 그대로 둔다."""
    parts = []
    while len(line) >= MAX_CHUNK:
        at = line.rfind(" ", MAX_CHUNK // 2, MAX_CHUNK - 1)
        at = at if at > 0 else MAX_CHUNK - 1
        parts.append(line[:at])
        line = line[at:].lstrip()
    return parts + [line]


def chunk(nid: str, source: str, section: str, origin: str, text: str | None, meta: dict, span: dict | None = None) -> list[dict]:
    if not text:
        return []
    out, cur, i = [], "", 0
    def flush():
        nonlocal cur, i
        t = cur.strip()
        if len(REDACT.sub("", t).strip()) >= MIN_CHUNK:
            c = {"chunk_id": f"{nid}#{section}:{i}", "notice_id": nid, "source_system": source, "section": section, "origin": origin, "text": t,
                 "content_hash": sha(t.encode("utf-8")), **meta}
            if span:
                c["source_span"] = span
            out.append(c)
            i += 1
        cur = ""
    lines = text.split("\n")
    if source == "SMES24":  # 다른 출처까지 나누면 이미 검수한 공고가 "원문 바뀜"이 되고 색인도 다시 만들어야 한다
        lines = [part for whole in lines for part in split_long_line(whole)]
    for line in lines:
        if len(cur) + len(line) + 1 > MAX_CHUNK and cur:
            flush()
        cur += line + "\n"
    flush()
    return out


def extraction_dirs(root: Path) -> tuple[Path | None, list[Path]]:
    """첨부 추출 폴더 고르기: (가장 최근 추출 폴더, 사람이 보충한 00_manual_* 폴더들).
    00_manual_*: 사람이 내려받아 보충한 첨부(최신 추출 폴더 선택에 끼지 않는다).
    추출 보고서(extraction_report.json)가 없는 폴더는 고르지 않는다(2026-12-16): 신청 양식 캐시 extracted/forms(2026-12-08)가
    이름순으로 날짜 폴더보다 뒤라 최신 추출 폴더로 뽑혀, 운영 서버에서 기업마당 첨부 청크가 하나도 만들어지지 않았다."""
    all_ed = sorted(Path(d) for d in glob.glob(str(root / "*")))
    ed = [d for d in all_ed if not d.name.startswith("00_manual_") and (d / "extraction_report.json").exists()]
    supp = [d for d in all_ed if d.name.startswith("00_manual_")]
    return (ed[-1] if ed else None), supp


def clean_bizinfo(rg: RegionGraph, report: Counter, changed: Counter) -> tuple[list[dict], list[dict]]:
    run = (BIZ / "raw" / "LATEST").read_text().strip()
    rows = [json.loads(l) for l in (BIZ / "parsed" / run / "notices.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]
    edir, supp = extraction_dirs(BIZ / "extracted")
    att: dict[str, list[dict]] = defaultdict(list)
    prev: dict[str, list[dict]] = defaultdict(list)
    if edir and (edir / "extraction_report.json").exists():
        for it in json.loads((edir / "extraction_report.json").read_text(encoding="utf-8"))["items"]:
            if it["status"] in ("OK", "OK_OCR"):
                att[it["notice_id"]].append(it)
            elif it["status"] == "DISTRIBUTION_DOC_UNSUPPORTED":
                prev[it["notice_id"]].append(it)  # 배포용 hwp: 본문은 복사 방지 대상이라 읽지 않고, 파일에 저장된 미리보기(PrvText)만 쓴다
    for sd in supp:
        if (sd / "extraction_report.json").exists():
            for it in json.loads((sd / "extraction_report.json").read_text(encoding="utf-8"))["items"]:
                if it["status"] in ("OK", "OK_OCR") and it.get("notice_id"):
                    it["_dir"] = str(sd)
                    it["origin_note"] = "MANUAL_SUPPLEMENT"
                    att[it["notice_id"]].append(it)
                    prev.pop(it["notice_id"], None) if it["notice_id"] in prev and "공고문" in it["file"] else None  # 본문이 PDF로 보충되면 미리보기는 쓰지 않는다
    raw_title = {}
    for pg in sorted(glob.glob(str(BIZ / "raw" / run / "page_*.json"))):
        for it in json.loads(Path(pg).read_text(encoding="utf-8"))["jsonArray"]:
            raw_title[it["pblancId"]] = it["pblancNm"]
    notices, chunks = [], []
    for r in rows:
        nid = r["notice_id"]
        code = r.get("jurisdiction_sido_code")
        region_ids = [f"REGION:{code}"] if code and f"REGION:{code}" in rg.nodes else []
        texts = {k: clean_text(r.get(k)) for k in ("summary", "eligibility_criteria_text", "apply_method_text", "contact_text")}
        for k in texts:
            if texts[k] != r.get(k):
                changed[f"bizinfo.{k}"] += 1
        t_raw = raw_title.get(r["source_id"], r["title"])
        title = re.sub(r"\s+", " ", t_raw).strip()
        if title != t_raw:
            changed["bizinfo.title"] += 1
        n = {"notice_id": nid, "source_system": "BIZINFO", "source_id": r["source_id"], "title": title, "title_raw": t_raw,
             "detail_url": r["detail_url"], "published_at": r.get("published_at"), "source_updated_at": r.get("source_updated_at"),
             "application_start": r.get("application_start_date"), "application_end": r.get("application_end_date"), "deadline_at": r.get("deadline_at"),
             "apply_status_kind": r["apply_status_kind"], "is_open": True,
             "period_status": "OPEN_WITH_DEADLINE" if r.get("deadline_at") else "OPEN_NO_DATE_DEADLINE",
             "org_raw": r.get("jurisdiction_org_name"), "org_names": [r["jurisdiction_org_name"]] if r.get("jurisdiction_org_name") else [], "org_role_titles": [None], "org_flags": [],
             "executor_org_name": r.get("executor_org_name") if r.get("executor_kind") == "ORG" else None, "executor_kind": r.get("executor_kind"),
             "category_major": r.get("support_category_major"), "category_medium": r.get("support_category_medium"),
             "region_raw": None, "region_concept_ids": region_ids, "region_source": "jurisdiction_org_sido" if region_ids else None,
             "region_scope_hint": r.get("region_scope_hint"), "region_tags_hint": r.get("region_tags"),
             "structured": {"target_group_text": r.get("target_group_text")},
             "eligibility_text": texts["eligibility_criteria_text"], "body_text": texts["summary"], "support_text": None, "evaluation_text": None,
             "apply_method_text": texts["apply_method_text"], "apply_url": r.get("apply_url"), "contact_text": texts["contact_text"],
             "is_integrated": None, "program_name": None, "attachments": {"count": len(r.get("attachment_ids", [])), "text_extracted": len(att.get(nid, [])), "preview_only": len(prev.get(nid, []))},
             "fetched_at": r["fetched_at"], "version": r["version"], "is_latest": r["is_latest"], "raw_hash": r["raw_hash"], "source_run": run}
        n["content_hash"] = sha({k: n[k] for k in ("title", "eligibility_text", "body_text", "apply_method_text", "application_start", "application_end", "category_major")})
        notices.append(n)
        meta = {"is_open": True, "region_concept_ids": region_ids}
        chunks += chunk(nid, "BIZINFO", "title_summary", "API", f"{title}\n{texts['summary'] or ''}", meta)
        chunks += chunk(nid, "BIZINFO", "eligibility_api", "API", texts["eligibility_criteria_text"], meta)
        chunks += chunk(nid, "BIZINFO", "apply_method", "API", texts["apply_method_text"], meta)
        for fi, it in enumerate(att.get(nid, [])):
            try:
                t = (Path(it.get("_dir") or edir) / it["text_file"]).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                report["bizinfo_attachment_text_unreadable"] += 1
                continue
            for s in with_rest(repair_sections(it["sections"], t), len(t)):
                chunks += chunk(nid, "BIZINFO", f"att_{ATT_SECTIONS.get(s['label'], 'rest')}@f{fi}-{s['start']}", "ATTACHMENT_OCR" if it["status"] == "OK_OCR" else "ATTACHMENT",
                                clean_text(t[s["start"]:s["end"]]), meta, {"file": it["file"], "start": s["start"], "end": s["end"]})
        for it in prev.get(nid, []):
            t = read_preview(it["file"])
            if t:
                report["bizinfo_distribution_doc_preview_chunks"] += 1
                chunks += chunk(nid, "BIZINFO", "att_preview", "ATTACHMENT_PREVIEW", clean_text(t), meta, {"file": it["file"], "note": "배포용 문서의 저장된 미리보기(앞 1,022자). 본문 전체가 아니며 요건 판정 근거로 쓰지 않는다"})
    return notices, chunks


def split_org_titles(notices: list[dict], rg: RegionGraph, use_llm: bool = False) -> dict:
    """공고·수행 기관 이름에서 직함을 뗀다(ORG-1, org_names.py). 원문은 org_raw·executor_org_raw에 남는다.

    split_org(띄어 쓴 직함)가 이미 뗀 이름은 건드리지 않는다. LLM은 use_llm이고 키가 있을 때만 쓴다."""
    import org_names as O

    names = [O.clean_name(x) for n in notices for x in (n.get("org_names") or [])] + [O.clean_name(n["executor_org_name"]) for n in notices if n.get("executor_org_name")]
    ask = None
    if use_llm:
        try:
            from dotenv import load_dotenv
            load_dotenv(REPO / ".env")
        except ImportError:
            pass
        ask = O.openai_asker()
    sp = O.OrgTitleSplitter(names, (x.get("name") for x in rg.nodes.values()), O.load_table(), ask)
    changed = []
    for n in notices:
        roles = list(n.get("org_role_titles") or [None] * len(n.get("org_names") or []))
        for i, name in enumerate(n.get("org_names") or []):
            name = n["org_names"][i] = O.clean_name(name)
            if i < len(roles) and roles[i]:
                continue
            org, title, how = sp.split(name)
            if title:
                n["org_names"][i] = org
                roles[i] = title
                n["org_flags"] = sorted(set(n.get("org_flags") or []) | {f"title_split_{how}"})
                changed.append((name, org, title, how))
        if n.get("org_names"):
            n["org_role_titles"] = roles
        if n.get("executor_org_name"):
            n["executor_org_name"] = O.clean_name(n["executor_org_name"])
        if n.get("executor_org_name") and not n.get("executor_role_title"):
            org, title, how = sp.split(n["executor_org_name"])
            if title:
                n["executor_org_raw"] = n["executor_org_name"]
                n["executor_org_name"], n["executor_role_title"] = org, title
                changed.append((n["executor_org_raw"], org, title, how))
    if sp.new_entries:
        O.save_table(sp.table)
    by_how = Counter(h for *_, h in changed)
    return {"split": len(changed), "distinct_names": len({c[0] for c in changed}), "by_method": dict(by_how),
            "llm": {"enabled": bool(ask), "model": getattr(ask, "model", None), "new_table_entries": len(sp.new_entries)},
            "unresolved_title_like": sp.stats.get("unresolved", 0) + sp.stats.get("llm_undecided", 0)}


def read_preview(fname: str) -> str:
    """배포용 hwp의 PrvText(문서가 스스로 저장한 평문 미리보기)를 읽는다. 본문 암호는 풀지 않는다."""
    try:
        import olefile
    except ImportError:  # olefile이 없으면 미리보기만 건너뛴다(본문 추출 결과는 그대로 쓴다)
        return ""
    for f in sorted(glob.glob(str(BIZ / "files" / "*" / fname))):
        try:
            return olefile.OleFileIO(f).openstream("PrvText").read().decode("utf-16le", errors="replace")
        except Exception:
            continue
    return ""


def kstartup_attachments(report: Counter) -> dict[str, list[dict]]:
    """사람이 공고 화면에서 받은 K-Startup 첨부를 읽은 결과(tools/import_kstartup_attachments.py → attachment_extractions/manual).
    robots.txt가 첨부 경로를 금지해 자동 수집은 하지 않는다(사용자 결정 2026-12-03, 팀 검토 전)."""
    att: dict[str, list[dict]] = defaultdict(list)
    if (KST_ATT / "extraction_report.json").exists():
        for it in json.loads((KST_ATT / "extraction_report.json").read_text(encoding="utf-8"))["items"]:
            if it["status"] in ("OK", "OK_OCR") and it.get("notice_id"):
                att[it["notice_id"]].append(it)
    report["kstartup_manual_attachment_notices"] = len(att)
    return att


def clean_kstartup(rg: RegionGraph, kraw: Path, report: Counter, changed: Counter) -> tuple[list[dict], list[dict], list[dict]]:
    katt = kstartup_attachments(report)
    allr = [json.loads(l) for l in (kraw / "announcements_all.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]
    one = {str(r["pbanc_sn"]) for r in (json.loads(l) for l in (kraw / "announcements_1y.jsonl").read_text(encoding="utf-8").split("\n") if l.strip())}
    sel = [r for r in allr if str(r["pbanc_sn"]) in one or r.get("rcrt_prgs_yn") == "Y"]
    report["kstartup_selected_by_1y"] = len(one)
    report["kstartup_added_open_outside_1y"] = len(sel) - len(one)
    notices, chunks, org_review = [], [], []
    for r in sel:
        sn = str(r["pbanc_sn"])
        nid = f"KSTARTUP:{sn}"
        T = {k: clean_text(r.get(k)) for k in ("pbanc_ctnt", "aply_trgt_ctnt", "aply_excl_trgt_ctnt", "prfn_matr", "support_ctnt", "eval_method")}
        for k, v in T.items():
            if v != r.get(k):
                changed[f"kstartup.{k}"] += 1
        title = re.sub(r"\s+", " ", r["biz_pbanc_nm"]).strip()
        if title != r["biz_pbanc_nm"]:
            changed["kstartup.title"] += 1
        cat = clean_text(r.get("supt_biz_clsfc"))
        if cat != r.get("supt_biz_clsfc"):
            changed["kstartup.supt_biz_clsfc"] += 1
        org = split_org(r.get("pbanc_ntrp_nm"))
        if org["org_flags"]:
            org_review.append({"notice_id": nid, "org_raw": org["org_raw"], "org_names": " | ".join(org["org_names"]), "role_titles": " | ".join(x or "" for x in org["org_role_titles"]), "flags": ",".join(org["org_flags"])})
        start, end = iso_date(r.get("pbanc_rcpt_bgng_dt")), iso_date(r.get("pbanc_rcpt_end_dt"))
        is_open = r.get("rcrt_prgs_yn") == "Y"
        rid = rg.resolve_abbr(r.get("supt_regin"))
        if not rid and r.get("supt_regin"):
            report["kstartup_region_unmapped"] += 1
        am = {k: clean_text(r.get(k)) for k in ("aply_mthd_onli_rcpt_istc", "aply_mthd_eml_rcpt_istc", "aply_mthd_vst_rcpt_istc", "aply_mthd_pssr_rcpt_istc", "aply_mthd_fax_rcpt_istc", "aply_mthd_etc_istc")}
        am = {k: v for k, v in am.items() if v}
        gu = r.get("biz_gdnc_url")
        flags = []
        if gu and re.match(r"https?://https?:?/", gu):
            flags.append("guide_url_malformed")
        n = {"notice_id": nid, "source_system": "KSTARTUP", "source_id": sn, "title": title, "title_raw": r["biz_pbanc_nm"],
             "detail_url": r.get("detl_pg_url"), "published_at": None, "source_updated_at": None,
             "application_start": start, "application_end": end, "deadline_at": f"{end}T23:59:59+09:00" if end else None,
             "apply_status_kind": "DATE_RANGE" if start and end else "UNPARSED", "is_open": is_open,
             "period_status": ("OPEN_WITH_DEADLINE" if is_open else "CLOSED") if end else "NO_DATE",
             **org, "executor_org_name": None, "executor_kind": None, "operating_dept": clean_text(r.get("biz_prch_dprt_nm")),
             "org_kind": r.get("sprv_inst"), "category_major": cat, "category_medium": None,
             "region_raw": r.get("supt_regin"), "region_concept_ids": [rid] if rid else [], "region_source": "supt_regin" if rid else None,
             "region_scope_hint": None, "region_tags_hint": None,
             "structured": {"business_age_raw": r.get("biz_enyy"), "founder_age_raw": r.get("biz_trgt_age"), "applicant_target_raw": r.get("aply_trgt")},
             "eligibility_text": T["aply_trgt_ctnt"], "exclusion_text": T["aply_excl_trgt_ctnt"], "preferred_text": T["prfn_matr"], "body_text": T["pbanc_ctnt"],
             "support_text": T["support_ctnt"], "evaluation_text": T["eval_method"], "apply_method_text": "\n".join(f"{APPLY_LABELS[k]}: {v}" for k, v in am.items()) or None,
             "apply_methods": am, "apply_url": r.get("biz_aply_url"), "guide_url": gu, "guide_url_flags": flags,
             "contact_phone_raw": r.get("prch_cnpl_no"), "contact_text": None,
             "is_integrated": r.get("intg_pbanc_yn") == "Y", "program_name": clean_text(r.get("intg_pbanc_biz_nm")),
             "attachments": {"count": None, "text_extracted": len(katt.get(nid, [])),
                             "note": "API에 첨부 칸이 없고 robots.txt가 첨부 경로를 금지. 사람이 받은 파일만 읽는다"},
             "fetched_at": TODAY, "version": 1, "is_latest": True, "raw_hash": sha(r), "source_run": kraw.name}
        n["content_hash"] = sha({k: n[k] for k in ("title", "eligibility_text", "body_text", "support_text", "evaluation_text", "apply_method_text", "application_start", "application_end", "category_major")})
        notices.append(n)
        meta = {"is_open": is_open, "region_concept_ids": n["region_concept_ids"]}
        chunks += chunk(nid, "KSTARTUP", "title_body", "API", f"{title}\n{T['pbanc_ctnt'] or ''}", meta)
        for key, sec in (("aply_trgt_ctnt", "eligibility_api"), ("aply_excl_trgt_ctnt", "exclusion_api"), ("prfn_matr", "preferred_api"), ("support_ctnt", "support_details"), ("eval_method", "evaluation")):
            chunks += chunk(nid, "KSTARTUP", sec, "API", T[key], meta)
        chunks += chunk(nid, "KSTARTUP", "apply_method", "API", n["apply_method_text"], meta)
        seen: set[str] = set()  # 같은 공고문을 HWP·PDF로 함께 올린 경우가 많아 같은 글은 한 번만
        for fi, it in enumerate(katt.get(nid, [])):
            try:
                t = (KST_ATT / it["text_file"]).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                report["kstartup_attachment_text_unreadable"] += 1
                continue
            for s in with_rest(repair_sections(it["sections"], t), len(t)):
                seg = clean_text(t[s["start"]:s["end"]])
                key = re.sub(r"\s+", "", seg or "")
                if not key or key in seen:
                    continue
                seen.add(key)
                chunks += chunk(nid, "KSTARTUP", f"att_{ATT_SECTIONS.get(s['label'], 'rest')}@f{fi}-{s['start']}", "ATTACHMENT_OCR" if it["status"] == "OK_OCR" else "ATTACHMENT",
                                seg, meta, {"file": it["file"], "start": s["start"], "end": s["end"], "note": "사람이 받은 첨부"})
    return notices, chunks, org_review


def smes24_text(s: str | None) -> str | None:
    """중소벤처24 글은 엔티티가 두 번 감싸져 온다(&amp;nbsp; → &nbsp; → 공백)."""
    return clean_text(html.unescape(s)) if s else None


# 중소벤처24 사업 유형 -> 기업마당 대분류. 대상 이름일 뿐인 '소상공인'은 분야를 알 수 없어 기타로 둔다
SMES24_CATEGORY = {"기술": "기술", "수출": "수출"}
# 기관 칸이 빈 공고는 연계 사이트 이름만 있다. 사이트 이름을 그 사이트를 운영하는 기관 이름으로 바꾼다
SMES24_SITE_ORG = {"SMTECH": "중소기업기술정보진흥원"}


def clean_smes24(path: Path, today: str, auto: Path | None = None) -> tuple[list[dict], list[dict]]:
    """고른 중소벤처24 공고(기업마당·K-Startup과 겹치지 않는 것). 접수 기간·주소·지역은 사람이 확인한 값(checked)을 쓴다.

    API의 끝나는 날(pblancEndDt)은 사업기간 끝이거나 2099-12-31인 공고가 있어 마감일로 쓰지 않는다."""
    notices, chunks, seen = [], [], set()
    # 사람이 고른 파일이 먼저다. 같은 번호가 자동으로 넣은 파일에도 있으면 뒤의 것은 버린다
    files = [p for p in (path, auto) if p and p.exists()]
    for src, r in ((p, json.loads(l)) for p in files for l in p.read_text(encoding="utf-8").split("\n") if l.strip()):
        if r["pblancSeq"] in seen:
            continue
        seen.add(r["pblancSeq"])
        sn, ck = str(r["pblancSeq"]), r["checked"]
        nid = f"SMES24:{sn}"
        title = re.sub(r"\s+", " ", smes24_text(r["pblancNm"]) or "").strip()
        T = {k: smes24_text(r.get(k)) for k in ("policyCnts", "sportTrget", "sportCnts", "sportMg", "reqstRcept", "refrnc")}
        support = "\n".join(x for x in (T["sportCnts"], T["sportMg"]) if x) or None
        site_texts = ck.get("site_texts") or {}  # API 글이 모자라거나 옛 회차인 공고: 원래 사이트에서 사람이 옮긴 글을 대신 쓴다
        for k, f in (("sportTrget", "eligibility_text"), ("reqstRcept", "apply_method_text"), ("refrnc", "contact_text")):
            T[k] = clean_text(site_texts.get(f)) or T[k]
        support, exclusion = clean_text(site_texts.get("support_text")) or support, clean_text(site_texts.get("exclusion_text"))
        tags = ck.get("region") or None
        start, end, close_after = ck.get("application_start"), ck.get("application_end"), ck.get("close_after")
        last_day = end or close_after  # 마감일이 없는 공고(예산 소진 시까지)는 사업이 끝나는 날 뒤에 내린다
        is_open = bool(last_day) and last_day >= today
        site = clean_text(r.get("cntcInsttNm"))
        org = split_org(clean_text(r.get("sportInsttNm")) or SMES24_SITE_ORG.get(site, site))
        updated = (r.get("updDt") or "")[:19].replace(" ", "T")
        n = {"notice_id": nid, "source_system": "SMES24", "source_id": sn, "title": title, "title_raw": r["pblancNm"],
             "detail_url": ck["detail_url"], "published_at": None, "source_updated_at": f"{updated}+09:00" if updated else None,
             "application_start": start, "application_end": end, "deadline_at": f"{end}T23:59:59+09:00" if end else None,
             "apply_status_kind": "DATE_RANGE" if end else "UNTIL_BUDGET_EXHAUSTED", "is_open": is_open,
             "period_status": "CLOSED" if not is_open else "OPEN_WITH_DEADLINE" if end else "OPEN_NO_DATE_DEADLINE",
             **org, "executor_org_name": None, "executor_kind": None,
             "category_major": SMES24_CATEGORY.get(r.get("bizType"), "기타"), "category_medium": clean_text(r.get("sportType")),
             "region_raw": None, "region_concept_ids": [], "region_source": None,
             "region_scope_hint": None if not tags else "ALL_SIDO_TAGGED" if tags == ["전국"] else "SPECIFIC_SIDO_TAGGED", "region_tags_hint": tags,
             "structured": {"target_group_text": None},
             "eligibility_text": T["sportTrget"], "exclusion_text": exclusion, "body_text": T["policyCnts"], "support_text": support, "evaluation_text": None,
             "apply_method_text": T["reqstRcept"], "apply_url": None, "contact_text": T["refrnc"], "is_integrated": None, "program_name": None,
             "texts_from_site": sorted(k for k in site_texts if k.endswith("_text")), "origin_site": r.get("cntcInsttNm"), "deadline_source": ck.get("deadline_source"),
             "attachments": {"count": 1 if r.get("pblancFileUrl") else 0, "text_extracted": 0},
             "fetched_at": r["fetched_at"], "version": 1, "is_latest": True, "raw_hash": sha(r), "source_run": src.name}
        n["content_hash"] = sha({k: n[k] for k in ("title", "eligibility_text", "exclusion_text", "body_text", "support_text", "apply_method_text", "application_start", "application_end", "category_major")})
        notices.append(n)
        meta = {"is_open": is_open, "region_concept_ids": []}
        for sec, text in (("title_summary", f"{title}\n{T['policyCnts'] or ''}"), ("eligibility_api", T["sportTrget"]),
                          ("support_details", support), ("apply_method", T["reqstRcept"])):
            chunks += chunk(nid, "SMES24", sec, "API", text, meta)
        if exclusion:  # 원래 공고에 붙은 그림에서 옮긴 글이라 첨부로 둔다
            chunks += chunk(nid, "SMES24", "att_exclusion@f0-0", "ATTACHMENT", exclusion, meta,
                            {"file": site_texts["exclusion_file"], "start": 0, "end": len(exclusion)})
    return notices, chunks


def related_groups(notices: list[dict]) -> list[dict]:
    """제목이 비슷하고 기관이 같은 공고 묶음 **후보**. SUPERSEDES를 확정하지 않는다."""
    buckets: dict[str, list[dict]] = defaultdict(list)
    for n in notices:
        org = n["org_names"][0] if n["org_names"] else ""
        key = norm_title_key(n["title"])
        if len(key) >= 8 and org:
            buckets[sha(f"{org}|{key}".encode())[:10]].append(n)
    rows = []
    for gid, ns in buckets.items():
        if len(ns) < 2:
            continue
        for n in ns:
            n["related_group_id"] = f"RG:{gid}"
        for n in ns:
            rows.append({"related_group_id": f"RG:{gid}", "notice_id": n["notice_id"], "title": n["title"], "org": n["org_names"][0],
                         "signals": ",".join(signals(n["title"])), "start": n.get("application_start") or ""})
    for n in notices:
        n.setdefault("related_group_id", None)
    return rows


def validate(notices: list[dict], chunks: list[dict], kraw: Path, report: dict) -> dict:
    v = {}
    ids = [n["notice_id"] for n in notices]
    v["notice_count"] = len(ids)
    v["notice_id_duplicates"] = len(ids) - len(set(ids))
    cids = [c["chunk_id"] for c in chunks]
    v["chunk_count"] = len(cids)
    v["chunk_id_duplicates"] = len(cids) - len(set(cids))
    idset = set(ids)
    v["chunks_without_notice"] = sum(1 for c in chunks if c["notice_id"] not in idset)
    v["chunks_shorter_than_min"] = sum(1 for c in chunks if len(c["text"]) < MIN_CHUNK)
    txt_fields = ("title", "eligibility_text", "exclusion_text", "preferred_text", "body_text", "support_text", "evaluation_text", "apply_method_text", "contact_text")
    v["texts_with_CR"] = sum(1 for n in notices for f in txt_fields if n.get(f) and "\r" in n[f])
    v["texts_with_html_entity"] = sum(1 for n in notices for f in txt_fields if n.get(f) and ENTITY.search(n[f]))
    v["texts_with_REDACTED"] = sum(1 for n in notices for f in txt_fields if n.get(f) and REDACT.search(n[f])) + sum(1 for c in chunks if REDACT.search(c["text"]))
    # 원본 충실도: 공백·엔티티 차이를 무시하면 원본과 같아야 한다
    allr = {str(json.loads(l)["pbanc_sn"]): json.loads(l) for l in (kraw / "announcements_all.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()}
    mapping = {"eligibility_text": "aply_trgt_ctnt", "body_text": "pbanc_ctnt", "support_text": "support_ctnt", "evaluation_text": "eval_method", "preferred_text": "prfn_matr", "exclusion_text": "aply_excl_trgt_ctnt"}
    fid_bad = fid_all = gone = 0
    for n in notices:
        if n["source_system"] != "KSTARTUP":
            continue
        raw = allr.get(n["source_id"])
        if raw is None:  # 앞 스냅숏에서 이어 온 공고(carry_closed)는 이번 원본에 없는 것이 정상이다(2026-12-25: 여기서 멈춰 수집이 하루 넘게 실패)
            gone += 1
            continue
        for f, rf in mapping.items():
            fid_all += 1
            if norm_for_fidelity(n.get(f)) != norm_for_fidelity(raw.get(rf)):
                fid_bad += 1
        fid_all += 2
        fid_bad += (n["detail_url"] != raw.get("detl_pg_url")) + (n["guide_url"] != raw.get("biz_gdnc_url"))
    v["kstartup_fidelity_fields_checked"] = fid_all
    v["kstartup_fidelity_mismatch"] = fid_bad
    v["kstartup_not_in_raw"] = gone
    v["notices_by_source"] = dict(Counter(n["source_system"] for n in notices))
    v["open_by_source"] = dict(Counter(n["source_system"] for n in notices if n["is_open"]))
    v["start_after_end"] = sum(1 for n in notices if n["application_start"] and n["application_end"] and n["application_start"] > n["application_end"])
    v["open_but_deadline_passed"] = sum(1 for n in notices if n["is_open"] and n["application_end"] and n["application_end"] < TODAY)
    v["chunks_by_source_section"] = {f"{k[0]}:{k[1]}": c for k, c in sorted(Counter((c["source_system"], c["section"]) for c in chunks).items())}
    sz = sorted(len(c["text"]) for c in chunks)
    v["chunk_len_min_median_p95_max"] = [sz[0], sz[len(sz) // 2], sz[int(len(sz) * .95)], sz[-1]]
    return v


def carry_closed(prev_dir: Path | None, notices: list[dict], chunks: list[dict]) -> tuple[list[dict], list[dict], dict]:
    """이전 정리층 공고 중 이번 수집에 없는 것을 CLOSED로 이어 붙인다. 이전 값은 그대로 두고 상태만 바꾼다.

    기업마당은 API가 모집 중 공고만 주므로 사라지면 마감(NOT_IN_CURRENT_API)이다. K-Startup은 수집 범위가 "접수 시작일 1년 이내"라
    오래된 공고가 범위 밖으로 빠진다(OUT_OF_COLLECTION_WINDOW). 2026-12-01 전에는 기업마당만 이어 붙여, 11-30 수집에서 범위를 벗어난
    K-Startup 마감 공고 45개가 스냅숏과 보관소 어디에도 남지 않았다(Aura에만 남음).
    """
    if not prev_dir or not (prev_dir / "notices.jsonl").exists():
        return [], [], {"from": None, "notices": 0}
    have = {n["notice_id"] for n in notices}
    rows = [json.loads(l) for l in (prev_dir / "notices.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]
    carried = []
    for r in rows:
        if r["notice_id"] in have:
            continue
        why = "NOT_IN_CURRENT_API" if r["source_system"] == "BIZINFO" else "OUT_OF_COLLECTION_WINDOW"
        r = {**r, "is_open": False, "period_status": "CLOSED", "closed_reason": r.get("closed_reason") or why,
             "closed_detected_at": r.get("closed_detected_at") or TODAY}
        carried.append(r)
    ids = {r["notice_id"] for r in carried}
    cchunks = [c for c in (json.loads(l) for l in (prev_dir / "chunks.jsonl").read_text(encoding="utf-8").split("\n") if l.strip())
               if c["notice_id"] in ids]
    for c in cchunks:
        c["is_open"] = False
    return carried, cchunks, {"from": prev_dir.name, "notices": len(carried), "chunks": len(cchunks)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    fulls = sorted((REPO / "data" / "kstartup" / "raw").glob("*_full"))
    ap.add_argument("--kstartup-raw", default=str(fulls[-1]) if fulls else str(REPO / "data/kstartup/raw/20261124_full"))
    run = (BIZ / "raw" / "LATEST").read_text().strip()
    ap.add_argument("--today", default=f"{run[:4]}-{run[4:6]}-{run[6:8]}", help="기준일(기본: 기업마당 raw/LATEST 수집 날짜)")
    latest = REPO / "data" / "cleaned" / "LATEST"
    prev = latest.read_text(encoding="utf-8").strip() if latest.exists() else None
    ap.add_argument("--out-name", help="정리층 폴더 이름(기본: 기준일 YYYYMMDD). 같은 날 다시 돌릴 때 파이프라인이 YYYYMMDD_HHMM을 준다")
    ap.add_argument("--no-latest", action="store_true", help="data/cleaned/LATEST를 바꾸지 않는다(파이프라인이 검증·마감 분리 뒤에 바꾼다)")
    ap.add_argument("--carry-closed-from", default=prev, help="이번 수집에 없는 공고(기업마당·K-Startup)를 이어 올 이전 정리층 폴더 이름(기본: 지금 LATEST). none이면 안 함")
    ap.add_argument("--smes24", action="store_true", default=os.environ.get("SMES24_ENABLED") == "1",
                    help="고른 중소벤처24 공고(data/smes24/notices.jsonl)를 넣는다(기본은 환경 변수 SMES24_ENABLED=1일 때만)")
    ap.add_argument("--org-llm", action="store_true", default=os.environ.get("ORG_TITLE_LLM") == "1",
                    help="기관 이름 직함 떼기에서 규칙으로 못 푼 이름을 LLM(기본 gpt-4.1-mini)에 묻는다(ORG-1). 결과는 data/ref/org_title_table.json에 저장")
    args = ap.parse_args()
    global TODAY
    TODAY = args.today
    kraw = Path(args.kstartup_raw)
    rg = RegionGraph()
    report, changed = Counter(), Counter()
    bn, bc = clean_bizinfo(rg, report, changed)
    kn, kc, org_review = clean_kstartup(rg, kraw, report, changed)
    sn, sc = clean_smes24(SMES24, TODAY, SMES24.with_name("auto.jsonl")) if args.smes24 else ([], [])
    report["smes24_notices"] = len(sn)
    out_name = args.out_name or TODAY.replace("-", "")
    carry_name = args.carry_closed_from if args.carry_closed_from not in (None, "none", out_name) else None
    if carry_name is None and args.carry_closed_from == out_name:  # 같은 폴더에 다시 쓰면 이전 보고서의 출처를 쓴다
        old = REPO / "data" / "cleaned" / args.carry_closed_from / "cleaning_report.json"
        carry_name = (json.loads(old.read_text(encoding="utf-8")).get("carried_closed") or {}).get("from") if old.exists() else None
    bc, docs = split_documents(bc)
    kc, kdocs = split_documents(kc)
    report["document_chunks"] = len(docs) + len(kdocs)
    cn, cc, carried = carry_closed(REPO / "data" / "cleaned" / carry_name if carry_name else None, bn + kn + sn, bc + kc + sc)
    notices, chunks = bn + cn + kn + sn, bc + cc + kc + sc
    org_titles = split_org_titles(notices, rg, use_llm=args.org_llm)
    rel = related_groups(notices)
    out = REPO / "data" / "cleaned" / out_name
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("notices.jsonl", notices), ("chunks.jsonl", chunks), ("documents.jsonl", docs + kdocs)):
        (out / name).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    for name, rows in (("org_split_review.csv", org_review), ("related_groups.csv", rel)):
        with open(out / name, "w", encoding="utf-8-sig", newline="") as f:
            if rows:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
    if not args.no_latest:
        _write_latest(REPO / "data" / "cleaned" / "LATEST", out.name)
    rep = {"cleaned_at": datetime.now().isoformat(timespec="seconds"), "inputs": {"bizinfo_run": (BIZ / "raw" / "LATEST").read_text().strip(), "kstartup_raw": kraw.name},
           "carried_closed": carried,
           "counts": dict(report), "fields_changed_by_cleaning": dict(sorted(changed.items())),
           "org_split": {"kstartup_with_flags": len(org_review), "title_split": sum(1 for r in org_review if "title_split" in r["flags"]), "multiple_orgs": sum(1 for r in org_review if "multiple_orgs" in r["flags"])},
           "org_title_split": org_titles,
           "related_group_candidates": {"groups": len({r["related_group_id"] for r in rel}), "notices": len(rel), "with_extension_or_regong_signal": sum(1 for r in rel if r["signals"])},
           "guide_url_malformed": sum(1 for n in kn if n["guide_url_flags"]),
           "validation": validate(notices, chunks, kraw, report)}
    (out / "cleaning_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
