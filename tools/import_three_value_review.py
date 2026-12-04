"""Read the user's review workbook. Export labels only after complete validation.

Use the bundled Python with openpyxl. Does not run predictions, train, or ingest
labels into the service. Preserves human quotations and logic notes as supplied.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKET_DIR = ROOT / "data/reviews/three_value_holdout/20261203"
DEFAULT_XLSX = Path("C:/Users/Playdata/OneDrive/Desktop/3값판정_신규평가셋_검수_2026-12-03.xlsx")
VERDICTS = {"충족": "ELIGIBLE", "미충족": "NOT_ELIGIBLE", "확인필요": "NEEDS_CHECK"}


def text(value):
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    return str(value).strip()


def validate_batch_approval(path: Path, packet: dict, approval: dict | None) -> bool:
    """Explicit, hash-bound user confirmation of provided materials; never full-source proof."""
    if approval is None:
        return False
    if (approval.get('mode') != 'USER_INSTRUCTED_BATCH_CONFIRMATION'
            or approval.get('source_scope') != 'PROVIDED_MATERIALS_ONLY'
            or approval.get('dataset_id') != packet['dataset_id']
            or approval.get('workbook_sha256') != hashlib.sha256(path.read_bytes()).hexdigest()
            or not approval.get('user_instruction')):
        raise ValueError('사용자 확인 기록의 대상·파일 해시·범위가 일치하지 않습니다.')
    return True


def read_review(path: Path, packet: dict, approval: dict | None = None):
    from openpyxl import load_workbook
    batch_confirmed = validate_batch_approval(path, packet, approval)
    wb = load_workbook(path, data_only=False)
    errors, reviews, conditions, judgments = [], [], [], []
    expected = {n["case_id"]: n for n in packet["notices"]}
    expected_profiles = {p["profile_id"]: p for p in packet["profiles"]}
    draft_path = PACKET_DIR / 'review_drafts.json'
    drafts = json.loads(draft_path.read_text(encoding='utf-8')) if draft_path.exists() else None
    draft_j = {j['judgment_id']: j for j in drafts['judgments']} if drafts else {}
    draft_c = drafts['conditions'] if drafts else []
    for name in ("검수목록", "조건입력", "판정입력", "프로필"):
        if name not in wb.sheetnames:
            errors.append(f"시트 없음: {name}")
    if errors:
        return errors, reviews, conditions, judgments
    seen = set()
    for row in wb["검수목록"].iter_rows(min_row=8, min_col=2, max_col=9):
        vals = [text(c.value) for c in row]
        if not any(vals):
            continue
        cid, src, title, coverage, has_conditions, reviewer, reviewed_on, note = vals
        if cid not in expected or cid in seen:
            errors.append(f"공고번호가 잘못됐거나 중복됨: {cid}")
            continue
        seen.add(cid)
        n = expected[cid]
        if src != n["source"] or title != n["title"]:
            errors.append(f"{cid}: 원본 제목·출처가 변경됨")
        allowed_coverage = {'전체확인', '자료부족'} | ({'제공자료확인'} if batch_confirmed else set())
        if coverage not in allowed_coverage:
            errors.append(f"{cid}: 원문 확인 범위 미기록")
        if has_conditions not in ({'동의', '수정', '조건없음'} if drafts else {'조건있음', '조건없음'}):
            errors.append(f"{cid}: 조건 검수 선택 미기록")
        if not reviewer:
            errors.append(f"{cid}: 검수자 누락")
        try:
            date.fromisoformat(reviewed_on)
        except ValueError:
            errors.append(f"{cid}: 검수일은 YYYY-MM-DD로 기록")
        reviews.append({"case_id": cid, "notice_id": n["notice_id"], "source_coverage": coverage,
                        "has_conditions": '조건없음' if has_conditions == '조건없음' else '조건있음',
                        "condition_review_action": has_conditions,
                        "whole_notice_conditions_complete": coverage == '전체확인',
                        "reviewer": reviewer, "reviewed_on": reviewed_on, "note": note})
    if seen != set(expected):
        errors.append(f"공고 목록 누락: {sorted(set(expected) - seen)}")
    seen_conditions = set()
    for row in wb["조건입력"].iter_rows(min_row=8, min_col=2, max_col=8):
        vals = [text(c.value) for c in row]
        cid, condition_id, kind, quote, logic, reference, note = vals
        if not any((kind, quote, logic, reference, note)):
            continue
        if cid not in expected or not condition_id.startswith(cid + "-C") or condition_id in seen_conditions:
            errors.append(f"조건 ID·공고번호 오류 또는 중복: {condition_id}")
        seen_conditions.add(condition_id)
        if kind not in {"자격", "제외", "우대", "기타"} or not quote:
            errors.append(f"{condition_id}: 종류와 원문 인용 필수")
        conditions.append({"case_id": cid, "condition_id": condition_id, "kind": kind, "raw_text": quote,
                           "logic_and_exception_note": logic, "reference_date_note": reference, "review_note": note})
    review_map = {r["case_id"]: r for r in reviews}
    for r in reviews:
        cs = [c for c in conditions if c["case_id"] == r["case_id"]]
        if (r["has_conditions"] == "조건있음") != bool(cs):
            errors.append(f"{r['case_id']}: 조건 유무 선택과 조건입력 내용이 다름")
        if drafts and r['condition_review_action'] == '동의':
            keys = ('condition_id','kind','raw_text','logic_and_exception_note','reference_date_note')
            old = sorted([{k: text(c[k]) for k in keys} for c in draft_c if c['case_id'] == r['case_id']], key=lambda c: c['condition_id'])
            new = sorted([{k: text(c[k]) for k in keys} for c in cs], key=lambda c: c['condition_id'])
            if old != new:
                errors.append(f"{r['case_id']}: 조건을 고쳤으면 조건 검수에서 수정을 선택")
    expected_j = {f"{n['case_id']}-{pid}" for n in packet["notices"] for pid in n["profile_ids"]}
    seen_j = set()
    for row in wb["판정입력"].iter_rows(min_row=8, min_col=2, max_col=10):
        vals = [text(c.value) for c in row]
        if not any(vals):
            continue
        jid, cid, pid, profile_summary, verdict, unknown_reason, reason, evidence, status = vals
        if jid not in expected_j or jid in seen_j or jid != f"{cid}-{pid}":
            errors.append(f"판정 ID 오류·중복: {jid}")
            continue
        seen_j.add(jid)
        if pid not in expected_profiles or profile_summary != expected_profiles[pid]["summary"]:
            errors.append(f"{jid}: 고정 신청자 정보가 변경됨")
        if status not in ({'동의','수정'} if drafts else {'완료'}) or verdict not in VERDICTS:
            errors.append(f"{jid}: 판정 또는 검수 완료 누락")
        if not reason or not evidence:
            errors.append(f"{jid}: 판정 근거와 근거 구역/인용 필수")
        if verdict == "확인필요" and not unknown_reason:
            errors.append(f"{jid}: 확인 필요 이유 누락")
        limited_confirmation = batch_confirmed and review_map.get(cid, {}).get('source_coverage') == '제공자료확인'
        if verdict == "충족" and review_map.get(cid, {}).get("source_coverage") != "전체확인" and not limited_confirmation:
            errors.append(f"{jid}: 자료부족 상태에서는 전체 자격 충족을 확정할 수 없음")
        original = draft_j.get(jid)
        if drafts and original is None:
            errors.append(f'{jid}: 시스템 초안 원본 누락')
        if original and status == '동의' and not batch_confirmed and (
            VERDICTS.get(verdict) != original['overall'] or reason != original['reason'] or evidence != original['evidence']
        ):
            errors.append(f'{jid}: 판정이나 근거를 고쳤으면 검수에서 수정을 선택')
        judgments.append({"judgment_id": jid, "case_id": cid, "notice_id": expected.get(cid, {}).get("notice_id"),
                          "profile_id": pid, "overall": VERDICTS.get(verdict), "unknown_reason": unknown_reason if verdict == '확인필요' else '',
                          "reason": reason, "evidence": evidence, "review_status": status,
                          "label_scope": 'PROVIDED_MATERIALS_ONLY' if limited_confirmation else 'REVIEWED_SOURCE',
                          "whole_notice_conditions_complete": review_map.get(cid, {}).get('whole_notice_conditions_complete', False),
                          "system_draft": original})
    if seen_j != expected_j:
        errors.append(f"판정 행 누락: {sorted(expected_j - seen_j)}")
    for name, left, right in (("검수목록", 5, 9), ("조건입력", 4, 8), ("판정입력", 6, 10)):
        for row in wb[name].iter_rows(min_row=8, min_col=left, max_col=right):
            for cell in row:
                if cell.data_type == "f":
                    errors.append(f"{name}!{cell.coordinate}: 검수 내용은 수식이 아닌 값으로 입력")
    # The separate profile reference is read-only; it must match the fixed packet too.
    for i, p in enumerate(packet["profiles"], 8):
        if text(wb["프로필"].cell(i, 2).value) != p["profile_id"] or text(wb["프로필"].cell(i, 4).value) != p["summary"]:
            errors.append(f"프로필 {p['profile_id']}: 기준 정보가 변경됨")
    wb.close()
    return errors, reviews, conditions, judgments


def main():
    global PACKET_DIR
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX)
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument('--approval-record', type=Path,
                    help='사용자 일괄 확인 기록. 제공자료 범위만 승인하며 엑셀 해시와 일치해야 함')
    ap.add_argument("--packet-dir", type=Path, default=PACKET_DIR,
                    help="고정 패킷 폴더(기본 v1 20261203, v2는 data/reviews/three_value_holdout/20261204_v2)")
    args = ap.parse_args()
    PACKET_DIR = args.packet_dir
    manifest = json.loads((PACKET_DIR / "manifest.json").read_text(encoding="utf-8"))
    raw = (PACKET_DIR / "packet.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["packet_sha256"]:
        raise SystemExit("고정한 원문·신청자 패킷이 변경됐습니다. 가져오기를 중단합니다.")
    packet = json.loads(raw)
    approval = json.loads(args.approval_record.read_text(encoding='utf-8')) if args.approval_record else None
    errors, reviews, conditions, judgments = read_review(args.xlsx, packet, approval)
    report = {"dataset_id": packet["dataset_id"], "errors": errors, "error_count": len(errors),
              "review_rows": len(reviews), "conditions": len(conditions), "judgments": len(judgments),
              "workbook_sha256": hashlib.sha256(args.xlsx.read_bytes()).hexdigest(), "check_only": args.check_only}
    (PACKET_DIR / "validation_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("error_count", "review_rows", "conditions", "judgments")}, ensure_ascii=False))
    if errors:
        print("검수 내용이 완성되지 않아 정답 JSON·CSV는 저장하지 않았습니다.")
        return 2
    if args.check_only:
        return 0
    dest = PACKET_DIR / "reviewed"
    dest.mkdir(exist_ok=True)
    result = {"dataset_id": packet["dataset_id"], "as_of": packet["as_of"], "source_packet_sha256": manifest["packet_sha256"],
              "workbook_sha256": report["workbook_sha256"], "notice_reviews": reviews, "conditions": conditions,
              "profiles": packet["profiles"], "judgments": judgments,
              "user_approval": approval,
              "human_gold": False,
              "review_mode": 'USER_INSTRUCTED_BATCH_CONFIRMATION' if approval else 'SYSTEM_ASSISTED_HUMAN_REVIEW',
              "source_scope": 'PROVIDED_MATERIALS_ONLY' if approval else 'REVIEWED_SOURCE',
              "usage": "System-assisted human review; not independent blind labels. Not automatically added to service or training. Logic notes remain uncompiled."}
    output_name = 'user_confirmed_review.json' if approval else 'human_review.json'
    (dest / output_name).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for filename, rows in (("judgments", judgments), ("conditions", conditions), ("notice_reviews", reviews)):
        with (dest / f"{filename}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            flat = [{k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict,list)) else v for k,v in r.items()} for r in rows]
            writer = csv.DictWriter(f, fieldnames=list(flat[0]) if flat else ["case_id"])
            writer.writeheader()
            writer.writerows(flat)
    print(str(dest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
