"""kordoc(https://github.com/chrisryugj/kordoc, MIT)으로 첨부 파일을 읽는다(2026-11-30 사용자 결정·팀 검토 전).

왜 kordoc인가(첨부 15개 표본 비교, 2026-11-30): 내장 추출기보다
- 표를 GFM 파이프 표로 살린다(내장 hwp·pdf 추출은 칸이 줄글로 풀린다)
- OCR(내장 PP-OCRv5 한국어, 로컬 CPU·API 키 없음)이 Tesseract보다 한글을 더 읽고 음절 사이 공백을 끼우지 않는다
- HWP3·HWPML·DOCX·XLSX까지 읽는다

여기서 하는 일: 파일 묶음을 임시 폴더에 짧은 이름으로 복사 → `kordoc --format json` 한 번 실행 → 파일별 결과를 돌려준다.
- 배포용(복사 방지) hwp는 넘기지 않는다. 지금처럼 저장된 미리보기만 쓴다(호출하는 쪽이 거른다)
- kordoc이 없거나 실패하면 None을 돌려주고, 호출한 쪽이 내장 추출기로 읽는다
- 노드 실행 파일 위치: 환경변수 KORDOC_BIN → tools/kordoc/node_modules/.bin/kordoc → PATH의 kordoc
- OCR 모델은 KORDOC_MODEL_CACHE(이미지에서는 /opt/kordoc/models)에 둔다. 없으면 첫 사용 때 내려받는다(~33MB)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VERSION = "4.25.33"  # tools/kordoc/package.json과 맞춘다
BASE_ARGS = ["--format", "json", "--table-format", "gfm", "--plain", "--no-images", "--silent", "--jobs", "1"]
SKIP_STATUS = {"DISTRIBUTION_DOC_UNSUPPORTED"}  # 복사 방지 문서는 본문을 풀지 않는다(기존 정책 유지)


def find_kordoc() -> list[str] | None:
    """실행 명령(리스트) 또는 None."""
    cands = [os.environ.get("KORDOC_BIN"), str(REPO / "tools" / "kordoc" / "node_modules" / ".bin" / ("kordoc.cmd" if os.name == "nt" else "kordoc")),
             shutil.which("kordoc")]
    for c in cands:
        if c and Path(c).exists():
            return [c]
    return None


def _text_of(d: dict) -> tuple[str, list[int] | None]:
    """PDF는 쪽마다 `=== p.N ===` 구분선을 넣고(내장 추출기와 같은 모양) 쪽 시작 오프셋을 돌려준다."""
    pages = d.get("pages") or []
    if d.get("fileType") == "pdf" and pages:
        parts, offsets, pos = [], [], 0
        for p in pages:
            head = f"=== p.{p.get('pageNumber', len(offsets) + 1)} ===\n"
            offsets.append(pos)
            body = (p.get("markdown") or "").strip()
            parts.append(head + body + "\n")
            pos += len(head) + len(body) + 1
        return "".join(parts), offsets
    return d.get("markdown") or "", None


def summarize(d: dict, ocr: bool) -> dict:
    """kordoc JSON 하나 → {text, page_offsets, pages, ocr_pages, ocr_used, warnings}."""
    text, offsets = _text_of(d)
    text = re.sub(r"\n{3,}", "\n\n", text)
    qs = d.get("qualitySummary") or {}
    ocr_pages = list(qs.get("ocrCandidatePages") or [])
    is_image = d.get("fileType") == "image"
    codes = {w.get("code") for w in d.get("warnings") or []}
    applied = "OCR_APPLIED" in codes  # 스캔 PDF를 OCR로 읽으면 후보 쪽 목록은 비고 이 경고가 붙는다
    return {"text": text, "page_offsets": offsets, "pages": d.get("pageCount"),
            "ocr_used": bool(ocr and (is_image or ocr_pages or applied)), "ocr_pages": len(ocr_pages) or (1 if is_image or applied else 0),
            "warnings": sorted({w.get("code") for w in d.get("warnings") or [] if w.get("code")})}


def run_batch(paths: list[Path], ocr: bool = True, timeout: int = 1800, cmd: list[str] | None = None) -> dict[str, dict] | None:
    """paths를 한 번에 읽어 {파일 이름: summarize 결과}를 돌려준다. kordoc이 없으면 None, 실패한 파일은 빠진다."""
    cmd = cmd or find_kordoc()
    if not cmd or not paths:
        return None if not cmd else {}
    tmp = Path(tempfile.mkdtemp(prefix="kordoc_"))
    try:
        inp, out = tmp / "in", tmp / "out"
        inp.mkdir()
        out.mkdir()
        names = {}
        for i, p in enumerate(paths):  # 파일 이름에 공백·괄호·한글이 많고 줄기가 겹칠 수 있어 짧은 이름으로 바꿔 넘긴다
            short = f"k{i:04d}{p.suffix.lower()}"
            shutil.copyfile(p, inp / short)
            names[f"k{i:04d}"] = p.name
        args = cmd + [str(inp / s) for s in sorted(os.listdir(inp))] + ["-d", str(out)] + BASE_ARGS + (["--ocr"] if ocr else [])
        try:
            subprocess.run(args, check=False, capture_output=True, timeout=timeout, env={**os.environ, "NO_COLOR": "1"})
        except (subprocess.TimeoutExpired, OSError):
            pass  # 끝난 파일까지는 쓴다
        res = {}
        for stem, name in names.items():
            f = out / f"{stem}.json"
            if not f.exists():
                continue
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("success") is False:
                continue
            res[name] = summarize(d, ocr)
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
