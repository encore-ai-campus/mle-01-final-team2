"""M-03 재처리 작업기. 관리자가 `POST /api/admin/reprocess`로 넣은 작업을 수집 PC에서 처리한다(원본 첨부·추출 도구가 여기 있다).

- 작업 파일: data/reviews/jobs/reprocess.jsonl(API와 같은 파일. AWS에서 받은 작업이면 서버의 파일을 가져와 돌리고 결과를 되돌린다)
- EXTRACT: 대상 파일을 `tools/extract_attachment_text.py`의 `extract_file`로 다시 읽고, 그 run의 extraction_report.json에서
  해당 파일 항목과 상태 개수를 바꾼다. 원본(data/bizinfo/files/<run>/<파일>)이 없으면 SOURCE_MISSING으로 남긴다.
- 원본·추출 텍스트는 로컬 전용(git 제외)이다. 작업 파일에는 개수와 파일 이름만 남긴다.

사용:
  python tools/run_reprocess_jobs.py            # 대기 중인 작업을 모두 처리
  python tools/run_reprocess_jobs.py --ocr      # 이미지·스캔 PDF는 OCR까지
  python tools/run_reprocess_jobs.py --list     # 작업 목록만
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from api.services.reprocess import ReprocessJobs  # noqa: E402

JOBS = ROOT / "data" / "reviews" / "jobs" / "reprocess.jsonl"
FILES = ROOT / "data" / "bizinfo" / "files"
EXTRACTED = ROOT / "data" / "bizinfo" / "extracted"


def reextract(targets: list[dict], *, files: Path, extracted: Path, ocr: bool = False, extract=None, tess: str | None = None) -> dict:
    """대상 파일을 다시 추출하고 보고서를 고친다. 반환: 결과 개수."""
    if extract is None:
        import extract_attachment_text as ex

        extract = ex.extract_file
        tess = ex.find_tesseract() if ocr else None
    counts: collections.Counter = collections.Counter()
    by_run: dict[str, list[dict]] = collections.defaultdict(list)
    for t in targets:
        by_run[t["run"]].append(t)
    for run, items in by_run.items():
        report_path = extracted / run / "extraction_report.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        index = {it.get("file"): i for i, it in enumerate(report.get("items") or [])}
        for t in items:
            src = files / run / t["file"]
            if not src.exists() or t["file"] not in index:
                counts["SOURCE_MISSING"] += 1
                continue
            old = report["items"][index[t["file"]]]
            rec, text, search = extract(src, ocr=ocr, tess=tess)
            rec["notice_id"] = old.get("notice_id")
            if text:
                (extracted / run / (src.name + ".txt")).write_text(text, encoding="utf-8")
                rec["text_file"] = src.name + ".txt"
            if search is not None:
                (extracted / run / (src.name + ".search.txt")).write_text(search, encoding="utf-8")
                rec["search_text_file"] = src.name + ".search.txt"
            report["items"][index[t["file"]]] = rec
            counts["FIXED" if str(rec["status"]).startswith("OK") else "STILL_FAILED"] += 1
        report["status"] = dict(collections.Counter(it["status"] for it in report["items"]))
        tmp = report_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(report_path)
    return dict(counts)


def run_pending(jobs: ReprocessJobs, *, ocr: bool = False, files: Path = FILES, extracted: Path = EXTRACTED, extract=None) -> list[dict]:
    done = []
    for job in [j for j in jobs.jobs().values() if j.get("status") == "QUEUED"]:
        jobs.update(job["job_id"], status="RUNNING")
        try:
            if job["stage"] != "EXTRACT":
                raise ValueError(f"아직 처리하지 않는 단계: {job['stage']}")
            result = reextract(job.get("targets") or [], files=files, extracted=extracted, ocr=ocr, extract=extract)
            done.append(jobs.update(job["job_id"], status="DONE", result=result))
        except Exception as e:  # noqa: BLE001 — 한 작업의 실패가 다른 작업을 막지 않게 상태로 남긴다
            done.append(jobs.update(job["job_id"], status="FAILED", error=f"{type(e).__name__}: {str(e)[:200]}"))
    return done


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="M-03 재처리 작업기")
    ap.add_argument("--jobs", type=Path, default=JOBS)
    ap.add_argument("--ocr", action="store_true", help="이미지·스캔 PDF를 Tesseract로 읽는다")
    ap.add_argument("--list", action="store_true", help="작업 목록만 출력")
    a = ap.parse_args(argv)
    jobs = ReprocessJobs(a.jobs)
    if a.list:
        for j in jobs.jobs().values():
            print(j["job_id"], j["stage"], j["status"], j.get("target_count"), j.get("result") or j.get("error") or "")
        return 0
    for j in run_pending(jobs, ocr=a.ocr):
        print(j["job_id"], j["status"], j.get("result") or j.get("error"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
