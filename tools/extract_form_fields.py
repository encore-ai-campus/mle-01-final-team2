#!/usr/bin/env python3
"""내려받은 신청 양식(hwp·hwpx·pdf·docx)을 kordoc으로 읽고, 채울 항목(fields)을 양식 순서대로 뽑는다.
신청 문서 초안(FR-N20) 3단계. 로컬 전용, DB 접근 없음.

입력 : data/bizinfo/files/<폴더>/  (download_bizinfo_attachments.py --forms 결과, manifest.json 포함)
       data/bizinfo/parsed/<run>/attachments.jsonl  (attachment_id 잇기용)
출력 : data/bizinfo/extracted/forms/<폴더>/<파일>.md     kordoc 마크다운(다시 읽지 않도록 캐시, git 제외 폴더)
       data/bizinfo/forms/<run>/form_fields.jsonl         파일 한 줄씩: parts → fields
       data/bizinfo/forms/<run>/form_fields_summary.json

양식 한 파일 안에 서식이 여럿(신청서·사업계획서·동의서…) 들어 있는 경우가 많아 '서식 N' 표시로 나눈다(parts).
part마다 doc_type(APPLICATION·BUSINESS_PLAN·CONSENT·OTHER)을 붙이고, CONSENT는 항목을 뽑지 않는다(사용자가 직접 서명할 서류).

항목(field) 모양: {id, label, group, section, kind, required, options, unit, hint, columns, rows}
- kind=short     : 표 칸 한 줄 값(기업명, 대표자, 종업원 수…)
- kind=choice    : □ 보기 중 고르기(options)
- kind=narrative : 서술형(사업목적 및 내용, 제품특성, '1. 문제인식' 아래 ※ 작성 안내…). hint에 양식의 작성 안내
- kind=table     : 여러 행·열을 채우는 표(columns, rows)
규칙 기반 추정이므로 결과는 '후보'다. 서명·날짜·접수번호·제출서류 목록·선언문은 항목으로 만들지 않는다.

사용 예:
    python tools/extract_form_fields.py --files data/bizinfo/files/forms_trial
    python tools/extract_form_fields.py --files data/bizinfo/files/forms_trial --only 117153 --print
"""
from __future__ import annotations

import argparse
import collections
import html
import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

REPO = _HERE.parent
READABLE = {".hwp", ".hwpx", ".pdf", ".docx"}

# ---------------------------------------------------------------- 낱말 규칙
PART_MARK = re.compile(r"^\W{0,6}(?:서식|양식|별지|별첨)\s*(?:제)?\s*\d+(?:\s*-\s*\d+)?\s*(?:호)?(?:\s*서식)?\W*")
CONSENT_T = re.compile(r"동의서|확약서|확인서|서약서|의향서|위임장|각서|점검표|체크리스트")
PLAN_T = re.compile(r"계획서")
APP_T = re.compile(r"신청서|지원서|신청 서|참가 ?신청|참여 ?신청")
TITLE_HINT = re.compile(r"신청서|계획서|지원서|동의서|확약서|확인서|서약서|의향서|위임장|내역서|명세서|현황")
UNIT = re.compile(r"^\(?\s*(?:명|억원|백만원|천원|만원|원|천불|만불|달러|불|%|㎡|평|개|건|회|년|월|일|개월|시간|천원\)|단위\s*:.*)\s*\)?$")
# 값 자리 표시(항목 이름이 아님): '(우편번호)', '( )은행 ( )지점', '대지 : ㎡', 'Tel) H.P.)'
PLACEHOLDER = re.compile(r"^\([^()]*\)$|\(\s*\)|㎡|\S\)\s*\S+\)|^\S{1,6}\)$|☎")
TOC_LINE = re.compile(r"\s(?:\d{1,3}|[·.…]{3,}\s*\d{1,3})$")  # 목차 줄: 끝에 쪽 번호
ATTACH_MARK = re.compile(r"^\[?\s*(?:첨부|붙임|별첨|참고)\s*\d*\s*\]?$")
CHECK = re.compile(r"[□■☐☑◻]|\[\s*\]")
HINT = re.compile(r"^(?:※|\*|예\)|예시|\(.*기재.*\)|\(.*작성.*\)|-\s*\S+\s*:|ㅇ|○|◦)")
SKIP_LABEL = re.compile(r"^\(?\s*단위|접수번호|처리기한|담당자\s*확인|운영기관\s*확인|확인사항|기관\s*의견|심사|평가위원|^비\s*고$|^연\s*번$|^순\s*번$|^계$|^합\s*계")
DOC_ITEM = re.compile(r"서류|사본|증명|등본|초본|명부|확인서|동의서|등록증|계약서|재무제표|통장|신분증")
DOCS_LABEL = re.compile(r"제출\s*서류|구비\s*서류|첨부\s*서류|붙임\s*서류|신청인\s*제출서류")
DECL = re.compile(r"귀하|위와\s*같이|신청합니다|확인합니다|서약합니다|동의합니다|\(인\)|서명\s*또는\s*인|인\s*또는\s*서명|년\s+월\s+일|20\s+년|^\d{4}\s*년\s+월")
NARR_LABEL = re.compile(r"내용|계획|효과|목적|특성|경쟁력|문제|애로|필요성|전략|방안|소개|개요|현황\s*및|추진|실적|역량|차별|기대|활용|아이디어|비전|목표")
FIELD_LINE = re.compile(r"^\s*(?:[①-⑳㉑-㉟]|\d{1,2}[.)]|[가-하][.)]|[-·•ㅇ○◦])?\s*([^:：|]{2,24}?)\s*\\?\*?\s*[:：]\s*(.*)$")
HEADING = re.compile(r"^(?:#{1,4}\s*)?(?:■|□|▣|◆|●|○)?\s*((?:\d{1,2}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+|[가-하])\s*[.)]\s*\S.{0,40})$")
MD_HEAD = re.compile(r"^#{1,4}\s+(.+)$")
SENTENCE = re.compile(r"경우|이며|하여|하고|할\s*것|기재|요망|바랍니다|합니다|입니다|한다|된다|불가|이내|으로\s*함|[.。]$")
AFTER_AWARD = re.compile(r"변경|완료|결과\s*보고|정산|실적\s*보고|통보|확인증|협약|지급\s*신청|청구|중간\s*보고|사후")
BULLET_HEAD = re.compile(r"^(?:■|▣|◆|●)\s*(\S.{0,40})$")


def clean(cell: str) -> str:
    cell = re.sub(r"<!--.*?-->", " ", cell)
    cell = re.sub(r"<br\s*/?>", "\n", cell)
    cell = html.unescape(cell).replace("\\*", "*").replace("\\~", "~").replace("\\", "")
    return "\n".join(re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in cell.split("\n")).strip()


def squash(label: str) -> str:
    """세로로 늘어선 글자('소\\n재\\n지')·글자 사이 공백('대 표 자')을 붙인다."""
    one = label.replace("\n", " ").strip()
    parts = one.split(" ")
    if len(parts) >= 2 and all(len(p) == 1 for p in parts):
        return "".join(parts)
    return re.sub(r"\s+", " ", one)


def label_key(label: str) -> str:
    return re.sub(r"[\s*()\[\]·,.:：①-⑳㉑-㉟]", "", label)


def doc_type_of(title: str) -> str:
    if AFTER_AWARD.search(title):
        return "OTHER"  # 선정 뒤에 쓰는 서식(변경승인·완료보고·정산 등)은 신청 초안 대상이 아니다
    if CONSENT_T.search(title) and not APP_T.search(title) and not PLAN_T.search(title):
        return "CONSENT"
    if PLAN_T.search(title):
        return "BUSINESS_PLAN"
    if APP_T.search(title):
        return "APPLICATION"
    return "OTHER"


def cell_kind(c: str) -> str:
    """값 칸 종류: empty / check / unit / hint / text."""
    if not c or re.fullmatch(r"[\s()\-~.,/]*", c) or re.fullmatch(r"\(\s*우\s*:?\s*\)", c):
        return "empty"
    if CHECK.search(c):
        return "check"
    if UNIT.match(c):
        return "unit"
    if HINT.match(c) or c.startswith("예)") or "기재" in c[:20]:
        return "hint"
    return "text"


def is_label(c: str) -> bool:
    if not c or CHECK.search(c) or UNIT.match(c) or HINT.match(c) or DECL.search(c):
        return False
    s = squash(c)
    return 1 < len(s) <= 28 and not re.fullmatch(r"[\d\s.,\-~()]+", s)


def options_of(c: str) -> list[str]:
    opts = [re.sub(r"\s+", " ", o).strip(" ,/") for o in re.split(r"[□■☐☑◻]|\[\s*\]", c)[1:]]
    return [o for o in opts if o][:12]


# ---------------------------------------------------------------- 마크다운 → 블록
def blocks_of(md: str) -> list[tuple[str, object]]:
    """('line', str) / ('table', [[cell…]…]) 순서 목록. 표 구분줄(---)은 뺀다."""
    out: list[tuple[str, object]] = []
    rows: list[list[str]] = []
    for raw in md.splitlines():
        ln = raw.strip()
        if ln.startswith("|") and ln.endswith("|"):
            if re.fullmatch(r"\|[\s:\-|]+\|", ln):
                continue
            rows.append([clean(c) for c in ln[1:-1].split("|")])
            continue
        if rows:
            out.append(("table", rows))
            rows = []
        ln = clean(ln)
        if ln:
            out.append(("line", ln))
    if rows:
        out.append(("table", rows))
    return out


def split_parts(blocks: list[tuple[str, object]]) -> list[list[tuple[str, object]]]:
    """'서식 N'·'[별지 2]' 표시가 있는 줄(또는 표 첫 칸)에서 나눈다. 표시가 없으면 하나."""
    parts: list[list] = [[]]
    for b in blocks:
        head = b[1] if b[0] == "line" else (b[1][0][0] if b[1] and b[1][0] else "")
        if isinstance(head, str) and PART_MARK.match(head.replace("#", "").strip()) and parts[-1]:
            parts.append([])
        parts[-1].append(b)
    return [p for p in parts if p]


def title_of(part: list[tuple[str, object]]) -> str:
    for kind, v in part[:8]:
        cands = [v] if kind == "line" else [c for row in v[:2] for c in row]
        for c in cands:
            t = squash(MD_HEAD.sub(r"\1", c)) if isinstance(c, str) else ""
            t = PART_MARK.sub("", t).strip(" ※*【】〈〉<>[]")
            if 4 <= len(t) <= 80 and TITLE_HINT.search(t) and not DECL.search(t):
                return t
    return ""


# ---------------------------------------------------------------- 항목 뽑기
class Collector:
    def __init__(self) -> None:
        self.fields: list[dict] = []
        self.seen: set[tuple[str, str]] = set()
        self.docs: list[str] = []
        self.stopped = False  # 같은 서식 안에서 동의서 구역이 시작되면 True

    def add(self, label: str, kind: str, *, group: str = "", section: str = "", **extra) -> None:
        label = squash(label).strip(" :：")
        required = "*" in label
        label = label.replace("*", "").strip()
        if self.stopped or not label or SKIP_LABEL.search(label) or DECL.search(label) or PART_MARK.match(label) \
                or PLACEHOLDER.search(label) or UNIT.match(label) or label.count(")") > label.count("("):
            return
        key = (label_key(group), label_key(label))
        if key in self.seen:
            return
        self.seen.add(key)
        f = {"label": label, "kind": kind, "required": required}
        if group and label_key(group) != label_key(label):
            f["group"] = squash(group).replace("*", "")
        if section:
            f["section"] = section
        f.update({k: v for k, v in extra.items() if v})
        self.fields.append(f)

    def add_docs(self, text: str) -> None:
        for ln in re.split(r"\n|(?=\b\d{1,2}\.\s)", text):
            ln = re.sub(r"^\s*\d{1,2}\.\s*", "", ln).strip()
            if 2 < len(ln) < 80 and ln not in self.docs:
                self.docs.append(ln)


def grid_row(r: list[str]) -> bool:
    """앞의 칸 이름 1~2개 뒤로는 모두 빈칸(또는 단위)인 줄. 빈칸 사이에 칸 이름이 또 나오면 '이름-값' 표다."""
    k = 0
    while k < min(2, len(r)) and r[k] and is_label(r[k]):
        k += 1
    return all(cell_kind(c) in ("empty", "unit") for c in r[max(k, 1):])


def is_grid(rows: list[list[str]]) -> bool:
    """머리줄에 칸 이름이 3개 이상이고 본문 줄 대부분이 grid_row → 행·열을 채우는 표."""
    if len(rows) < 2:
        return False
    head = [c for c in rows[0] if c]
    if len(set(head)) < 3 or not all(is_label(c) for c in head):
        return False
    body = rows[1:]
    if any(r and r[0] == rows[0][0] for r in body):
        return False  # 머리줄 첫 칸이 아래로 이어지면(세로 병합된 묶음 이름) '이름-값' 표다
    return sum(grid_row(r) for r in body) / len(body) >= 0.6


def take_table(rows: list[list[str]], col: Collector, section: str) -> None:
    if not rows:
        return
    # 한 칸짜리 표(안내 상자·선언문)는 건너뛴다
    if max(len(r) for r in rows) == 1:
        return
    firsts = {r[0] for r in rows if r}
    if len(rows) >= 2 and len(firsts) == 1 and is_label(rows[0][0]) and all(len(r) > 2 for r in rows):
        group = squash(rows[0][0])
        inner = [r[1:] for r in rows]
        if is_grid(inner):
            header = list(dict.fromkeys(squash(c) for c in inner[0] if c))
            col.add(group, "table", section=section, columns=header[:12],
                    rows=list(dict.fromkeys(squash(r[0]) for r in inner[1:] if r and is_label(r[0])))[:20])
            return
    elif is_grid(rows):
        header = list(dict.fromkeys(squash(c) for c in rows[0] if c))
        row_labels = list(dict.fromkeys(squash(r[0]) for r in rows[1:] if r and is_label(r[0])))
        label = section or header[0]
        col.add(label, "table", section=section, columns=header[:12], rows=row_labels[:20])
        return
    for r in rows:
        if col.stopped:
            return
        filled = [c for c in r if c]
        if filled and len(set(filled)) == 1 and CONSENT_T.search(filled[0]) and len(filled[0]) < 40:
            col.stopped = True  # 신청서 안에 붙은 동의서 구역: 이 서식의 나머지는 뽑지 않는다
            return
        cells = r[:]
        # 같은 값이 가로로 이어진 칸(병합)은 하나로
        dedup = [c for i, c in enumerate(cells) if i == 0 or c != cells[i - 1] or not c]
        group = ""
        i = 0
        while i < len(dedup):
            c = dedup[i]
            if DOCS_LABEL.search(squash(c)):
                rest = " \n".join(x for x in dedup[i + 1:] if x)
                col.add_docs(rest)
                break
            if not is_label(c):
                i += 1
                continue
            nxt = dedup[i + 1] if i + 1 < len(dedup) else None
            if nxt is not None and is_label(nxt) and i == 0 and len(dedup) > 2:
                group = c  # 첫 칸이 묶음 이름(세로 병합)이고 그 다음이 항목 이름
                i += 1
                continue
            if nxt is None:
                i += 1
                continue
            nk = cell_kind(nxt)
            if nk == "check":
                col.add(c, "choice", group=group, section=section, options=options_of(nxt))
            elif nk == "hint":
                kind = "narrative" if (NARR_LABEL.search(c) or len(nxt) > 25) else "short"
                col.add(c, kind, group=group, section=section, hint=nxt[:200])
            elif nk in ("empty", "unit"):
                unit = ""
                for x in dedup[i + 1:i + 4]:  # 다음 항목 이름이 나오면 멈춘다. 옆 항목의 단위가 '사업자등록번호 (명)'처럼 붙었다(2026-12-28)
                    if cell_kind(x) != "empty":
                        unit = x if cell_kind(x) == "unit" else ""
                        break
                kind = "narrative" if NARR_LABEL.search(c) and len(squash(c)) >= 4 else "short"
                col.add(c, kind, group=group, section=section, unit=unit.strip("() "))
            elif nk == "text" and len(nxt) > 40:
                pass  # 설명 문장이 이미 채워진 칸
            i += 2 if nk != "text" else 1


def take_lines(lines: list[str], col: Collector, section: str) -> None:
    for ln in lines:
        if DECL.search(ln) or ln.startswith(("※", "주", "*")):
            continue
        m = FIELD_LINE.match(ln)
        if not m:
            continue
        label, rest = m.group(1).strip(), m.group(2).strip()
        if CHECK.search(label) or len(label) < 2 or label.count("(") != label.count(")") or SENTENCE.search(label):
            continue
        if CHECK.search(rest):
            col.add(label, "choice", section=section, options=options_of(rest))
        elif not rest or cell_kind(rest) in ("empty", "unit") or len(rest) < 25:
            col.add(label, "short", section=section)


def extract_part(part: list[tuple[str, object]], col: Collector) -> None:
    section = ""
    pending: list[str] = []          # 지금 제목 아래의 줄들
    had_table = False

    def flush():
        nonlocal pending, had_table
        guide = [ln for ln in pending if HINT.match(ln) or ln.startswith(("-", "•", "·"))]
        fields_in_lines = any(FIELD_LINE.match(ln) for ln in pending)
        if section and not had_table and not fields_in_lines and not DOC_ITEM.search(section) \
                and (guide or (not pending and NARR_LABEL.search(section))):
            hint = " / ".join(guide)[:300]
            col.add(section, "narrative", hint=hint)
        take_lines(pending, col, section)
        pending, had_table = [], False

    for kind, v in part:
        if kind == "line":
            txt = MD_HEAD.sub(r"\1", v).strip()
            if CONSENT_T.search(txt) and len(txt) < 40 and not APP_T.search(txt) and not FIELD_LINE.match(txt):
                flush()
                col.stopped = True
                continue
            if ATTACH_MARK.match(txt) or (HEADING.match(txt) and TOC_LINE.search(txt)):
                continue  # '[첨부1]' 표시, 쪽 번호가 붙은 목차 줄
            h = HEADING.match(v) or MD_HEAD.match(v) or BULLET_HEAD.match(v)
            if h and not PART_MARK.match(txt) and not TITLE_HINT.search(txt[-6:]) and not DECL.search(txt) \
                    and not FIELD_LINE.match(txt) and not SENTENCE.search(txt) and len(txt.split()) <= 8:
                flush()
                section = squash(re.sub(r"^(?:■|▣|◆|●|○)\s*", "", txt))[:40]
                continue
            pending.append(txt)
        else:
            had_table = True
            take_table(v, col, section)
    flush()


def extract_fields(md: str) -> dict:
    parts_out = []
    all_docs: list[str] = []
    for idx, part in enumerate(split_parts(blocks_of(md)), 1):
        title = title_of(part)
        dtype = doc_type_of(title)
        col = Collector()
        if dtype != "CONSENT":
            extract_part(part, col)
        for n, f in enumerate(col.fields, 1):
            f["id"] = f"p{idx}-f{n:02d}"
        all_docs += [d for d in col.docs if d not in all_docs]
        parts_out.append({"part": idx, "title": title, "doc_type": dtype, "fields": col.fields})
    # 제목도 항목도 없는 조각(머리말·빈 서식 표시)은 버린다
    parts_out = [p for p in parts_out if p["fields"] or p["title"]]
    return {"parts": parts_out, "required_docs": all_docs}


# ---------------------------------------------------------------- 파일 묶음 처리
def attachment_index(run: str) -> dict[tuple[str, str], dict]:
    p = REPO / "data" / "bizinfo" / "parsed" / run / "attachments.jsonl"
    idx = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            a = json.loads(line)
            if a.get("role") == "ATTACHMENT":
                idx[(a["notice_id"], str(a["file_sn"]))] = a
    return idx


def read_texts(files: list[Path], cache: Path, ocr: bool, batch: int = 20) -> dict[str, str]:
    import kordoc_extract as kx
    cache.mkdir(parents=True, exist_ok=True)
    out, todo = {}, []
    for f in files:
        c = cache / (f.name + ".md")
        if c.exists():
            out[f.name] = c.read_text(encoding="utf-8")
        else:
            todo.append(f)
    if todo and not kx.find_kordoc():
        sys.exit("kordoc이 없습니다: tools/kordoc 에서 npm ci 를 먼저 실행하세요")
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        res = kx.run_batch(chunk, ocr=ocr) or {}
        for f in chunk:
            r = res.get(f.name)
            if r and r.get("text", "").strip():
                (cache / (f.name + ".md")).write_text(r["text"], encoding="utf-8")
                out[f.name] = r["text"]
        print(f"  kordoc {min(i + batch, len(todo))}/{len(todo)}", flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--files", required=True, help="data/bizinfo/files/<폴더>")
    ap.add_argument("--run", help="parsed run(기본 data/bizinfo/raw/LATEST)")
    ap.add_argument("--ocr", action="store_true", help="스캔 PDF도 OCR로 읽는다(느림)")
    ap.add_argument("--only", action="append", default=[], help="저장 파일 이름에 이 문자열이 든 것만")
    ap.add_argument("--print", action="store_true", help="뽑은 항목을 화면에 보기 좋게 출력")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    fdir = Path(args.files)
    run = args.run or (REPO / "data" / "bizinfo" / "raw" / "LATEST").read_text(encoding="utf-8").strip()
    manifest = json.loads((fdir / "manifest.json").read_text(encoding="utf-8"))
    recs = [r for r in manifest["results"] if r.get("status") == "OK" and r.get("saved_as")]
    recs = [r for r in recs if Path(r["saved_as"]).suffix.lower() in READABLE]
    recs = [r for r in recs if (fdir / r["saved_as"]).is_file()]  # 마감 공고 양식은 매일 지운다(tools/prune_form_files.py)
    if args.only:
        recs = [r for r in recs if any(o in r["saved_as"] for o in args.only)]
    idx = attachment_index(run)
    texts = read_texts([fdir / r["saved_as"] for r in recs], REPO / "data" / "bizinfo" / "extracted" / "forms" / fdir.name, args.ocr)

    rows = []
    for r in recs:
        md = texts.get(r["saved_as"])
        a = idx.get((r["notice_id"], str(r["file_sn"])), {})
        row = {"notice_id": r["notice_id"], "attachment_id": a.get("attachment_id"), "file_name": r["file_name"],
               "saved_as": r["saved_as"]}
        if not md:
            row.update(status="NO_TEXT", parts=[], required_docs=[])
        else:
            row.update(status="OK", chars=len(md), **extract_fields(md))
        rows.append(row)
        if args.print:
            print(f"\n### {r['saved_as']}  ({row['status']})")
            for p in row["parts"]:
                print(f"  [{p['doc_type']}] {p['title'] or '(제목 없음)'} — 항목 {len(p['fields'])}")
                for f in p["fields"]:
                    extra = f.get("options") or f.get("columns") or f.get("unit") or (f.get("hint") or "")[:40]
                    where = "/".join(x for x in (f.get("section"), f.get("group")) if x)
                    print(f"     {f['id']} {f['kind']:9} {('*' if f['required'] else ' ')}{f['label']}"
                          f"{'  @' + where if where else ''}{'  ← ' + str(extra) if extra else ''}")
            if row["required_docs"]:
                print(f"  제출서류: {row['required_docs'][:6]}")

    if args.only:
        return
    out = REPO / "data" / "bizinfo" / "forms" / run
    out.mkdir(parents=True, exist_ok=True)
    with (out / "form_fields.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    draft_parts = [p for row in rows for p in row["parts"] if p["doc_type"] in ("APPLICATION", "BUSINESS_PLAN")]
    nfields = [len(p["fields"]) for p in draft_parts]
    kinds = collections.Counter(f["kind"] for p in draft_parts for f in p["fields"])
    usable = {row["notice_id"] for row in rows
              if any(p["doc_type"] in ("APPLICATION", "BUSINESS_PLAN") and len(p["fields"]) >= 3 for p in row["parts"])}
    summary = {
        "files_dir": str(fdir), "files": len(rows),
        "status": dict(collections.Counter(r["status"] for r in rows)),
        "parts_by_type": dict(collections.Counter(p["doc_type"] for r in rows for p in r["parts"])),
        "draft_parts": len(draft_parts),
        "draft_parts_with_3plus_fields": sum(n >= 3 for n in nfields),
        "fields_per_draft_part_median": sorted(nfields)[len(nfields) // 2] if nfields else 0,
        "field_kinds": dict(kinds.most_common()),
        "notices_with_usable_form": len(usable),
    }
    (out / "form_fields_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"→ {(out / 'form_fields.jsonl').relative_to(REPO)}")


if __name__ == "__main__":
    main()
