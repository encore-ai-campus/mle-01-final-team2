#!/usr/bin/env python3
"""기업마당 첨부 중 '초안을 쓸 양식'을 파일 이름으로 골라낸다(신청 문서 초안 FR-N20 1단계). 로컬 전용, DB 접근 없음.

입력 : data/bizinfo/parsed/<run>/attachments.jsonl 중 role == "ATTACHMENT" (기본 run은 data/bizinfo/raw/LATEST)
출력 : data/bizinfo/forms/<run>/form_candidates.jsonl  (첨부 한 줄씩, 라벨·근거 낱말·플래그)
       data/bizinfo/forms/<run>/summary.json            (라벨별 개수, 양식이 있는 공고 수)

라벨(한 파일에 여럿 붙을 수 있다)
- APPLICATION   : 신청서·지원서·참가신청 등. 초안 대상
- BUSINESS_PLAN : 사업계획서·계획서. 초안 대상
- CONSENT       : 동의서·확인서·서약서·의향서·점검표. 초안 대상이 아니고 '제출 서류 안내'로만 쓴다
- GENERIC_FORM  : 서식·양식·별지·제출서류처럼 무엇인지 이름만으로는 모르는 양식 묶음
- NOT_FORM      : 공고문·지침·가이드·포스터·FAQ 등. 양식 낱말이 하나도 없을 때만 붙는다
- IMAGE         : 이미지 파일(jpg·png 등)
양식 낱말을 공고 낱말보다 먼저 본다: '신청서식(변경공고)'는 양식이다.

플래그
- is_example  : 이름에 '예시'·'작성례'가 있다(빈 양식이 아니라 작성 예시)
- needs_unzip : zip 안에 양식이 있을 수 있다(신청·서류·서식 낱말이 있는 zip)
- readable    : kordoc으로 항목을 뽑을 수 있는 형식(hwp·hwpx·docx·pdf)

사용 예:
    python tools/classify_form_attachments.py
    python tools/classify_form_attachments.py --run 20261129_010916 --sample 20
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import re
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PARSED = REPO / "data" / "bizinfo" / "parsed"
OUT = REPO / "data" / "bizinfo" / "forms"

IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "bmp", "webp"}
READABLE_EXT = {"hwp", "hwpx", "docx", "pdf"}
DRAFT_LABELS = ("APPLICATION", "BUSINESS_PLAN")

# (라벨, 정규식). 공백 차이('신청 서식'·'신청서식')는 정리한 이름에서 공백을 뺀 사본으로 본다.
RULES: list[tuple[str, re.Pattern]] = [
    ("APPLICATION", re.compile(r"신청서|지원서|참가신청|참여신청|신청서식|신청양식|신청서류|접수서")),
    ("BUSINESS_PLAN", re.compile(r"사업계획서|계획서")),
    ("CONSENT", re.compile(r"동의서|확인서|서약서|의향서|점검표|체크리스트|각서|위임장")),
    ("GENERIC_FORM", re.compile(r"서식|양식|별지|별첨서류|제출서류|구비서류|첨부서류")),
]
NOT_FORM = re.compile(r"공고|지침|가이드|안내|포스터|홍보|리플렛|전단|faq|자주묻는|목록|리스트|현황|결과|매뉴얼|요령|규정|기준")
EXAMPLE = re.compile(r"예시|작성례|작성예|기재례|샘플")
ZIP_HINT = re.compile(r"신청|서류|서식|양식|제출")


def normalize_name(file_name: str) -> tuple[str, str]:
    """파일 이름 → (확장자 소문자, 확장자를 뗀 이름). NFC, '+'·'_'는 공백, 공백은 하나로."""
    name = unicodedata.normalize("NFC", file_name or "").strip()
    stem, dot, ext = name.rpartition(".")
    if not dot or not ext or len(ext) > 5 or " " in ext:
        stem, ext = name, ""
    stem = re.sub(r"[+_]", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return ext.lower(), stem


def classify(file_name: str) -> dict:
    """이름 하나를 분류한다. 반환: labels, matched, is_example, needs_unzip, readable, ext."""
    ext, stem = normalize_name(file_name)
    compact = re.sub(r"\s", "", stem).lower()
    labels: list[str] = []
    matched: list[str] = []

    if ext in IMAGE_EXT:
        labels.append("IMAGE")
    else:
        for label, pat in RULES:
            hits = pat.findall(compact)
            if hits:
                labels.append(label)
                matched.extend(h for h in hits if h not in matched)
        # 신청서·계획서가 이미 붙었으면 '서식'은 같은 파일의 수식어일 뿐이다
        if "GENERIC_FORM" in labels and any(lb in labels for lb in ("APPLICATION", "BUSINESS_PLAN")):
            labels.remove("GENERIC_FORM")
        if not labels:
            hit = NOT_FORM.search(compact)
            labels.append("NOT_FORM")
            if hit:
                matched.append(hit.group(0))

    return {
        "ext": ext,
        "labels": labels,
        "matched": matched,
        "is_example": bool(EXAMPLE.search(compact)),
        "needs_unzip": ext == "zip" and bool(ZIP_HINT.search(compact)),
        "readable": ext in READABLE_EXT,
    }


def is_form(labels: list[str]) -> bool:
    return any(lb in labels for lb in (*DRAFT_LABELS, "CONSENT", "GENERIC_FORM"))


def latest_run() -> str:
    for p in (PARSED / "LATEST", REPO / "data" / "bizinfo" / "raw" / "LATEST"):
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
    runs = sorted(d.name for d in PARSED.iterdir() if d.is_dir())
    if not runs:
        sys.exit("parsed run이 없습니다")
    return runs[-1]


def build(rows: list[dict]) -> tuple[list[dict], dict]:
    out = []
    for r in rows:
        if r.get("role") != "ATTACHMENT":
            continue
        c = classify(r.get("file_name") or "")
        out.append({"attachment_id": r.get("attachment_id"), "notice_id": r.get("notice_id"),
                    "file_name": r.get("file_name"), **c})

    label_counts = collections.Counter(lb for o in out for lb in o["labels"])
    notices_all = {r.get("notice_id") for r in rows}
    notices_form = {o["notice_id"] for o in out if is_form(o["labels"])}
    notices_draft = {o["notice_id"] for o in out
                     if any(lb in o["labels"] for lb in DRAFT_LABELS) and o["readable"] and not o["is_example"]}
    notices_zip_only = {o["notice_id"] for o in out if o["needs_unzip"]} - notices_form
    summary = {
        "attachments": len(out),
        "label_counts": dict(label_counts.most_common()),
        "flags": {"is_example": sum(o["is_example"] for o in out),
                  "needs_unzip": sum(o["needs_unzip"] for o in out),
                  "readable_draft_files": sum(1 for o in out if any(lb in o["labels"] for lb in DRAFT_LABELS)
                                              and o["readable"] and not o["is_example"])},
        "notices": {"all": len(notices_all), "with_any_form": len(notices_form),
                    "with_readable_draft_form": len(notices_draft),
                    "zip_only_maybe_form": len(notices_zip_only)},
        "ext_of_draft_forms": dict(collections.Counter(
            o["ext"] for o in out if any(lb in o["labels"] for lb in DRAFT_LABELS)).most_common()),
    }
    return out, summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", help="parsed run 이름(기본: LATEST)")
    ap.add_argument("--sample", type=int, default=0, help="라벨별 무작위 표본 N개를 화면에 출력")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    run = args.run or latest_run()
    src = PARSED / run / "attachments.jsonl"
    rows = [json.loads(line) for line in src.read_text(encoding="utf-8").splitlines() if line.strip()]
    out, summary = build(rows)
    summary["run"] = run

    dst = OUT / run
    dst.mkdir(parents=True, exist_ok=True)
    with (dst / "form_candidates.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for o in out:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    (dst / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"→ {dst.relative_to(REPO)}")
    if args.sample:
        rnd = random.Random(args.seed)
        by_label = collections.defaultdict(list)
        for o in out:
            for lb in o["labels"]:
                by_label[lb].append(o)
        for lb, items in sorted(by_label.items()):
            print(f"\n## {lb} ({len(items)})")
            for o in rnd.sample(items, min(args.sample, len(items))):
                flags = "".join(f" [{k}]" for k in ("is_example", "needs_unzip") if o[k])
                print(f"  {o['file_name']}  ← {','.join(o['labels'])} / {','.join(o['matched'])}{flags}")


if __name__ == "__main__":
    main()
