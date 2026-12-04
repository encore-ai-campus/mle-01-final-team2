"""3값 판정 검수 평가셋 v2를 만든다. v1(20261203)은 그대로 두고 새 폴더·새 엑셀을 쓴다.

v1에서 고친 점(2026-12-04 검토):
- 가상 신청자를 공고 지역에 맞춰 공고마다 3명 둔다(공고 지역 기업 / 다른 지역 기업 / 경계값).
  v1은 공고 번호 홀짝으로 고정 6명을 돌려 써서 경주·진주·횡성 공고에 그 지역 신청자가 없었다.
- 날짜를 기념일(정확히 n년)로 두지 않는다. 경계값 신청자만 일부러 경계 근처에 둔다.
- 겹치는 공고 2건을 바꾼다: N13(개발 골드셋과 같은 사업), N17(N11과 같은 LH 화성동탄2).
  대체 후보는 v1과 같은 제외 기준(이전 ID·제목 계열·사업 묶음·같은 자격 문구)에 더해 이미 고른 공고와 기관이 다른 것으로 골랐다.
- 조건입력의 '기준일 표현'에 자리표시 문구 대신 원문에 있는 기준일 표현을 넣는다(없으면 빈칸).

판정 초안은 로컬 Engine으로 실행한 현재 서비스 판정이다(DB에 프로필을 넣지 않는다). 사람 정답이 아니다.
실행: python tools/rebuild_three_value_review_v2.py [--force]
엑셀 쓰기는 openpyxl이 필요하다(없으면 Codex 번들 Python으로 실행).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import sys
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from graphrag.engine import Engine  # noqa: E402
from graphrag.evaluator import Profile, evaluate_notice  # noqa: E402

V1 = ROOT / "data/reviews/three_value_holdout/20261203"
OUT = ROOT / "data/reviews/three_value_holdout/20261204_v2"
DESKTOP = Path("C:/Users/Playdata/OneDrive/Desktop")
TEMPLATE = DESKTOP / "3값판정_신규평가셋_검수_2026-12-03.xlsx"
XLSX = DESKTOP / "3값판정_신규평가셋_검수_v2_2026-12-04.xlsx"
AS_OF = date(2026, 12, 4)
SECTIONS = {"eligibility_api", "att_eligibility", "att_exclusion"}

REPLACE = {"N13": "KSTARTUP:179896", "N17": "KSTARTUP:179850"}
REPLACE_WHY = {"N13": "v1 N13(KSTARTUP:176856)은 개발 골드셋 BIZINFO:PBLN_000000000119490과 같은 사업",
               "N17": "v1 N17(KSTARTUP:177957)은 N11과 같은 LH 화성동탄2 인큐베이팅센터"}

# 공고 지역(제목·기관·사업장 위치에서 읽음). 전국 공고는 서로 다른 지역에 고르게 둔다. (시도, 시군구)
HOME = {
    "N01": ("부산광역시", "사상구"), "N02": ("경상북도", "경주시"), "N03": ("대구광역시", "동구"),
    "N04": ("대전광역시", "유성구"), "N05": ("경상남도", "진주시"), "N06": ("제주특별자치도", "제주시"),
    "N07": ("충청남도", "천안시"), "N08": ("경기도", "용인시"), "N09": ("강원특별자치도", "횡성군"),
    "N10": ("울산광역시", "남구"), "N11": ("경기도", "화성시"), "N12": ("서울특별시", "중구"),
    "N13": ("서울특별시", "양천구"), "N14": ("경기도", "성남시"), "N15": ("인천광역시", "남동구"),
    "N16": ("충청북도", "청주시"), "N17": ("서울특별시", "성동구"), "N18": ("서울특별시", "강남구"),
    "N19": ("서울특별시", "마포구"), "N20": ("서울특별시", "성동구"),
}
# 시군구가 제목에 나온 공고는 같은 시도의 다른 시군구(시군구 제한 확인용), 나머지는 먼 시도.
OTHER = {"N02": ("경상북도", "포항시"), "N03": ("대구광역시", "수성구"), "N05": ("경상남도", "창원시"),
         "N08": ("경기도", "수원시"), "N09": ("강원특별자치도", "춘천시"), "N11": ("경기도", "평택시"),
         "N13": ("서울특별시", "마포구"), "N14": ("경기도", "수원시"), "N17": ("서울특별시", "노원구")}
CAPITAL = {"서울특별시", "경기도", "인천광역시"}
FAR = {True: ("부산광역시", "해운대구"), False: ("서울특별시", "마포구")}

NEW_CONDITIONS = {
    "N13": [
        ("자격", "공고일 기준(‘26.11.26.) 사업자 등록이 완료된 기업", "공고일 현재 사업자등록을 마친 기업(예비창업자는 해당 없음으로 읽힘)", "공고일(2026-11-26) 기준"),
        ("자격", "입주 확정시 공유오피스 계약 후 2개월 이내 「양천 공공오」로 사업자등록증 본점 주소 이전이 가능한 기업",
         "현재 소재지 제한이 아니라 입주 뒤 본점 이전 의무. 신청 시점에는 이전 가능 여부만 본다", "계약 후 2개월 이내"),
    ],
    "N17": [
        ("자격", "소셜벤처기업 판별결과 통지서가 있는 소셜벤처 기업", "판별결과 통지서 보유. 자격 1)~4)는 모두 충족해야 함(AND)", ""),
        ("자격", "공고일(2026. 11. 18.) 기준 창업 7년 이내 법인기업, 신산업 분야는 창업 10년 이내 법인기업",
         "법인만. 일반 7년 이내, 신산업 분야는 10년 이내(예외). 창업일은 법인설립등기일", "공고일(2026-11-18) 기준, 창업일=법인설립등기일"),
        ("제외", "예비창업자, 개인사업자 및 법인설립 예정 기업은 신청 불가", "개인사업자·예비창업자·법인설립 예정 기업 제외", ""),
        ("자격", "협약일로부터 30일 이내 사업장 주소지를 서울소셜벤처허브로 이전 가능한 사업자",
         "현재 소재지 제한이 아니라 협약 뒤 이전 의무", "협약일로부터 30일 이내"),
        ("제외", "신청 제외 대상에 해당하지 않는 기업 (아래 ‘신청 제외 대상’ 참고)",
         "제외 대상 목록이 수집 원문에 없음. 포털 원문·첨부에서 확인 필요", ""),
    ],
}

DATE_REF = re.compile(r"[^\s,(]*(?:공고일|마감일|신청일|접수일|협약일|선정일)[^\n,]{0,25}?(?:기준|현재|이전|이내|부터|까지)")
DATE_LIT = re.compile(r"20\d\d\s*[.년-]\s*\d{1,2}\s*[.월-]\s*\d{1,2}\s*[.일]?")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ref_note(raw: str) -> str:
    """원문 인용에 기준일 표현이 있으면 그대로 옮긴다. 없으면 빈칸(검수자가 원문에서 찾아 적는다)."""
    m = DATE_REF.search(raw)
    if m:
        return m.group(0).strip()
    m = DATE_LIT.search(raw)
    return f"{m.group(0).strip()} (원문 날짜)" if m else ""


def resolve(rg, sido: str, sigungu: str | None) -> str:
    sid = rg.find_by_name(sido, "SIDO")
    if len(sid) != 1:
        raise SystemExit(f"시도 이름을 찾지 못함: {sido}")
    if not sigungu:
        return sid[0]
    hit = [r for r in rg.find_by_name(sigungu) if sid[0] in rg.ancestors(r)]
    if len(hit) != 1:
        raise SystemExit(f"시군구 이름이 하나로 정해지지 않음: {sido} {sigungu} -> {hit}")
    return hit[0]


def shift_years(d: date, years: int, days: int = 0) -> date:
    return d.replace(year=d.year - years) + timedelta(days=days)


def make_profiles(case: str, rg) -> list[dict]:
    i = int(case[1:])
    home = HOME[case]
    other = OTHER.get(case) or FAR[home[0] in CAPITAL]
    out = []

    def add(letter, label, region, start, birth, workers, sales, certs, industry, form, pre=False):
        rid = resolve(rg, *region)
        place = " ".join(x for x in region if x)
        prof = {"region": rid, "business_start_date": start, "birth_date": birth, "pre_founder": pre,
                "applicant_type": "예비창업자" if pre else "일반기업",
                "sme_status": None if pre else "certified", "sme_cert_valid_until": None if pre else "2027-03-31",
                "business_types": [], "certifications": certs, "employees": workers, "revenue_krw": sales}
        summary = (f"{label}\n사업장 소재지: {place}\n사업 개시일: {start or '사업자등록 전'} / 대표자 생년월일: {birth}\n"
                   f"사업자 형태: {form} / 근로자 {workers}명 / 매출 {sales:,}원\n"
                   f"중소기업확인서: {'없음(사업자등록 전)' if pre else '보유, 2027-03-31까지'}\n"
                   f"추가 인증: {', '.join(certs) or '없음'} / 업종: {industry}\n"
                   "국세·지방세 체납 없음, 휴폐업 아님. 그 외 이력·인허가·업종 상세·소셜벤처 판별 등은 미입력(모름).")
        out.append({"profile_id": f"P{i:02}{letter}", "label": label, "region_name": place, "profile": prof,
                    "review_only_facts": {"industry": industry, "business_form": form, "tax_arrears": False,
                                          "closed_business": False, "other_facts": "UNKNOWN", "founding_history": "UNKNOWN"},
                    "summary": summary})

    a_start, a_birth = shift_years(AS_OF, 3, -108), shift_years(AS_OF, 37, -197)   # 약 3년 4개월 / 만 37세
    b_start, b_birth = shift_years(AS_OF, 12, -73), shift_years(AS_OF, 52, -271)   # 약 12년 2개월 / 만 52세
    add("A", f"{home[1]} 제조업 3년 기업(공고 지역)", home, str(a_start), str(a_birth), 6, 300_000_000, [], "제조업 C26", "법인")
    add("B", f"{other[1]} 도소매업 12년 기업(다른 지역)", other, str(b_start), str(b_birth), 45, 8_000_000_000, [], "도소매업 G46", "개인사업자")
    if i % 2:
        add("C", f"{home[1]} 예비창업자 29세(공고 지역)", home, None, str(shift_years(AS_OF, 29, -143)), 0, 0, [],
            "창업 예정 업종 미입력", "사업자등록 전", pre=True)
    else:
        # 업력 7년 경계(20일 모자람)와 만 39세. 7년·39세 기준 공고에서 경계 처리를 본다.
        add("C", f"{home[1]} 벤처 정보통신업 7년 경계 기업(공고 지역)", home, str(shift_years(AS_OF, 7, 20)),
            str(shift_years(AS_OF, 39, -300)), 9, 1_000_000_000, ["벤처기업"], "정보통신업 J62", "법인")
    return out


def chunks_for(engine, nid):
    cs = [c for c in engine.chunks if c["notice_id"] == nid]
    return sorted(cs, key=lambda c: (0 if c["section"].split("@")[0] in SECTIONS else 1, c["chunk_id"]))


def locate(chunks, quote):
    key = re.sub(r"\s+", "", quote)[:30]
    for c in chunks:
        if key and key in re.sub(r"\s+", "", c["text"]):
            return c["chunk_id"]
    return chunks[0]["chunk_id"] if chunks else ""


def draft_judgment(jid, case, pid, result, chunks):
    conds = result["conditions"]
    head = f"시스템 실제 판정. 평가한 조건 {len(conds)}개."
    if "REQ_UNPARSED" in result["reasons"] or not conds:
        head += " 본문 자격요건 전체가 아직 판정에 연결되지 않음"
    lines = [head] + [f"{c['attribute']}: {c['status']} {c['reason']}" for c in conds]
    if conds:
        evidence = "\n".join(c["evidence"] or c["cond_id"] for c in conds)
    else:
        first = next((c["chunk_id"] for c in chunks if c["section"].split("@")[0] in SECTIONS), chunks[0]["chunk_id"] if chunks else "")
        evidence = f"판정에 본문 조건이 연결되지 않았음. 원문 대조 위치: {first}"
    unknown = ""
    if result["verdict"] == "NEEDS_CHECK":
        if not conds or ("REQ_UNPARSED" in result["reasons"] and "UNKNOWN_CONDITION" not in result["reasons"]):
            unknown = "본문미연결"
        elif "UNKNOWN_CONDITION" in result["reasons"]:
            unknown = "입력정보부족"
        else:
            unknown = "기타"
    return {"judgment_id": jid, "case_id": case, "profile_id": pid, "overall": result["verdict"],
            "unknown_reason": unknown, "reason": "\n".join(lines), "evidence": evidence}


def build_packet():
    engine = Engine(as_of=AS_OF)
    v1 = json.loads((V1 / "packet.json").read_text(encoding="utf-8"))
    v1_drafts = json.loads((V1 / "review_drafts.json").read_text(encoding="utf-8"))
    notices, profiles, conditions, judgments, predictions = [], [], [], [], []
    for old in v1["notices"]:
        case = old["case_id"]
        nid = REPLACE.get(case, old["notice_id"])
        n = engine.by_id[nid]
        if not engine.is_listed(n):
            raise SystemExit(f"{case} {nid}: 현재 목록에 없는 공고")
        chunks = chunks_for(engine, nid)
        ps = make_profiles(case, engine.rg)
        profiles += ps
        ns = {k: n.get(k) for k in ("notice_id", "source", "title", "detail_url", "deadline", "published_at", "application_start", "org")}
        ns.update({"case_id": case, "profile_ids": [p["profile_id"] for p in ps], "source_completeness": "UNKNOWN",
                   "chunks": [{k: c.get(k) for k in ("chunk_id", "section", "origin", "text")} for c in chunks]})
        if case in REPLACE:
            ns["replaced"] = {"v1_notice_id": old["notice_id"], "why": REPLACE_WHY[case]}
        notices.append(ns)
        if case in NEW_CONDITIONS:
            for k, (kind, raw, logic, ref) in enumerate(NEW_CONDITIONS[case], 1):
                conditions.append({"case_id": case, "condition_id": f"{case}-C{k:02}", "kind": kind, "raw_text": raw,
                                   "logic_and_exception_note": logic, "reference_date_note": ref,
                                   "review_note": f"시스템과 별도로 정리한 원문 검수 초안. 근거: {locate(chunks, raw)}"})
        else:
            for c in v1_drafts["conditions"]:
                if c["case_id"] == case:
                    conditions.append({**c, "reference_date_note": ref_note(c["raw_text"])})
        for p in ps:
            jid = f"{case}-{p['profile_id']}"
            result = evaluate_notice(n, Profile(**p["profile"]), engine.rg, today=AS_OF)
            result["conditions"] = [asdict(c) for c in result["conditions"]]
            predictions.append({"judgment_id": jid, "case_id": case, "profile_id": p["profile_id"],
                                "input_profile_sha256": sha(json.dumps(p["profile"], ensure_ascii=False, sort_keys=True).encode()),
                                "result": result})
            judgments.append(draft_judgment(jid, case, p["profile_id"], result, chunks))
    packet = {"schema_version": "three-value-blind-review-1", "dataset_id": "three_value_holdout_20261204_v2",
              "as_of": str(AS_OF), "profiles": profiles, "notices": notices}
    drafts = {"mode": "SYSTEM_ASSISTED_HUMAN_REVIEW", "human_gold": False, "profile_source": "local packet (not stored in DB)",
              "condition_draft_scope": v1_drafts["condition_draft_scope"],
              "judgment_draft_scope": "Actual current service evaluator predictions (local Engine). Not independent blind labels.",
              "conditions": conditions, "judgments": judgments}
    preds = {"dataset_id": packet["dataset_id"], "as_of": str(AS_OF), "profile_source": "local packet (not stored in DB)",
             "judgment_count": len(predictions), "human_gold": False,
             "scope": "Current service predictions for human review. Not blind labels or proven accuracy.",
             "review_only_facts_used_by_evaluator": False,
             "counts": dict(Counter(p["result"]["verdict"] for p in predictions)), "predictions": predictions}
    return packet, drafts, preds


def style_row(ws, src_row: int, dst_row: int, max_col: int):
    if src_row == dst_row:
        return
    for col in range(1, max_col + 1):
        s, d = ws.cell(src_row, col), ws.cell(dst_row, col)
        if s.has_style:
            d._style = copy.copy(s._style)
    ws.row_dimensions[dst_row].height = ws.row_dimensions[src_row].height


def clear_rows(ws, start: int):
    for row in ws.iter_rows(min_row=start, max_row=max(ws.max_row, start)):
        for c in row:
            c.value = None
            c.hyperlink = None


def write_workbook(packet, drafts, template: Path, dest: Path, snapshot: str):
    from openpyxl import load_workbook
    tmp = OUT / "_template_copy.xlsx"
    shutil.copyfile(template, tmp)  # 열려 있는 v1 파일을 직접 열지 않는다
    wb = load_workbook(tmp)
    j_by = {j["judgment_id"]: j for j in drafts["judgments"]}
    prof_by = {p["profile_id"]: p for p in packet["profiles"]}
    labels = {"ELIGIBLE": "충족", "NOT_ELIGIBLE": "미충족", "NEEDS_CHECK": "확인필요"}
    day = datetime(AS_OF.year, AS_OF.month, AS_OF.day)

    g = wb["안내"]
    g["B2"] = "시스템 판정 검수 v2"
    g["C5"] = day
    g["C20"] = "프로필에 없는 사실을 임의로 보충하지 마세요. 사업장 소재지·사업자 형태는 적힌 대로, 상세 업종·인허가·창업 이력 등은 모름입니다."
    g["C21"] = ("기존 학습 및 평가 기록에 나온 ID를 제외했습니다. v1에서 N13·N17을 다른 공고로 바꿨습니다(같은 사업 중복). "
                "의미가 같은 다른 공고가 보이면 검수 메모에 적어주세요.")
    g["C22"] = ("공고마다 가상 신청자 3명(A 공고 지역 기업 / B 다른 지역 기업 / C 예비창업자 또는 업력·나이 경계 기업)을 두고 "
                "로컬에서 실행한 시스템 판정 60개를 채웠습니다. DB에는 넣지 않았습니다. 검수 상태는 모두 미검수입니다.")
    g["C23"] = f"로컬 원문 스냅숏은 {snapshot}입니다. 포털 내용이 바뀌었으면 변경 사실과 추가 원문을 메모하세요."

    src = wb["공고원문"]
    clear_rows(src, 8)
    first_row, r = {}, 8
    for n in packet["notices"]:
        first_row[n["case_id"]] = r
        for c in n["chunks"]:
            style_row(src, 8, r, 6)
            for col, v in enumerate((n["case_id"], c["section"], c["text"], c["chunk_id"], c.get("origin")), 2):
                src.cell(r, col, v)
            r += 1

    ws = wb["검수목록"]
    clear_rows(ws, 8)
    for k, n in enumerate(packet["notices"]):
        r = 8 + k
        style_row(ws, 8, r, 11)
        memo = f"v2 교체: {n['replaced']['why']}" if n.get("replaced") else None
        for col, v in enumerate((n["case_id"], n["source"], n["title"], "미검수", "미확인", None, None, memo, "수집 원문", "포털 원문"), 2):
            ws.cell(r, col, v)
        ws.cell(r, 10).hyperlink = f"#'공고원문'!B{first_row[n['case_id']]}"
        ws.cell(r, 11).hyperlink = n["detail_url"]

    ws = wb["조건입력"]
    if len(drafts["conditions"]) > 200:
        raise SystemExit("조건 행이 템플릿 범위(200)를 넘음")
    clear_rows(ws, 8)
    for k, c in enumerate(drafts["conditions"]):
        r = 8 + k
        style_row(ws, 8, r, 8)
        for col, key in enumerate(("case_id", "condition_id", "kind", "raw_text", "logic_and_exception_note", "reference_date_note", "review_note"), 2):
            ws.cell(r, col, c[key] or None)

    ws = wb["판정입력"]
    clear_rows(ws, 8)
    r = 8
    for n in packet["notices"]:
        for pid in n["profile_ids"]:
            j = j_by[f"{n['case_id']}-{pid}"]
            style_row(ws, 8, r, 12)
            vals = (j["judgment_id"], n["case_id"], pid, prof_by[pid]["summary"], labels[j["overall"]],
                    j["unknown_reason"] or None, j["reason"], j["evidence"], "미검수", "수집 원문", n["title"])
            for col, v in enumerate(vals, 2):
                ws.cell(r, col, v)
            ws.cell(r, 11).hyperlink = f"#'공고원문'!B{first_row[n['case_id']]}"
            r += 1

    ws = wb["프로필"]
    clear_rows(ws, 8)
    for k, p in enumerate(packet["profiles"]):
        r = 8 + k
        style_row(ws, 8, r, 5)
        for col, v in enumerate((p["profile_id"], p["label"], p["summary"], day), 2):
            ws.cell(r, col, v)
    wb.save(dest)
    wb.close()
    tmp.unlink()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--template", type=Path, default=TEMPLATE, help="v1 엑셀(복사본만 연다)")
    ap.add_argument("--xlsx", type=Path, default=XLSX)
    ap.add_argument("--force", action="store_true", help="v2 폴더·엑셀을 다시 만든다(v1은 건드리지 않음)")
    args = ap.parse_args()
    if not args.force and ((OUT / "manifest.json").exists() or args.xlsx.exists()):
        raise SystemExit("v2가 이미 있습니다. 다시 만들려면 --force (검수 중인 엑셀이면 먼저 백업)")
    if args.xlsx.resolve() == args.template.resolve():
        raise SystemExit("v1 엑셀을 덮어쓰지 않습니다.")
    packet, drafts, preds = build_packet()
    OUT.mkdir(parents=True, exist_ok=True)
    write_json(OUT / "packet.json", packet)
    write_json(OUT / "review_drafts.json", drafts)
    write_json(OUT / "service_predictions.json", preds)
    snapshot = (ROOT / "data/cleaned/LATEST").read_text().strip()
    write_workbook(packet, drafts, args.template, args.xlsx, snapshot)
    by_case = {n["case_id"]: n for n in packet["notices"]}
    manifest = {"dataset_id": packet["dataset_id"], "created_on": str(date.today()), "as_of": str(AS_OF),
                "derived_from": "three_value_holdout_20261203_v1", "snapshot": snapshot,
                "state": "FROZEN_AWAITING_HUMAN_REVIEW", "notice_ids": [n["notice_id"] for n in packet["notices"]],
                "replaced": {k: {"v1": by_case[k]["replaced"]["v1_notice_id"], "v2": v, "why": REPLACE_WHY[k]} for k, v in REPLACE.items()},
                "notice_count": len(packet["notices"]), "profile_count": len(packet["profiles"]),
                "judgment_count": len(drafts["judgments"]), "condition_drafts": len(drafts["conditions"]),
                "system_verdict_counts": preds["counts"],
                "packet_sha256": sha((OUT / "packet.json").read_bytes()),
                "workbook": str(args.xlsx),
                "source_sha256": {p: sha((ROOT / p).read_bytes()) for p in ("tools/graphrag/evaluator.py", "tools/graphrag/gold_bridge.py")},
                "limitations": ["Profiles are per-notice synthetic applicants placed from the notice region; not real users.",
                                "System drafts are shown to the reviewer: system-assisted review, not independent blind labels.",
                                "Whole-notice completeness unconfirmed; reviewer must check the portal original and attachments.",
                                "Replacement notices: the only 2 candidates left under the v1 exclusion rules plus distinct org."]}
    write_json(OUT / "manifest.json", manifest)
    print(json.dumps({k: manifest[k] for k in ("notice_count", "profile_count", "judgment_count", "condition_drafts", "system_verdict_counts")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
