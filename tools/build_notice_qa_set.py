"""공고 내용 질의 평가셋(notice_qa v1) 만들기: 공고 고르기 → 모델 초안(질문·답·근거 청크) → 자동 검사 → 사람 검수 시트 → 검수 반영.

검색 평가셋(공고 찾기 질문)과 달리, 공고 하나를 정해 두고 그 내용을 묻는다("이 공고에 질문하기"·챗봇 내용 질문과 같은 쓰임).
- 공고마다 답 있는 질문 3개 + 답 없는 질문 1개(공고 청크에 없는 내용, 거절해야 정답).
- 초안은 모델이 만든 은 라벨이다. 사람이 검수(통과·수정·삭제)한 것만 금 라벨로 쓴다.
- 근거는 공고 청크 ID로 적고, 모델이 옮긴 인용문이 그 청크 원문에 실제로 있는지 자동으로 검사한다.
- 원천 데이터(data/cleaned)와 DB는 읽기만 한다.

실행(초안은 OpenAI 호출, 키는 .env의 OPENAI_API_KEY):
  uv run python tools/build_notice_qa_set.py select
  EVAL_LLM_EFFORT=medium MODELS_CONFIG=config/models.eval.yaml \\
    uv run python tools/build_notice_qa_set.py draft
  (v1 초안 160문항은 2026-11-30에 Claude Opus 5.5로 만들었다. 기록은 draft_log.jsonl·draft_stats.json)
  uv run --with openpyxl python tools/build_notice_qa_set.py sheet --xlsx <검수 엑셀 경로>
  uv run --with openpyxl python tools/build_notice_qa_set.py merge --xlsx <채운 엑셀 경로>
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CLEANED = ROOT / "data" / "cleaned" / "20261129"
OUT = ROOT / "data" / "eval" / "notice_qa" / "v1"
SEED = 20261130
PICK = {"KSTARTUP": 15, "BIZINFO_ATT": 13, "BIZINFO_API": 12}  # 출처·첨부 유무로 층화
MAX_CHUNKS, MAX_CHARS = 40, 20000  # 모델 입력 상한(이보다 큰 공고는 고르지 않는다: 한계로 기록)
QTYPES = ["지원내용·금액", "신청자격", "제외대상", "신청방법·서류", "일정·기간", "평가·선정", "문의처", "기타"]
VERDICTS = ["통과", "수정", "삭제"]

SYSTEM = """너는 정부 지원사업 공고 질의응답 시스템의 평가 데이터를 만드는 사람이다.
주어진 공고 청크만 보고 실제 사용자가 이 공고 화면에서 물을 법한 질문과 정답 초안을 만든다.

규칙
- 답 있는 질문 3개: 서로 다른 유형으로. 답은 반드시 청크에 적힌 내용만으로 1~3문장. 청크에 없는 사실·추측·일반 상식을 넣지 않는다.
- 질문 말투는 사용자처럼 짧고 자연스럽게(예: "지원금 최대 얼마까지 나와?", "법인 아니어도 신청돼?"). 공고 문장을 그대로 베끼지 않는다.
- 근거: 답을 뒷받침하는 청크 id(c1, c2…)를 모두 적고, 그중 핵심 한 곳을 청크 원문에서 글자 그대로 30~150자 옮겨 quote에 적는다. 고치거나 줄이지 않는다.
- 답 없는 질문 1개: 이런 공고에서 물을 만하지만 주어진 청크 어디에도 답이 없는 질문. answer에는 왜 답이 없는지 한 문장, evidence는 빈 목록, quote는 빈 문자열.
  접수 기간·마감일·주관 기관명·공고 링크는 청크 밖 공고 기본 정보에 따로 있으므로 답 없는 질문으로 쓰지 않는다.
- 날짜·금액·숫자는 청크 표기를 그대로 쓴다.
JSON만 출력한다."""


class DraftItem(BaseModel):
    kind: Literal["answerable", "unanswerable"]
    qtype: str = Field(description="유형: " + " / ".join(QTYPES))
    question: str
    answer: str
    evidence: list[str] = Field(default_factory=list, description="근거 청크 id(c1…)")
    quote: str = ""


class DraftOut(BaseModel):
    items: list[DraftItem]


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.open(encoding="utf-8") if l.strip()]


def _write_jsonl(p: Path, rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def load_chunks() -> dict[str, list[dict]]:
    by = defaultdict(list)
    for c in _jsonl(CLEANED / "chunks.jsonl"):
        by[c["notice_id"]].append(c)
    return by


# ---------- 1. 공고 고르기 ----------

def cmd_select(a) -> int:
    notices = {n["notice_id"]: n for n in _jsonl(CLEANED / "notices.jsonl")}
    chunks = load_chunks()
    pools: dict[str, list[str]] = defaultdict(list)
    skipped = Counter()
    for nid, n in sorted(notices.items()):
        cs = chunks.get(nid, [])
        if not n.get("is_open") or not cs:
            continue
        if len(cs) > MAX_CHUNKS or sum(len(c["text"]) for c in cs) > MAX_CHARS:
            skipped["too_large"] += 1
            continue
        if len(cs) < 3:
            skipped["too_small"] += 1
            continue
        if n["source_system"] == "KSTARTUP":
            pools["KSTARTUP"].append(nid)
        else:
            has_att = any(c["origin"].startswith("ATTACHMENT") for c in cs)
            pools["BIZINFO_ATT" if has_att else "BIZINFO_API"].append(nid)
    rng = random.Random(SEED)
    picked = []
    for stratum, k in PICK.items():
        pool = pools[stratum]
        rng.shuffle(pool)
        picked += [{"notice_id": nid, "stratum": stratum, "title": notices[nid]["title"], "detail_url": notices[nid].get("detail_url"),
                    "chunks": len(chunks[nid])} for nid in pool[:k]]
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"made_at": date.today().isoformat(), "source": str(CLEANED.relative_to(ROOT)), "seed": SEED, "strata": PICK,
            "pool_sizes": {k: len(v) for k, v in pools.items()}, "skipped": dict(skipped),
            "filter": f"모집 중, 청크 3~{MAX_CHUNKS}개, 청크 글자 합 {MAX_CHARS} 이하", "notices": picked}
    (OUT / "notices.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("pool_sizes", "skipped")}, ensure_ascii=False), "선택", len(picked))
    return 0


# ---------- 2. 모델 초안 ----------

def _prompt(n: dict, cs: list[dict]) -> tuple[str, dict[str, str]]:
    ids = {f"c{i}": c["chunk_id"] for i, c in enumerate(cs, 1)}
    src = [{"id": f"c{i}", "구역": c["section"].split("@")[0], "원문": c["text"]} for i, c in enumerate(cs, 1)]
    user = f"공고명: {n['title']}\n<chunks>{json.dumps(src, ensure_ascii=False)}</chunks>\n답 있는 질문 3개와 답 없는 질문 1개를 만들어라."
    return user, ids


def check_item(it: dict, texts: dict[str, str]) -> list[str]:
    """자동 검사: 근거 id가 이 공고 청크인지, 인용문이 원문에 글자 그대로 있는지, 답 없는 질문에 근거가 비었는지."""
    probs = []
    if it["kind"] == "answerable":
        if not it["chunk_ids"]:
            probs.append("근거 없음")
        if not it["quote"]:
            probs.append("인용 없음")
        elif not any(_norm(it["quote"]) in _norm(texts[c]) for c in it["chunk_ids"] if c in texts):
            probs.append("인용이 근거 원문에 없음")
    elif it["chunk_ids"] or it["quote"]:
        probs.append("답 없는 질문에 근거가 있음")
    if it["qtype"] not in QTYPES:
        probs.append("유형 밖")
    return probs


async def _draft_one(router, n: dict, cs: list[dict], sem) -> dict:
    user, ids = _prompt(n, cs)
    async with sem:
        try:
            c = await router.generate("extract", [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}], schema=DraftOut)
        except Exception as e:  # noqa: BLE001 - 한 공고 실패가 전체를 멈추지 않게
            return {"notice_id": n["notice_id"], "error": f"{type(e).__name__}: {e}"[:300], "items": [], "usage": {}}
    texts = {x["chunk_id"]: x["text"] for x in cs}
    items = []
    for it in c.parsed.items:
        d = it.model_dump()
        bad_ids = [e for e in d["evidence"] if e not in ids]
        d["chunk_ids"] = [ids[e] for e in d["evidence"] if e in ids]
        d["check"] = check_item(d, texts) + (["없는 청크 id"] if bad_ids else [])
        items.append(d)
    return {"notice_id": n["notice_id"], "model": c.model, "usage": c.usage or {}, "items": items}


async def _draft(a) -> int:
    from agent.llm.router import load_router

    meta = json.loads((OUT / "notices.json").read_text(encoding="utf-8"))
    chunks = load_chunks()
    router = load_router()
    if not router.chain("extract"):
        print("extract 역할에 쓸 모델이 없다(MODELS_CONFIG=config/models.eval.yaml·OPENAI_API_KEY 확인)")
        return 1
    todo = meta["notices"][: a.limit] if a.limit else meta["notices"]
    sem = asyncio.Semaphore(a.workers)
    res = await asyncio.gather(*[_draft_one(router, n, chunks[n["notice_id"]], sem) for n in todo])
    _write_jsonl(OUT / "draft_log.jsonl", res)
    rows, qn = [], 0
    for n, r in zip(todo, res):
        for it in r["items"]:
            qn += 1
            rows.append({"qid": f"Q{qn:03d}", "notice_id": n["notice_id"], "stratum": n["stratum"], "kind": it["kind"], "qtype": it["qtype"],
                         "question": it["question"], "answer": it["answer"], "chunk_ids": it["chunk_ids"], "quote": it["quote"],
                         "auto_check": it["check"], "label_source": "model_draft"})
    _write_jsonl(OUT / "questions_draft.jsonl", rows)
    tin = sum(r["usage"].get("prompt_tokens", 0) for r in res)
    tout = sum(r["usage"].get("completion_tokens", 0) for r in res)
    stats = {"made_at": date.today().isoformat(), "model": next((r.get("model") for r in res if r.get("model")), None),
             "notices": len(todo), "failed": [r["notice_id"] for r in res if r.get("error")], "questions": len(rows),
             "by_kind": dict(Counter(r["kind"] for r in rows)), "by_qtype": dict(Counter(r["qtype"] for r in rows)),
             "auto_check_flagged": sum(1 for r in rows if r["auto_check"]),
             "auto_check_reasons": dict(Counter(p for r in rows for p in r["auto_check"])),
             "prompt_tokens": tin, "completion_tokens": tout,
             "cost_usd": round(tin / 1e6 * a.price_in + tout / 1e6 * a.price_out, 4) if a.price_in is not None else None}
    (OUT / "draft_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_draft(a) -> int:
    return asyncio.run(_draft(a))


# ---------- 3. 사람 검수 시트 ----------

SHEET_COLS = ["qid", "공고명", "출처", "구분", "유형", "질문", "답 초안", "근거 원문(인용)", "근거 청크", "자동 검사", "공고 데이터",
              "판정", "수정 내용", "메모", "원문 사이트(참고)"]
ORIGIN_KO = {"API": "API", "ATTACHMENT": "첨부", "ATTACHMENT_OCR": "첨부(OCR)"}


def _notice_meta() -> list[dict]:
    return json.loads((OUT / "notices.json").read_text(encoding="utf-8"))["notices"]


def _sheet_rows() -> list[dict]:
    meta = {n["notice_id"]: n for n in _notice_meta()}
    out = []
    for r in _jsonl(OUT / "questions_draft.jsonl"):
        n = meta[r["notice_id"]]
        out.append({"qid": r["qid"], "notice_id": r["notice_id"], "공고명": n["title"],
                    "출처": "K-Startup" if r["stratum"] == "KSTARTUP" else "기업마당",
                    "구분": "답 있음" if r["kind"] == "answerable" else "답 없음", "유형": r["qtype"], "질문": r["question"],
                    "답 초안": r["answer"], "근거 원문(인용)": r["quote"], "근거 청크": ", ".join(r["chunk_ids"]),
                    "자동 검사": ", ".join(r["auto_check"]), "공고 데이터": "", "판정": "", "수정 내용": "", "메모": "",
                    "원문 사이트(참고)": n.get("detail_url") or ""})
    return out


def cmd_sheet(a) -> int:
    rows = _sheet_rows()
    with (OUT / "review_sheet.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SHEET_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    if a.xlsx:
        write_xlsx(rows, Path(a.xlsx))
    print(f"검수 시트 {len(rows)}행", a.xlsx or "")
    return 0


def write_xlsx(rows: list[dict], path: Path) -> None:
    """검수 엑셀: 안내 · 검수(노란 칸만 입력) · 공고 데이터(에이전트가 보는 청크 전부, 판정 기준)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.hyperlink import Hyperlink

    F = "맑은 고딕"
    font, bold = Font(name=F, size=10), Font(name=F, size=10, bold=True)
    head_font = Font(name=F, size=10, bold=True, color="FFFFFF")
    link_font = Font(name=F, size=10, color="0563C1", underline="single")
    head_fill = PatternFill("solid", fgColor="1F3864")
    input_fill = PatternFill("solid", fgColor="FFF2CC")
    neg_fill = PatternFill("solid", fgColor="F2F2F2")
    notice_fill = PatternFill("solid", fgColor="DDEBF7")
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def header(ws, cols: list[str], widths: dict[str, int]) -> None:
        for j, col in enumerate(cols, 1):
            c = ws.cell(1, j, col)
            c.font, c.fill, c.border, c.alignment = head_font, head_fill, border, center
            ws.column_dimensions[c.column_letter].width = widths[col]

    wb = Workbook()
    g = wb.active
    g.title = "안내"
    ws = wb.create_sheet("검수")
    ds = wb.create_sheet("공고 데이터")

    # 공고 데이터: 공고마다 머리 줄 + 청크 줄. 청크 번호(c1…)는 모델에 보여 준 순서와 같다.
    chunks = load_chunks()
    dcols = ["공고", "번호", "종류", "구역", "내용(에이전트가 보는 데이터)"]
    header(ds, dcols, {"공고": 30, "번호": 6, "종류": 9, "구역": 18, "내용(에이전트가 보는 데이터)": 110})
    anchor, short = {}, {}
    i = 2
    for k, n in enumerate(_notice_meta(), 1):
        nid = n["notice_id"]
        anchor[nid] = i
        c = ds.cell(i, 1, f"N{k:02d}  {n['title']}")
        c.font, c.fill = Font(name=F, size=11, bold=True), notice_fill
        for j in range(2, len(dcols) + 1):
            ds.cell(i, j).fill = notice_fill
        ds.merge_cells(start_row=i, start_column=1, end_row=i, end_column=len(dcols))
        i += 1
        for m, ch in enumerate(chunks[nid], 1):
            short[ch["chunk_id"]] = f"c{m}"
            vals = [f"N{k:02d}", f"c{m}", ORIGIN_KO.get(ch["origin"], ch["origin"]), ch["section"].split("@")[0], ch["text"]]
            for j, v in enumerate(vals, 1):
                cc = ds.cell(i, j, v)
                cc.font, cc.alignment, cc.border = font, wrap, border
            i += 1
    ds.freeze_panes = "B2"

    # 검수
    n_rows = len(rows)
    widths = {"qid": 7, "공고명": 26, "출처": 9, "구분": 8, "유형": 11, "질문": 28, "답 초안": 40, "근거 원문(인용)": 36,
              "근거 청크": 9, "자동 검사": 10, "공고 데이터": 10, "판정": 8, "수정 내용": 28, "메모": 22, "원문 사이트(참고)": 11,
              "사전 의견": 30, "제안 답": 40}
    header(ws, SHEET_COLS, widths)
    for r_i, r in enumerate(rows, 2):
        for j, col in enumerate(SHEET_COLS, 1):
            v = r[col]
            if col == "근거 청크":
                v = ", ".join(short.get(x.strip(), x) for x in v.split(",") if x.strip())
            c = ws.cell(r_i, j, v)
            c.font, c.alignment, c.border = font, wrap, border
            if col in ("판정", "수정 내용", "메모"):
                c.fill = input_fill
            elif r["구분"] == "답 없음":
                c.fill = neg_fill
            if col == "공고 데이터":
                c.value, c.font = "데이터 보기", link_font
                c.hyperlink = Hyperlink(ref=c.coordinate, location=f"'공고 데이터'!A{anchor[r['notice_id']]}")
            if col == "원문 사이트(참고)" and r[col]:
                c.value, c.hyperlink, c.font = "원문 열기", r[col], link_font
    k_col = ws.cell(1, SHEET_COLS.index("판정") + 1).column_letter
    dv = DataValidation(type="list", formula1='"' + ",".join(VERDICTS) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"{k_col}2:{k_col}{n_rows + 1}")
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{ws.cell(1, len(SHEET_COLS)).column_letter}{n_rows + 1}"

    guide = [
        ("공고 내용 질의 평가셋 v1 검수", None),
        ("", None),
        ("무엇을 하나", "공고 하나를 정해 두고 그 내용을 묻는 질문입니다. 모델이 만든 질문·답·근거 초안이 맞는지 확인해 주세요."),
        ("어디에 적나", "'검수' 시트의 노란 칸(판정·수정 내용·메모)만 채우면 됩니다. 다른 칸은 바꾸지 마세요."),
        ("기준 데이터", "판정은 '공고 데이터' 시트 기준입니다. 에이전트가 볼 수 있는 데이터(API 글 + 기업마당 첨부 추출 글)가 전부 들어 있습니다. "
                   "각 행의 '데이터 보기'를 누르면 그 공고로 이동하고, '근거 청크'의 c1·c2… 가 그 시트의 번호입니다."),
        ("원문 사이트", "참고용입니다. 원문 사이트에만 있고 '공고 데이터'에 없는 내용은 정답으로 치지 않습니다."),
        ("", None),
        ("판정 기준", None),
        ("통과", "질문이 자연스럽고, 답이 공고 데이터와 맞고, 공고 데이터만으로 답이 나온다. 답 없음 질문은 공고 데이터에 정말 답이 없으면 통과."),
        ("수정", "고치면 쓸 수 있다. 고친 질문이나 답을 '수정 내용'에 적어 주세요. 예: 답: 최대 5천만 원"),
        ("삭제", "질문이 이상하거나, 답이 틀렸는데 고치기 어렵거나, 사용자가 묻지 않을 질문"),
        ("", None),
        ("답 없음 질문", "회색 줄입니다. 공고 데이터에 답이 있으면 수정(답을 적기) 또는 삭제. "
                    "공고 데이터엔 없고 원문 사이트에만 있으면 통과로 두고 메모에 '원문에는 있음'이라고 적어 주세요."),
        ("자동 검사", "비어 있으면 형식 검사(근거 청크가 이 공고 것인지, 인용문이 데이터에 글자 그대로 있는지)를 통과한 것입니다."),
        ("", None),
        ("진행률", f'=COUNTA(검수!{k_col}2:{k_col}{n_rows + 1})&" / {n_rows}"'),
    ]
    for r_i, (k, v) in enumerate(guide, 1):
        g.cell(r_i, 1, k).font = bold
        if v is not None:
            c = g.cell(r_i, 2, v)
            c.font, c.alignment = font, wrap
    g["A1"].font = Font(name=F, size=14, bold=True)
    g.column_dimensions["A"].width = 16
    g.column_dimensions["B"].width = 110
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


# ---------- 4. 검수 반영 ----------

def cmd_merge(a) -> int:
    """채운 엑셀의 판정·수정 내용·메모를 review_sheet.csv에 옮기고, 통과·수정 행을 questions.jsonl(금 라벨)로 만든다."""
    from openpyxl import load_workbook

    ws = load_workbook(a.xlsx, data_only=True)["검수"]
    head = [c.value for c in ws[1]]
    got = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = dict(zip(head, row))
        if d.get("qid"):
            got[d["qid"]] = {k: ("" if d.get(k) is None else str(d[k]).strip()) for k in ("판정", "수정 내용", "메모")}
    rows = _sheet_rows()
    for r in rows:
        r.update(got.get(r["qid"], {}))
    bad = [r["qid"] for r in rows if r["판정"] and r["판정"] not in VERDICTS]
    if bad:
        print("판정 값이 이상한 행:", bad)
        return 1
    with (OUT / "review_sheet.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SHEET_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    verdict ={r["qid"]: r for r in rows}
    gold = []
    for q in _jsonl(OUT / "questions_draft.jsonl"):
        v = verdict[q["qid"]]
        if v["판정"] in ("통과", "수정"):
            final = v["수정 내용"] if v["판정"] == "수정" and v["수정 내용"] else q["answer"]
            gold.append({**q, "label_source": "human_reviewed", "verdict": v["판정"], "fix": v["수정 내용"], "memo": v["메모"],
                         "answer_final": final})
    _write_jsonl(OUT / "questions.jsonl", gold)
    c = Counter(r["판정"] or "미검수" for r in rows)
    print(json.dumps({"rows": len(rows), "verdicts": dict(c), "gold": len(gold),
                      "need_fix_text": [r["qid"] for r in rows if r["판정"] == "수정" and not r["수정 내용"]]}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("select")
    d = sub.add_parser("draft")
    d.add_argument("--workers", type=int, default=4)
    d.add_argument("--limit", type=int, default=None)
    d.add_argument("--price-in", type=float, default=None, help="입력 1M 토큰당 달러")
    d.add_argument("--price-out", type=float, default=None, help="출력 1M 토큰당 달러")
    s = sub.add_parser("sheet")
    s.add_argument("--xlsx", default=None)
    m = sub.add_parser("merge")
    m.add_argument("--xlsx", required=True)
    a = ap.parse_args(argv)
    return {"select": cmd_select, "draft": cmd_draft, "sheet": cmd_sheet, "merge": cmd_merge}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
