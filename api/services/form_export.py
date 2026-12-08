"""초안을 공고 원문 양식 파일에 채워 HWPX로 내려준다(2026-12-08 사용자 결정, 팀 검토 전).

kordoc `fill`이 양식 표에서 항목 이름(라벨) 옆 칸을 찾아 값을 넣는다. 원본 표·글꼴·쪽 설정은 그대로 둔다.
- HWP·HWPX: 원본에 바로 채운다. HWP도 결과는 HWPX다(HWP 저장은 kordoc의 추가 패키지가 필요해 쓰지 않는다)
- PDF·DOCX: 칸을 채울 수 없어, kordoc이 읽은 표(마크다운)로 HWPX를 새로 만든 뒤 채운다. 표 구성은 같지만 모양은 원본과 다르다
- 같은 이름의 칸이 여러 곳이면(예: 본사 전화·공장 전화, 서식 1·2의 기업명) kordoc은 모두 채우고, 빈 값을 주면 그 칸의 원래 글자
  (예: '(우 : )')를 지운다. 그래서 위치가 분명한 칸만 채우고 나머지는 'skipped'로 돌려줘 사용자가 옮겨 적게 한다
- 보기(□) 칸과 표 칸은 채우지 않는다(체크 표시·행 맞춤을 아직 못 한다)
값은 화면에서 사용자가 확인·수정한 글을 그대로 받는다(AI 예시 칸 포함, 사용자 결정). 파일과 값은 임시 폴더에서 쓰고 바로 지운다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from .form_upload import UploadError, read_markdown

REPO = Path(__file__).resolve().parents[2]
FILLABLE = ("hwp", "hwpx")
REBUILD = ("pdf", "docx")
MAX_VALUE = 2000
PAGE_MARK = re.compile(r"^=== p\.\d+ ===\s*$", re.M)
NUMERIC = re.compile(r"^[\d,.\s~\-]+$")


def form_files_dir() -> Path:
    """양식 원본 폴더. 매일 파이프라인이 새 공고 양식을 data/bizinfo/files/forms에 받는다(tools/pipeline/daily.py).
    그 폴더가 아직 없으면 처음 시험으로 받아 둔 forms_trial을 쓴다."""
    env = os.environ.get("APP_FORM_FILES_DIR", "").strip()
    if env:
        return Path(env)
    files = REPO / "data" / "bizinfo" / "files"
    return files / "forms" if (files / "forms" / "manifest.json").is_file() else files / "forms_trial"


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _kordoc() -> list[str]:
    from tools import kordoc_extract as kx

    cmd = kx.find_kordoc()
    if not cmd:
        raise UploadError("READER_UNAVAILABLE", "양식을 채우는 도구가 서버에 없습니다. 관리자에게 알려 주세요.")
    return cmd


def _run(args: list[str], timeout: int = 90) -> str:
    try:
        p = subprocess.run([*_kordoc(), *args], capture_output=True, timeout=timeout, env={**os.environ, "NO_COLOR": "1"})
    except (subprocess.TimeoutExpired, OSError) as e:
        raise UploadError("FILL_FAILED", "양식 파일을 채우지 못했습니다.") from e
    if p.returncode != 0:
        raise UploadError("FILL_FAILED", "양식 파일을 채우지 못했습니다(복사 방지 문서이거나 표 구조를 읽지 못했습니다).")
    return p.stdout.decode("utf-8", "replace")


def to_fillable(data: bytes, ext: str, tmp: Path) -> tuple[Path, bool]:
    """채울 수 있는 파일 경로와 '새로 만든 양식인지'. PDF·DOCX는 읽은 표로 HWPX를 만든다."""
    if ext in FILLABLE:
        src = tmp / f"form.{ext}"
        src.write_bytes(data)
        return src, False
    if ext not in REBUILD:
        raise UploadError("UNSUPPORTED_FORMAT", "HWP·HWPX·PDF·DOCX 양식만 채울 수 있습니다.")
    md = read_markdown(data, ext)
    if not md:
        raise UploadError("FILL_FAILED", "양식에서 표를 읽지 못해 채울 파일을 만들지 못했습니다.")
    mdf = tmp / "form.md"
    mdf.write_text(PAGE_MARK.sub("", md), encoding="utf-8")
    out = tmp / "rebuilt.hwpx"
    _run(["generate", str(mdf), "-o", str(out), "--silent"])
    if not out.is_file():
        raise UploadError("FILL_FAILED", "양식에서 표를 읽지 못해 채울 파일을 만들지 못했습니다.")
    return out, True


def _value(field: Mapping, text: str) -> str:
    """단위 칸(예: '억원' 칸)은 kordoc이 단위 글자를 덮어쓰므로 숫자 뒤에 단위를 붙인다."""
    text = text.strip()[:MAX_VALUE]
    unit = field.get("unit") or ""
    if unit and NUMERIC.match(text) and not text.endswith(unit):
        return f"{text}{unit}"
    return text


def plan_fill(form_fields: list[Mapping], file_fields: list[Mapping], values: Mapping[str, str],
              counts: Mapping[str, int]) -> tuple[dict, list[dict]]:
    """kordoc에 넘길 {라벨: 값 또는 [값...]}과 채우지 않은 칸 목록.

    counts: kordoc이 양식에서 찾은 라벨별 칸 수(dry-run). file_fields: 같은 파일의 모든 서식 항목(문서 순서) — 몇 번째 칸인지 맞춘다.
    같은 라벨이 여러 곳이면 우리 항목 수와 kordoc 칸 수가 같고, 앞에서부터 빈틈없이 값이 있을 때만 배열로 채운다(빈 값은 원래 글자를 지운다).
    """
    skipped: list[dict] = []
    order: dict[str, list[str]] = {}
    for f in file_fields:
        order.setdefault(_norm(f.get("label", "")), []).append(f["id"])
    wanted: dict[str, dict[str, str]] = {}  # 라벨 → {field_id: 값}
    labels: dict[str, str] = {}
    for f in form_fields:
        text = (values.get(f["id"]) or "").strip()
        if not text:
            continue
        if f.get("kind") == "table" or f.get("options"):
            skipped.append({"field_id": f["id"], "label": f.get("label", ""), "reason": "보기·표 칸은 직접 표시해 주세요"})
            continue
        key = _norm(f.get("label", ""))
        if not key:
            continue
        wanted.setdefault(key, {})[f["id"]] = _value(f, text)
        labels.setdefault(key, f.get("label", ""))
    fill: dict = {}
    for key, vals in wanted.items():
        label = labels[key]
        n_kordoc = counts.get(label, 0)
        ids = order.get(key) or list(vals)
        if n_kordoc == 0:
            skipped += [{"field_id": i, "label": label, "reason": "양식에서 이 칸을 찾지 못했습니다"} for i in vals]
        elif n_kordoc == 1 and len(ids) == 1:
            fill[label] = next(iter(vals.values()))
        elif n_kordoc == len(ids):
            arr = []
            for i in ids:  # 앞에서부터 값이 이어지는 데까지만
                if i not in vals:
                    break
                arr.append(vals[i])
            fill[label] = arr if arr else None
            done = set(ids[: len(arr)])
            skipped += [{"field_id": i, "label": label, "reason": "같은 이름의 칸이 여러 곳이라 직접 옮겨 적어 주세요"}
                        for i in vals if i not in done]
            if not arr:
                fill.pop(label)
        else:
            skipped += [{"field_id": i, "label": label, "reason": "같은 이름의 칸이 여러 곳이라 직접 옮겨 적어 주세요"} for i in vals]
    return fill, skipped


def label_counts(src: Path, labels: list[str], tmp: Path) -> dict[str, int]:
    """kordoc dry-run으로 라벨마다 채워질 칸 수."""
    if not labels:
        return {}
    probe = tmp / "probe.json"
    probe.write_text(json.dumps({lb: "x" for lb in labels}, ensure_ascii=False), encoding="utf-8")
    out = _run(["fill", str(src), "-j", str(probe), "--dry-run", "--silent"])
    try:
        targets = json.loads(out[out.index("{"):]).get("targets") or []
    except ValueError:
        return {}
    counts: dict[str, int] = {}
    for t in targets:
        counts[t.get("key", "")] = counts.get(t.get("key", ""), 0) + 1
    return counts


def export_form(data: bytes, ext: str, form_fields: list[Mapping], file_fields: list[Mapping],
                values: Mapping[str, str]) -> tuple[bytes, dict]:
    """양식 파일에 값을 채운 HWPX 바이트와 보고서 {filled, skipped, rebuilt}."""
    tmp = Path(tempfile.mkdtemp(prefix="form_export_"))
    try:
        src, rebuilt = to_fillable(data, ext, tmp)
        keys = sorted({f.get("label", "") for f in form_fields if (values.get(f["id"]) or "").strip() and f.get("label")})
        counts = label_counts(src, keys, tmp)
        fill, skipped = plan_fill(form_fields, file_fields, values, counts)
        out = tmp / "filled.hwpx"
        if fill:
            vj = tmp / "values.json"
            vj.write_text(json.dumps(fill, ensure_ascii=False), encoding="utf-8")
            _run(["fill", str(src), "-j", str(vj), "-o", str(out), "--silent"])
        elif src.suffix == ".hwpx":
            shutil.copyfile(src, out)
        else:  # 채울 값이 없는 HWP: 서식 그대로 HWPX로만 바꾼다
            _run(["to-hwpx", str(src), "-o", str(out), "--silent"])
        if not out.is_file():
            raise UploadError("FILL_FAILED", "양식 파일을 채우지 못했습니다.")
        filled = sum(len(v) if isinstance(v, list) else 1 for v in fill.values())
        return out.read_bytes(), {"filled": filled, "skipped": skipped, "rebuilt": rebuilt}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
