"""초안을 공고 원문 양식 파일에 채워 HWPX로 내려준다(2026-12-08 사용자 결정, 팀 검토 전).

kordoc `fill`이 양식 표에서 항목 이름(라벨) 옆 칸을 찾아 값을 넣는다. 원본 표·글꼴·쪽 설정은 그대로 둔다.
- HWP·HWPX: 원본에 바로 채운다. HWP도 결과는 HWPX다(HWP 저장은 kordoc의 추가 패키지가 필요해 쓰지 않는다)
- PDF·DOCX: 칸을 채울 수 없어, kordoc이 읽은 표(마크다운)로 HWPX를 새로 만든 뒤 채운다. 표 구성은 같지만 모양은 원본과 다르다
- 같은 이름의 칸이 여러 곳이면(예: 본사 전화·공장 전화, 서식 1·2의 기업명) kordoc은 모두 채우고, 빈 값을 주면 그 칸의 원래 글자
  (예: '(우 : )')를 지운다. 그래서 위치가 분명한 칸만 채우고 나머지는 'skipped'로 돌려줘 사용자가 옮겨 적게 한다
- 보기(□)는 보기 글자가 한 곳뿐일 때 ■로 바꾸고, 표는 머리글이 한 곳뿐일 때 아래 빈 행에 쓴다(2026-12-16)
값은 화면에서 사용자가 확인·수정한 글을 그대로 받는다(AI 예시 칸 포함, 사용자 결정). 파일과 값은 임시 폴더에서 쓰고 바로 지운다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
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


# 한 파일의 여러 서식(신청서·계획서·동의서 서명란)에 같은 값이 되풀이되는 칸(2026-12-16)
SAME_EVERYWHERE = re.compile(r"^(?:기업명|업체명|회사명|상호|법인명|기업체명|신청기업명?|대표자|대표자명|대표자성명|사업자등록번호|법인등록번호)$")


def plan_fill(form_fields: list[Mapping], file_fields: list[Mapping], values: Mapping[str, str],
              counts: Mapping[str, int], pinned: Mapping[str, int] | None = None,
              scalar_ok: set[str] | None = None) -> tuple[dict, list[dict]]:
    """kordoc에 넘길 {라벨: 값 또는 [값...]}과 채우지 않은 칸 목록.

    counts: kordoc이 양식에서 찾은 라벨별 칸 수(dry-run). file_fields: 같은 파일의 모든 서식 항목(문서 순서) — 몇 번째 칸인지 맞춘다.
    같은 라벨이 여러 곳이면 우리 항목 수와 kordoc 칸 수가 같고, 앞에서부터 빈틈없이 값이 있을 때만 배열로 채운다(빈 값은 원래 글자를 지운다).
    pinned: field_id → kordoc 칸 번호(pin_slots). 우리 항목은 하나인데 같은 이름 칸이 여러 곳일 때, 앞 칸이 모두 빈칸이라
    확인된 경우만 [빈값…, 값]으로 그 칸 하나를 채운다(예: 본사·공장 전화와 담당자 전화, 2026-12-16).
    """
    pinned = pinned or {}
    scalar_ok = scalar_ok if scalar_ok is not None else set()  # 모든 칸이 '같은 줄 오른쪽 칸'인 라벨(표 머리글이 섞이면 안 된다)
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
        pin = pinned.get(next(iter(vals))) if len(vals) == 1 and n_kordoc > 1 else None
        if n_kordoc > 1 and SAME_EVERYWHERE.search(key) and label in scalar_ok and len(set(vals.values())) == 1:
            # 기업명·대표자처럼 서식마다 같은 값인 칸: 한 값으로 넘기면 kordoc이 첫 칸과 '빈 칸'에만 쓴다(남의 글은 그대로)
            fill[label] = next(iter(vals.values()))
        elif pin is not None and pin < n_kordoc:
            fill[label] = [""] * pin + [next(iter(vals.values()))]
        elif n_kordoc == 0:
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


def _klabel(s: str) -> str:
    """kordoc의 라벨 정규화(normalizeLabel)와 같게: 띄어쓰기·괄호·쌍점·가운뎃점을 뺀다."""
    return re.sub(r"[:：\s()（）·]", "", (s or "").strip())


def _json_out(out: str) -> dict:
    try:
        return json.loads(out[out.index("{"):])
    except ValueError:
        return {}


def dry_targets(src: Path, labels: list[str], tmp: Path) -> list[dict]:
    """kordoc dry-run: 라벨마다 값을 쓸 칸 {key, index, label, target:{table,row,col}}(문서 순서)."""
    if not labels:
        return []
    probe = tmp / "probe.json"
    probe.write_text(json.dumps({lb: "x" for lb in labels}, ensure_ascii=False), encoding="utf-8")
    return _json_out(_run(["fill", str(src), "-j", str(probe), "--dry-run", "--silent"])).get("targets") or []


def counts_of(targets: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in targets:
        counts[t.get("key", "")] = counts.get(t.get("key", ""), 0) + 1
    return counts


def label_counts(src: Path, labels: list[str], tmp: Path) -> dict[str, int]:
    """kordoc dry-run으로 라벨마다 채워질 칸 수."""
    return counts_of(dry_targets(src, labels, tmp))


def cell_list(src: Path) -> list[dict]:
    """kordoc dry-run 필드 목록(문서 순서): 라벨 칸마다 {label, value(옆 칸 지금 글자), row, col}. 표 번호는 없어 행이 줄면 다음 표다."""
    return _json_out(_run(["fill", str(src), "--dry-run", "--silent"])).get("fields") or []


def current_cells(src: Path, cells: list[dict] | None = None) -> dict[str, list[str]]:
    """정규화 라벨 → 옆 칸의 지금 글자 [문서 순서]."""
    out: dict[str, list[str]] = {}
    for f in cells if cells is not None else cell_list(src):
        out.setdefault(_klabel(f.get("label", "")), []).append(str(f.get("value") or ""))
    return out


def _segments(cells: list[dict]) -> list[tuple]:
    """kordoc 필드 목록 → [(표 번호, 행, 열, 정규화 라벨)]. 표 번호가 없어 행 번호가 줄어들면 다음 표로 본다."""
    seg, last, rows = 0, -1, []
    for c in cells:
        r, col = int(c.get("row", 0) or 0), int(c.get("col", 0) or 0)
        if r < last:
            seg += 1
        last = r
        rows.append((seg, r, col, _klabel(c.get("label", ""))))
    return rows


def side_targets(targets: list[dict], rows: list[tuple]) -> dict[str, list[bool | None]]:
    """라벨별 kordoc 칸마다 '같은 줄 오른쪽 칸에 쓰는가'(표 머리글이면 아래 칸에 쓴다). 라벨 칸과는 정규화 라벨 안의 순서로 맞춘다."""
    occ: dict[str, list[tuple]] = {}
    for x in rows:
        occ.setdefault(x[3], []).append(x)
    out: dict[str, list[bool | None]] = {}
    for key in {t.get("key", "") for t in targets}:
        ts = sorted((t for t in targets if t.get("key") == key), key=lambda t: t.get("index", 0))
        seen: dict[str, int] = {}
        flags = []
        for t in ts:
            k = _klabel(t.get("label", ""))
            n = seen.get(k, 0)
            seen[k] = n + 1
            cell = occ.get(k, [])[n] if n < len(occ.get(k, [])) else None
            g = t.get("target")
            if not g:  # kordoc이 쓸 칸이 없는 라벨(표 머리글 끝 등)은 어차피 안 쓰므로 판단에서 뺀다
                flags.append(None)
                continue
            flags.append(cell is not None and g.get("row") == cell[1] and g.get("col", -1) > cell[2])
        out[key] = flags
    return out


def _locate(fields: list[Mapping], rows: list[tuple]) -> dict[str, int | None]:
    """항목 → kordoc 필드 목록의 몇 번째 라벨 칸인지(같은 이름은 문서 순서대로 앞에서부터 하나씩)."""
    used: set[int] = set()
    out: dict[str, int | None] = {}
    for f in fields:
        k = _klabel(f.get("label", ""))
        i = next((j for j, x in enumerate(rows) if j not in used and x[3] == k), None) if k else None
        if i is not None:
            used.add(i)
        out[f["id"]] = i
    return out


def group_headers(form_fields: list[Mapping], counts: Mapping[str, int], cells: list[dict]) -> dict[str, list[str]]:
    """값 칸이 없는 묶음 제목(예: 세로로 쓴 '소재지' 오른쪽에 '본사'·'공장' 줄)을 찾는다(2026-12-16).

    kordoc이 채울 칸을 못 찾은 항목이 양식에 라벨 칸으로는 있고, 같은 표에서 그 칸보다 오른쪽·아래(다음 왼쪽 라벨 전까지)에
    우리 항목의 라벨 칸이 있으면 그 항목들을 묶음으로 본다. → {제목 field_id: [묶음 field_id...]}"""
    rows = _segments(cells)
    where = _locate([f for f in form_fields if f.get("label")], rows)
    out: dict[str, list[str]] = {}
    for f in form_fields:
        i = where.get(f["id"])
        if i is None or counts.get(f.get("label", ""), 0):
            continue
        s, r, col, _ = rows[i]
        end = next((x[1] for x in rows[i + 1:] if x[0] == s and x[1] > r and x[2] <= col), None)
        once = {k for k in {x[3] for x in rows} if sum(1 for x in rows if x[3] == k) == 1}  # 같은 이름 라벨은 어느 칸인지 몰라 뺀다
        members = [g["id"] for g in form_fields if g["id"] != f["id"] and where.get(g["id"]) is not None
                   and rows[where[g["id"]]][3] in once
                   and rows[where[g["id"]]][0] == s and r <= rows[where[g["id"]]][1] < (end if end is not None else 10**6)
                   and rows[where[g["id"]]][2] > col and counts.get(g.get("label", ""), 0)]
        if members:
            out[f["id"]] = members
    return out


def pin_slots(form_fields: list[Mapping], file_fields: list[Mapping], targets: list[dict],
              cells: Mapping[str, list[str]]) -> dict[str, int]:
    """우리 항목은 하나인데 kordoc이 같은 이름 칸을 여러 곳 찾았을 때, 몇 번째 칸인지 정한다.

    문서 순서에서 바로 앞의 '한 곳뿐인' 항목(예: 담당자 전화 앞의 부서/직위)을 기준으로, 그 뒤에 처음 나오는 같은 이름 칸을 고른다.
    그 앞의 같은 이름 칸에는 빈 값이 들어가므로, 앞 칸이 모두 지금 빈칸일 때만 고른다(안내 글자 '(우 : )' 같은 것을 지우지 않게)."""
    by_key: dict[str, list[dict]] = {}
    for t in targets:
        by_key.setdefault(t.get("key", ""), []).append(t)
    for ts in by_key.values():
        ts.sort(key=lambda t: t.get("index", 0))

    def pos(t: dict) -> tuple:
        g = t.get("target") or {}
        return (g.get("table", 0), g.get("row", 0), g.get("col", 0))

    order = [f for f in file_fields if f.get("label")]
    same = {}
    for f in order:
        same[_norm(f["label"])] = same.get(_norm(f["label"]), 0) + 1
    where = {f["id"]: i for i, f in enumerate(order)}
    pinned: dict[str, int] = {}
    for f in form_fields:
        label = f.get("label", "")
        ts = by_key.get(label, [])
        if len(ts) < 2 or f["id"] not in where:
            continue
        if same.get(_norm(label)) == len(ts):  # 우리 항목 수와 칸 수가 같으면 문서 순서대로 몇 번째인지가 곧 칸 번호
            idx = [x["id"] for x in order if _norm(x["label"]) == _norm(label)].index(f["id"])
        elif same.get(_norm(label)) == 1:
            anchor = next((pos(by_key[x["label"]][0]) for x in reversed(order[:where[f["id"]]])
                           if len(by_key.get(x["label"], [])) == 1), None)
            if anchor is None:
                continue
            idx = next((k for k, t in enumerate(ts) if pos(t) > anchor), None)
            if idx is None:
                continue
        else:
            continue
        seen: dict[str, int] = {}
        safe = True
        for t in ts[:idx]:  # 앞 칸들이 모두 지금 빈칸인가(같은 정규화 라벨 안에서 몇 번째인지로 맞춘다)
            k = _klabel(t.get("label", ""))
            n = seen.get(k, 0)
            seen[k] = n + 1
            now = cells.get(k, [])
            if n >= len(now) or now[n].strip():
                safe = False
                break
        if safe:
            pinned[f["id"]] = idx
    return pinned


# kordoc 라벨이지만 입력 칸이 아닌 것: 단위·합계·표 머리글 같은 글자
EXTRA_NOISE = re.compile(r"^(?:[천백만억]*원|%|명|개|계|합계|소계|총계|구분|비고|내용|주요내용|년월일|일자|기타|단위.*|[\d①-⑳.]+"
                         r"|접수번호|처리번호|관리번호|접수일자?|처리기간|제출서류|구비서류|첨부서류)$")
EXTRA_NOISE2 = re.compile(r"^(?:\[?서식|예\)|※|주\)|\*)|합\s*계|소\s*계|신청인$|인증신청|조사|검토|확인$|^붙임")  # 서식 번호·작성 예·흐름도 상자
PLACEHOLDER = re.compile(r"[\s\[\]()（）:：\-~/]|우편번호|우")  # '[   ]'·'(우 : )' 같은 빈 자리 표시는 빈칸으로 본다


def _display(label: str) -> str:
    """'대 표 자' → '대표자', '소\n재\n지' → '소재지'. 한 글자씩 띄운 한글만 붙이고 나머지 띄어쓰기는 하나로."""
    s = re.sub(r"\s*\n\s*", "", label or "").strip()
    toks = s.split()
    if len(toks) > 1 and all(len(x) == 1 for x in toks):
        return "".join(toks)
    return " ".join(toks)


def _cell_key(t: Mapping) -> tuple:
    g = t.get("target") or {}
    return (g.get("table"), g.get("row"), g.get("col"))


def extra_fields(form_fields: list[Mapping], file_fields: list[Mapping], cells: list[dict], src: Path, tmp: Path) -> list[dict]:
    """양식 항목 목록이 놓친 칸(예: 대표자·사업시작일)을 kordoc 라벨 목록에서 찾아 더한다(2026-12-16 사용자 결정).

    고른 서식의 표 안에서, 우리 항목에 없는 라벨이고, 파일 전체에서 한 번만 나오고, 옆 칸이 지금 비어 있으며,
    kordoc이 같은 줄 오른쪽 칸에 값을 쓰는 것만 고른다(표 머리글·단위·합계는 뺀다). → [{id, label, after}]
    after: 문서 순서로 바로 앞에 오는 우리 항목 id(없으면 None, 맨 앞)."""
    rows = _segments(cells)
    if not rows:
        return []
    # 같은 파일의 여러 서식을 한 번에 받을 때 겹치지 않게 서식 접두어를 붙인다('p1-f03' → 'p1-k01')
    first = str(form_fields[0]["id"]) if form_fields else ""
    prefix = first.split("-")[0] + "-" if "-" in first else "x-"
    labeled = [f for f in file_fields if f.get("label")]
    where = _locate(labeled, rows)  # 파일 전체 항목을 문서 순서로 맞춘 뒤 고른 서식 항목만 본다
    mine = {f["id"] for f in form_fields}
    pos = {i: fid for fid, i in where.items() if i is not None and fid in mine}
    segs = {rows[i][0] for i in pos}
    known = {_klabel(f["label"]) for f in labeled}
    freq: dict[str, int] = {}
    for x in rows:
        freq[x[3]] = freq.get(x[3], 0) + 1
    first = {}
    for i, x in enumerate(rows):
        first.setdefault(x[3], i)
    cand = [i for i, x in enumerate(rows) if x[0] in segs and x[3] and x[3] not in known and first[x[3]] == i
            and not EXTRA_NOISE.match(x[3]) and not EXTRA_NOISE2.search(_display(cells[i].get("label", "")))
            and not PLACEHOLDER.sub("", str(cells[i].get("value") or ""))]
    if not cand:
        return []
    labels = {i: _display(cells[i].get("label", "")) for i in cand}
    # 이미 우리 항목이 쓰는 칸. kordoc은 한 칸을 가장 비슷한 이름 하나에만 주므로 따로 돌린다('⑤ 대표자명' vs '⑤ 대표자명*')
    taken = {_cell_key(t) for t in dry_targets(src, sorted({f["label"] for f in labeled}), tmp) if t.get("target")}
    by_key: dict[str, list[dict]] = {}
    for t in dry_targets(src, sorted(set(labels.values())), tmp):
        by_key.setdefault(t.get("key", ""), []).append(t)
    out = []
    for i in cand:
        ts = sorted(by_key.get(labels[i], []), key=lambda t: t.get("index", 0))
        if not ts or not ts[0].get("target") or _cell_key(ts[0]) in taken:  # '⑤ 대표자명*'처럼 이름만 다른 같은 칸이면 뺀다
            continue
        taken.add(_cell_key(ts[0]))
        g = ts[0].get("target") or {}  # 같은 이름이 뒤에 또 있으면(예: 거래처 표의 대표자) 첫 칸 하나만 채운다
        if g.get("row") != rows[i][1] or g.get("col", -1) <= rows[i][2]:  # 같은 줄 오른쪽 칸에 쓰는 것만(표 머리글은 아래 칸에 쓴다)
            continue
        after = max((j for j in pos if j < i), default=None)
        out.append({"id": f"{prefix}k{len(out) + 1:02d}", "label": labels[i], "kind": "short", "extra": True,
                    "after": pos[after] if after is not None else None})
    return out


SPACED_EN = re.compile(r"^[A-Za-z]+(?:\s*[-./]\s*[A-Za-z]+)+$")


def fix_spaced_labels(src: Path, labels: list[str], tmp: Path) -> Path:
    """'E - mail'처럼 기호 앞뒤를 띄운 영어 항목 이름을 kordoc이 라벨로 알아보지 못한다(kordoc 4.25.33).
    채울 임시 HWPX에서 그 글자만 붙여 쓴다('E-mail'). 원본 파일은 그대로다. 바꿀 것이 없으면 src를 그대로 돌려준다."""
    spaced = [lb for lb in labels if SPACED_EN.match(lb.strip()) and re.search(r"\s", lb)]
    if not spaced:
        return src
    hwpx = src
    if src.suffix.lower() != ".hwpx":
        hwpx = tmp / "converted.hwpx"
        _run(["to-hwpx", str(src), "-o", str(hwpx), "--silent"])
        if not hwpx.is_file():
            return src
    pats = [(re.compile(r"(<hp:t>)\s*" + r"\s*".join(re.escape(p) for p in lb.split()) + r"\s*(</hp:t>)"),
             r"\g<1>" + re.sub(r"\s+", "", lb).replace("\\", "\\\\") + r"\g<2>") for lb in spaced]
    out = tmp / "labels_fixed.hwpx"
    changed = False
    with zipfile.ZipFile(hwpx) as zin, zipfile.ZipFile(out, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename.startswith("Contents/section") and info.filename.endswith(".xml"):
                text = data.decode("utf-8")
                for pat, rep in pats:
                    text, n = pat.subn(rep, text)
                    changed = changed or n > 0
                data = text.encode("utf-8")
            zout.writestr(info, data)
    return out if changed else hwpx


# ── 보기 칸 표시(2026-12-16): '운전□ / 시설□'처럼 보기 글자 바로 옆의 □를 ■로 바꾼다 ──
BOXES = "□☐"
T_RUN = re.compile(r"(<hp:t>)([^<]*)(</hp:t>)")


def _choice_pats(option: str) -> list[re.Pattern]:
    o = r"\s*".join(re.escape(ch) for ch in re.sub(r"\s+", "", option))
    return [re.compile(rf"({o})(\s*)[{BOXES}]"), re.compile(rf"[{BOXES}](\s*)({o})")]


def _as_hwpx(src: Path, tmp: Path) -> Path | None:
    if src.suffix.lower() == ".hwpx":
        return src
    out = tmp / "tick_src.hwpx"
    if not out.is_file():
        _run(["to-hwpx", str(src), "-o", str(out), "--silent"])
    return out if out.is_file() else None


def _section_runs(hwpx: Path) -> list[str]:
    with zipfile.ZipFile(hwpx) as z:
        return [m.group(2) for n in z.namelist() if n.startswith("Contents/section") and n.endswith(".xml")
                for m in T_RUN.finditer(z.read(n).decode("utf-8", "ignore"))]


def _hits(runs: list[str], option: str) -> int:
    return sum(len(p.findall(r)) for r in runs for p in _choice_pats(option))


def split_choice(value: str) -> list[str]:
    """화면은 고른 보기를 줄바꿈으로 이어 보낸다(보기 글자에 쉼표·가운뎃점이 있을 수 있어서)."""
    return [v.strip() for v in (value or "").split("\n") if v.strip()]


def tickable_choices(src: Path, form_fields: list[Mapping], tmp: Path) -> set[str]:
    """보기마다 '보기□'(또는 '□보기')가 파일 전체에 꼭 한 번씩 있는 보기 칸 id."""
    choices = [f for f in form_fields if f.get("options") and f.get("kind") != "table"]
    if not choices:
        return set()
    hwpx = _as_hwpx(src, tmp)
    if hwpx is None:
        return set()
    runs = _section_runs(hwpx)
    return {f["id"] for f in choices if all(_hits(runs, o) == 1 for o in f["options"])}


def tick_choices(hwpx: Path, picks: Mapping[str, list[str]]) -> set[str]:
    """picks: field_id → 고른 보기. 보기마다 꼭 한 곳만 있을 때 그 □를 ■로 바꾼다. 바꾼 field_id를 돌려준다(파일을 고쳐 쓴다)."""
    runs = _section_runs(hwpx)
    ok = {fid for fid, opts in picks.items() if opts and all(_hits(runs, o) == 1 for o in opts)}
    if not ok:
        return set()
    pats = [p for fid in ok for o in picks[fid] for p in _choice_pats(o)]

    def fix_run(m: re.Match) -> str:
        s = m.group(2)
        for p in pats:
            s = p.sub(lambda x: x.group(0)[:-1] + "■" if x.group(0)[-1] in BOXES else "■" + x.group(0)[1:], s)
        return m.group(1) + s + m.group(3)

    tmp_out = hwpx.with_name(hwpx.stem + "_ticked.hwpx")
    with zipfile.ZipFile(hwpx) as zin, zipfile.ZipFile(tmp_out, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename.startswith("Contents/section") and info.filename.endswith(".xml"):
                data = T_RUN.sub(fix_run, data.decode("utf-8")).encode("utf-8")
            zout.writestr(info, data)
    shutil.move(str(tmp_out), str(hwpx))
    return ok


# ------------------------------------------------------------------ 표 칸(2026-12-16 사용자 결정)
# kordoc fill은 라벨 옆 칸 하나만 채운다. 연혁·거래처·예산 같은 표는 HWPX 안의 표를 직접 찾아 머리글 아래 빈 행에 쓴다.
# 머리글(항목의 columns)이 파일 전체에서 꼭 한 곳일 때만 쓴다. 행 이름(rows)이 있는 표는 그 이름의 행에 쓴다.
# 값은 JSON 문자열 [[칸, 칸, ...], ...](columns 순서). 이미 글자가 있는 칸은 덮어쓰지 않는다(작성 예시·합계 행 보호).
MAX_TABLE_ROWS = 30


def _xml_parser():
    from lxml import etree
    return etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)


def _local(el) -> str:
    tag = el.tag if isinstance(el.tag, str) else ""
    return tag.rsplit("}", 1)[-1]


def _cell_text(tc) -> str:
    return "".join(x.text or "" for x in tc.iter() if _local(x) == "t")


def _grid(tbl) -> list[dict]:
    """표 하나의 칸: [{r, c, cs, rs, text, el}] (이 표의 행만, 안쪽 표는 따로)"""
    out = []
    for tr in (x for x in tbl if _local(x) == "tr"):
        for tc in (x for x in tr if _local(x) == "tc"):
            addr = next((x for x in tc if _local(x) == "cellAddr"), None)
            span = next((x for x in tc if _local(x) == "cellSpan"), None)
            if addr is None:
                continue
            out.append({"r": int(addr.get("rowAddr", 0)), "c": int(addr.get("colAddr", 0)),
                        "cs": int(span.get("colSpan", 1)) if span is not None else 1,
                        "rs": int(span.get("rowSpan", 1)) if span is not None else 1, "text": _cell_text(tc), "el": tc})
    return out


UNIT_CELL = re.compile(r"^(?:[천백만억]*원|%|명|개|년|년도|월|일|건|회|천원|백만원)$")
SERIAL_CELL = re.compile(r"^\d{1,3}\.?$")  # 연번 칸('1', '2.'): 쓰지 않고, 빈 행 판단에서도 뺀다


def _empty(text: str) -> bool:
    return not PLACEHOLDER.sub("", text or "").strip()


def _open(text: str) -> bool:
    """값을 쓸 수 있는 칸: 비었거나 '( )'·'백만원'처럼 자리 표시·단위만 있다"""
    return _empty(text) or bool(UNIT_CELL.match(_norm(text)))


def _header_cols(grid: list[dict], columns: list[str]) -> tuple[int, list[dict]] | None:
    """머리글 행과 열마다의 머리글 칸. 열 이름이 그 행에 차례대로 모두 있어야 한다."""
    want = [_norm(c) for c in columns]
    for r in sorted({g["r"] for g in grid}):
        row = sorted((g for g in grid if g["r"] == r), key=lambda g: g["c"])
        picked, j = [], 0
        for w in want:
            while j < len(row) and _norm(row[j]["text"]) != w:
                j += 1
            if j == len(row):
                break
            picked.append(row[j])
            j += 1
        if len(picked) == len(want):
            return r, picked
    return None


def _table_slots(grid: list[dict], field: Mapping) -> list[list[dict | None]] | None:
    """표 항목의 쓸 칸: 행마다 [열 칸...](None은 쓰지 않는 칸). 행 이름이 있으면 찾은 이름의 행들, 없으면 머리글 아래 빈 행들."""
    found = _header_cols(grid, field.get("columns") or [])
    if not found:
        return None
    h, heads = found
    end_h = max(x["r"] + x["rs"] for x in heads)
    by_pos = {(g["r"], g["c"]): g for g in grid}
    later = sorted({g["r"] for g in grid if g["r"] >= end_h})
    labels = [_norm(x) for x in field.get("rows") or []]
    if labels:  # 행 이름 표: 첫 열(머리글 첫 칸 아래)이 행 이름, 나머지 열에 쓴다
        named: dict[str, list] = {}
        for r in later:
            name = _norm("".join(g["text"] for g in sorted(grid, key=lambda g: g["c"]) if g["r"] == r and g["c"] < heads[1]["c"]))
            cells = [by_pos.get((r, x["c"])) for x in heads[1:]]
            if name in labels and name not in named and all(c is not None and c["cs"] == x["cs"] for c, x in zip(cells, heads[1:])):
                named[name] = [None, *cells]
        out = [named[x] for x in labels if x in named]
        return out or None
    rows = []
    for r in later:
        cells = [by_pos.get((r, x["c"])) for x in heads]
        if any(c is None or c["cs"] != x["cs"] for c, x in zip(cells, heads)):
            if rows:
                break  # 열이 어긋나면 표의 다른 부분(합계·다른 머리글)이다
            continue
        rows.append([None if SERIAL_CELL.match(_norm(c["text"])) else c for c in cells])
    free = [c for c in rows if any(c) and all(x is None or _open(x["text"]) for x in c)]
    return free[:MAX_TABLE_ROWS] or None


def _section_roots(hwpx: Path) -> list[tuple[str, object]]:
    from lxml import etree
    with zipfile.ZipFile(hwpx) as z:
        return [(n, etree.fromstring(z.read(n), _xml_parser())) for n in z.namelist()
                if n.startswith("Contents/section") and n.endswith(".xml")]


def _all_grids(roots) -> list[list[dict]]:
    return [_grid(tbl) for _, root in roots for tbl in root.iter() if _local(tbl) == "tbl"]


def table_shapes(hwpx: Path, form_fields: list[Mapping]) -> dict[str, dict]:
    """채울 수 있는 표 항목 → {columns, rows(행 이름 또는 None), capacity(쓸 수 있는 행 수)}. 머리글이 한 곳인 표만."""
    tables = [f for f in form_fields if f.get("kind") == "table" and len(f.get("columns") or []) >= 2]
    if not tables:
        return {}
    grids = _all_grids(_section_roots(hwpx))
    out = {}
    for f in tables:
        hits = [s for s in (_table_slots(g, f) for g in grids) if s]
        if len(hits) == 1:
            rows = None
            if f.get("rows"):  # 찾은 행 이름만(양식 순서)
                got = {_norm(x) for x in f["rows"]} & set(_found_names(hits[0]))
                rows = [x for x in f["rows"] if _norm(x) in got]
            out[f["id"]] = {"columns": list(f["columns"]), "rows": rows, "capacity": len(hits[0]),
                            "skip": [j for j in range(len(f["columns"])) if all(row[j] is None for row in hits[0])]}
    return out


def _found_names(slots: list[list]) -> list[str]:
    return [_norm(_row_name(row)) for row in slots]


def _row_name(row: list) -> str:
    c = next((x for x in row[1:] if x is not None), None)
    if c is None:
        return ""
    tr = c["el"].getparent()
    first = next((x for x in tr if _local(x) == "tc"), None)
    return _cell_text(first) if first is not None else ""


def parse_table_value(value: str) -> list[list[str]]:
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [[str(c)[:MAX_VALUE] if c is not None else "" for c in row] for row in data[:MAX_TABLE_ROWS] if isinstance(row, list)]


def _write_cell(tc, text: str) -> None:
    from lxml import etree
    p = next((x for x in tc.iter() if _local(x) == "p"), None)
    if p is None:
        return
    ns = p.tag.rsplit("}", 1)[0] + "}" if p.tag.startswith("{") else ""
    run = next((x for x in p if _local(x) == "run"), None)
    if run is None:
        run = etree.Element(ns + "run", charPrIDRef="0")
        p.insert(0, run)
    for old in [x for x in run if _local(x) == "t"]:
        run.remove(old)
    t = etree.Element(ns + "t")
    t.text = re.sub(r"\s*\n\s*", " ", text)
    run.insert(0, t)
    for ls in [x for x in p if _local(x) == "linesegarray"]:  # 줄 배치 정보는 한글이 다시 만든다(옛 값이면 글자가 겹친다)
        p.remove(ls)


def fill_tables(hwpx: Path, form_fields: list[Mapping], values: Mapping[str, str]) -> dict[str, int]:
    """표 항목 값을 HWPX에 쓴다(파일을 고쳐 쓴다). → field_id → 쓴 칸 수"""
    from lxml import etree
    fields = {f["id"]: f for f in form_fields if f.get("kind") == "table" and len(f.get("columns") or []) >= 2}
    want = {fid: parse_table_value(values.get(fid, "")) for fid in fields if (values.get(fid) or "").strip()}
    want = {k: v for k, v in want.items() if any(any((c or "").strip() for c in row) for row in v)}
    if not want:
        return {}
    roots = _section_roots(hwpx)
    grids = _all_grids(roots)
    done: dict[str, int] = {}
    for fid, data in want.items():
        f = fields[fid]
        hits = [s for s in (_table_slots(g, f) for g in grids) if s]
        if len(hits) != 1:
            continue
        slots, n = hits[0], 0
        if f.get("rows"):  # 행 이름 표: 값의 첫 칸이 행 이름. 이름으로 행을 맞춘다
            by_name = {_norm(_row_name(s)): s for s in slots}
            pairs = [(by_name.get(_norm(row[0] if row else "")), row) for row in data]
        else:
            pairs = list(zip(slots, data))
        for cells, row in pairs:
            if cells is None:
                continue
            for cell, text in zip(cells, row):
                cur = _cell_text(cell["el"]) if cell is not None else ""
                if cell is None or not (text or "").strip() or not _open(cur):
                    continue
                unit = _norm(cur) if UNIT_CELL.match(_norm(cur)) else ""
                v = text.strip()
                _write_cell(cell["el"], f"{v}{unit}" if unit and NUMERIC.match(v) and not v.endswith(unit) else v)
                n += 1
        if n:
            done[fid] = n
    if not done:
        return {}
    tmp_out = hwpx.with_name(hwpx.stem + "_tables.hwpx")
    changed = dict(roots)
    with zipfile.ZipFile(hwpx) as zin, zipfile.ZipFile(tmp_out, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename in changed:
                data = etree.tostring(changed[info.filename], xml_declaration=True, encoding="UTF-8", standalone=True)
            zout.writestr(info, data)
    shutil.move(str(tmp_out), str(hwpx))
    return done


def _prepare_fill(src: Path, form_fields: list[Mapping], file_fields: list[Mapping], keys: list[str],
                  tmp: Path) -> tuple[Path, dict[str, int], dict[str, int], dict[str, list[str]], set[str], list[dict]]:
    """채울 파일(라벨 고친 것), 라벨별 칸 수, 같은 이름 칸에서 고른 칸 번호, 묶음 제목, 한 값으로 모두 채울 라벨, kordoc 필드 목록."""
    all_labels = sorted({f["label"] for f in file_fields if f.get("label")} | set(keys))
    src = fix_spaced_labels(src, all_labels, tmp)
    targets = dry_targets(src, all_labels, tmp)
    counts = counts_of(targets)
    cells = cell_list(src)
    rows = _segments(cells)
    side = side_targets(targets, rows)
    scalar_ok = {k for k, flags in side.items() if any(flags) and all(x is not False for x in flags)}
    pinned = pin_slots(form_fields, file_fields, targets, current_cells(src, cells)) if any(counts.get(k, 0) > 1 for k in keys) else {}
    for f in form_fields:  # 화면에서 더한 칸(extra_fields): 첫 칸이 같은 줄 오른쪽일 때만 그 칸 하나를 채운다
        if f.get("extra") and counts.get(f["label"], 0) > 1 and side.get(f["label"], [False])[0]:
            pinned[f["id"]] = 0
    groups = group_headers(form_fields, counts, cells) if any(f.get("label") and not counts.get(f["label"], 0) for f in form_fields) else {}
    return src, counts, pinned, groups, scalar_ok, cells


def _group_reasons(skipped: list[dict], form_fields: list[Mapping], groups: Mapping[str, list[str]]) -> None:
    label = {f["id"]: f.get("label", "") for f in form_fields}
    for s in skipped:
        if s["field_id"] in groups:
            names = "·".join(f"'{label[i]}'" for i in groups[s["field_id"]])
            s["reason"] = f"이 양식은 {names} 칸에 나눠 씁니다"


def preview_fill(data: bytes, ext: str, form_fields: list[Mapping], file_fields: list[Mapping]) -> dict:
    """모든 칸에 값이 있다고 치고 원본 양식에 들어갈 칸을 미리 본다(화면에서 칸마다 'HWP에 들어감'을 알리려고, 2026-12-16).

    파일은 만들지 않고 kordoc dry-run만 한다. 판단 규칙은 export_form과 같다(plan_fill·pin_slots)."""
    tmp = Path(tempfile.mkdtemp(prefix="form_preview_"))
    try:
        src, rebuilt = to_fillable(data, ext, tmp)
        values = {f["id"]: "x" for f in form_fields if f.get("label")}
        keys = sorted({f["label"] for f in form_fields if f.get("label")})
        src, counts, pinned, groups, scalar_ok, cells = _prepare_fill(src, form_fields, file_fields, keys, tmp)
        _, skipped = plan_fill(form_fields, file_fields, values, counts, pinned, scalar_ok)
        _group_reasons(skipped, form_fields, groups)
        extras = extra_fields(form_fields, file_fields, cells, src, tmp)
        ticks = tickable_choices(src, form_fields, tmp)
        hx = _as_hwpx(src, tmp)
        tables = table_shapes(hx, form_fields) if hx else {}
        skipped = [s for s in skipped if s["field_id"] not in ticks and s["field_id"] not in tables]
        out = {s["field_id"] for s in skipped}
        fillable = [i for i in values if i not in out] + [e["id"] for e in extras]  # 더한 칸은 kordoc이 한 곳으로 찾은 것만
        return {"fillable": fillable, "skipped": skipped, "rebuilt": rebuilt, "groups": groups, "extra_fields": extras,
                "tickable": sorted(ticks), "tables": tables}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def export_form(data: bytes, ext: str, form_fields: list[Mapping], file_fields: list[Mapping],
                values: Mapping[str, str]) -> tuple[bytes, dict]:
    """양식 파일에 값을 채운 HWPX 바이트와 보고서 {filled, skipped, rebuilt}."""
    tmp = Path(tempfile.mkdtemp(prefix="form_export_"))
    try:
        src, rebuilt = to_fillable(data, ext, tmp)
        keys = sorted({f.get("label", "") for f in form_fields if (values.get(f["id"]) or "").strip() and f.get("label")})
        fill_src, counts, pinned, groups, scalar_ok, _ = _prepare_fill(src, form_fields, file_fields, keys, tmp)
        fill, skipped = plan_fill(form_fields, file_fields, values, counts, pinned, scalar_ok)
        _group_reasons(skipped, form_fields, groups)
        out = tmp / "filled.hwpx"
        if fill:
            vj = tmp / "values.json"
            vj.write_text(json.dumps(fill, ensure_ascii=False), encoding="utf-8")
            _run(["fill", str(fill_src), "-j", str(vj), "-o", str(out), "--silent"])
        elif src.suffix == ".hwpx":
            shutil.copyfile(src, out)
        else:  # 채울 값이 없는 HWP: 서식 그대로 HWPX로만 바꾼다
            _run(["to-hwpx", str(src), "-o", str(out), "--silent"])
        if not out.is_file():
            raise UploadError("FILL_FAILED", "양식 파일을 채우지 못했습니다.")
        filled = sum(sum(1 for x in v if x) if isinstance(v, list) else 1 for v in fill.values())
        picks = {f["id"]: [o for o in split_choice(values.get(f["id"], "")) if o in f["options"]]
                 for f in form_fields if f.get("options") and f.get("kind") != "table" and (values.get(f["id"]) or "").strip()}
        if picks:
            ticked = tick_choices(out, picks)
            skipped = [s for s in skipped if s["field_id"] not in ticked]
            filled += len(ticked)
        wrote = fill_tables(out, form_fields, values)
        skipped = [s for s in skipped if s["field_id"] not in wrote]
        filled += sum(wrote.values())
        return out.read_bytes(), {"filled": filled, "skipped": skipped, "rebuilt": rebuilt}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
