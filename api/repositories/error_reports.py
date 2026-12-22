"""오류 제보 저장소(EX-03 "오류 제보" 버튼, 결정 R-1).

임시 기본값(사용자 결정 2026-11-29, 팀 검토 전): 로컬 jsonl `data/reviews/error_reports.jsonl`에 한 줄씩 덧붙인다.
- `data/reviews/`는 git에서 빠진다. 서버 디스크에만 남으므로 서버를 새로 만들면 사라진다.
  `REPORT_STORE=supabase`면 `error_reports_supabase.py`가 이 파일에 쓴 뒤 Supabase 표에도 복사한다.
- 받을 곳(Supabase 표·이슈 트래커 등), 보관 기간, 누가 읽고 처리하는지는 팀이 정한다. 정하면 이 클래스만 바꾼다(라우터는 그대로).
- 이메일은 남기지 않는다. 로그인 ID만 남긴다.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
from datetime import datetime, timezone
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "data" / "reviews" / "error_reports.jsonl"


def new_row(**fields) -> dict:
    return {"report_id": "r_" + secrets.token_hex(6), "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "NEW", **fields}


class ErrorReportStore:
    def __init__(self, path: Path = REPORTS):
        self.path = path
        self._lock = threading.Lock()

    def add(self, **fields) -> dict:
        row = new_row(**fields)
        self.append(row)
        return row

    def append(self, row: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:  # 쓰다 끊긴 줄은 건너뛴다
                continue
        return out

    def rows(self) -> list[dict]:
        with self._lock:
            return self._read()

    def read(self) -> tuple[list[dict], bool]:
        """(제보, 일부만 읽었는지). 파일은 언제나 전부다."""
        return self.rows(), False

    def put(self, row: dict) -> None:
        """이미 있는 제보면 바꾸고, 없으면 덧붙인다."""
        if self.update(row["report_id"], lambda _old: row) is None:
            self.append(row)

    def update(self, report_id: str, fn: Callable[[dict], dict]) -> dict | None:
        """제보 하나를 fn으로 바꿔 파일 전체를 다시 쓴다(임시 파일 교체, 원자적). 없으면 None."""
        with self._lock:
            rows = self._read()
            hit = None
            for i, r in enumerate(rows):
                if r.get("report_id") == report_id:
                    rows[i] = hit = fn(dict(r))
                    break
            if hit is None:
                return None
            tmp = self.path.with_suffix(".jsonl.tmp")
            with tmp.open("w", encoding="utf-8", newline="\n") as f:
                f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
            os.replace(tmp, self.path)
            return hit
