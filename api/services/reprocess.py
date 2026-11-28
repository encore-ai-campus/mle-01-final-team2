"""M-03 실패 건 재처리 작업. API는 작업을 큐에 넣고(202), 실제 처리는 수집 PC의 작업기(`tools/run_reprocess_jobs.py`)가 한다.

- 서버 이미지에는 첨부 추출 도구(PyMuPDF·OCR)와 원본 파일이 없다(원문·첨부는 로컬 전용). 그래서 API는 "무엇을 다시 할지"만 정하고 남긴다.
- 저장: `data/reviews/jobs/reprocess.jsonl`(Q-1 임시 기본값과 같은 쓰기 가능 폴더). 한 줄 = 작업의 한 상태, 같은 job_id의 마지막 줄이 현재 상태다.
  Supabase `ingest_runs`가 생기면 그쪽으로 옮긴다(X-6).
- 단계: EXTRACT(첨부 추출 실패 파일)만 지금 처리한다. FETCH·NORMALIZE는 수집·정규화 파이프라인을 작업기로 묶은 뒤(501).
- 같은 단계의 작업이 QUEUED·RUNNING이면 새 작업은 409 CONFLICT. 대상은 공고 ID·파일 이름만 남긴다(본문은 남기지 않는다).
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
STAGES = ("FETCH", "EXTRACT", "NORMALIZE")
SUPPORTED = ("EXTRACT",)
ACTIVE = ("QUEUED", "RUNNING")
FINAL = ("DONE", "FAILED", "CANCELLED")


def _now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def failed_extractions(root: Path, run_id: str | None = None, notice_ids: list[str] | None = None) -> list[dict]:
    """첨부 추출 보고서에서 OK가 아닌 파일. run_id는 추출 폴더 이름(data/bizinfo/extracted/<run>)."""
    reports = sorted(root.glob("*/extraction_report.json")) if root.exists() else []
    want = set(notice_ids or [])
    out = []
    for f in reports:
        run = f.parent.name
        if run_id and run != run_id:
            continue
        try:
            items = json.loads(f.read_text(encoding="utf-8")).get("items") or []
        except (OSError, json.JSONDecodeError):
            continue
        for it in items:
            if str(it.get("status", "")).startswith("OK"):
                continue
            if want and it.get("notice_id") not in want:
                continue
            out.append({"run": run, "file": it.get("file"), "notice_id": it.get("notice_id"), "status": it.get("status")})
    return out


class ReprocessJobs:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _lines(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def jobs(self) -> dict[str, dict]:
        """job_id → 현재 상태(마지막 줄)."""
        cur: dict[str, dict] = {}
        for row in self._lines():
            cur[row["job_id"]] = {**cur.get(row["job_id"], {}), **row}
        return cur

    def get(self, job_id: str) -> dict | None:
        return self.jobs().get(job_id)

    def active(self, stage: str) -> dict | None:
        return next((j for j in self.jobs().values() if j.get("stage") == stage and j.get("status") in ACTIVE), None)

    def _append(self, row: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def create(self, stage: str, targets: list[dict], *, run_id: str | None, notice_ids: list[str] | None, requested_by: str) -> dict | None:
        """새 작업. 같은 단계가 진행 중이면 None."""
        with self._lock:
            if self.active(stage):
                return None
            job = {"job_id": "rp_" + uuid.uuid4().hex[:16], "stage": stage, "status": "QUEUED", "created_at": _now(),
                   "updated_at": _now(), "run_id": run_id, "notice_ids": notice_ids or [], "targets": targets,
                   "target_count": len(targets), "requested_by": requested_by}
            self._append(job)
            return job

    def update(self, job_id: str, **fields) -> dict:
        with self._lock:
            row = {"job_id": job_id, **fields, "updated_at": _now()}
            self._append(row)
            return self.get(job_id) or row


def public(job: dict) -> dict:
    """응답용. 요청한 사람 ID는 빼고 대상은 개수와 앞부분만 보인다."""
    out = {k: v for k, v in job.items() if k not in ("requested_by", "targets")}
    out["targets_preview"] = [{k: t.get(k) for k in ("run", "file", "notice_id", "status")} for t in (job.get("targets") or [])[:20]]
    return out
