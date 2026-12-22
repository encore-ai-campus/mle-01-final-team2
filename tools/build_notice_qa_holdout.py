"""공고 질의 확인용(홀드아웃) 자격·제외 문항 만들기(2026-12-14).

notice_qa v1(160문항)은 프롬프트·그래프 근거·덧붙임 규칙을 고칠 때 실패를 찾는 데 계속 썼다. 같은 문항으로 효과를 재면
과적합을 가를 수 없어서, v1에 없던 공고로 자격·제외 질문만 따로 만든다. 규칙을 고치는 데는 쓰지 않는다(확인 전용).

- 공고: data/cleaned/20261129에서 v1 공고 40개를 뺀 모집 중 공고. v1과 같은 크기 조건·같은 층(K-Startup·기업마당 첨부 있음·없음)으로,
  자격·제외 구역 청크가 있는 공고만, 다른 시드로 고른다. 그래프 조건 유무로는 고르지 않는다(실제 분포 그대로).
- 초안: v1 초안 규칙(build_notice_qa_set.SYSTEM)의 답 쓰는 법을 그대로 두고 질문 유형만 신청자격·제외대상으로 좁힌다.
  답 있는 질문 2개(본인 상황을 말하고 되는지 묻는 질문 1개 + 자격·제외를 묻는 질문 1개). 답 없는 질문은 만들지 않는다.
- 자동 검사(근거 청크·인용문 글자 그대로)는 v1과 같고, 통과한 것만 쓴다. 사람 검수 전이라 은 라벨이다(label_source=model_draft).
- 초안 모델은 extract 역할(config/models.eval.yaml: gpt-6-luna)이다. 답변·채점 모델과 같은 계열이라 그 점을 결과에 함께 적는다.

실행:
  uv run python tools/build_notice_qa_holdout.py select
  MODELS_CONFIG=config/models.eval.yaml uv run python tools/build_notice_qa_holdout.py draft
  → data/eval/notice_qa/holdout_v1/questions.jsonl (eval_notice_qa.py run --gold 로 쓴다)
  uv run --with openpyxl python tools/build_notice_qa_holdout.py sheet --xlsx <검수 엑셀 경로>
  uv run --with openpyxl python tools/build_notice_qa_holdout.py merge --xlsx <채운 엑셀 경로>
  검수표에는 모델이 원문과 대조한 사전 의견(review_hints.jsonl)이 붙는다. 판정은 사람이 한다. 40문항을 다 채워야 반영된다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from collections import Counter, defaultdict
from copy import copy
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import build_notice_qa_set as B

OUT = ROOT / "data" / "eval" / "notice_qa" / "holdout_v1"
SEED = 20261214
PICK = {"KSTARTUP": 8, "BIZINFO_ATT": 7, "BIZINFO_API": 5}
QTYPES = ("신청자격", "제외대상")
ELIG_SECTIONS = ("eligibility_api", "att_eligibility", "att_exclusion")  # 자격·제외 구역

SYSTEM = B.SYSTEM.replace(
    "- 답 있는 질문 3개: 서로 다른 유형으로.",
    "- 답 있는 질문 2개: 유형은 신청자격 또는 제외대상만. 하나는 사용자가 자기 상황을 말하고 신청이 되는지 묻는 질문"
    "(예: \"창업 5년 됐는데 신청돼?\"), 하나는 신청 자격이나 제외 대상을 묻는 질문.",
).replace(
    "- 답 없는 질문 1개: 이런 공고에서 물을 만하지만 주어진 청크 어디에도 답이 없는 질문. answer에는 왜 답이 없는지 한 문장, evidence는 빈 목록, quote는 빈 문자열.\n"
    "  접수 기간·마감일·주관 기관명·공고 링크는 청크 밖 공고 기본 정보에 따로 있으므로 답 없는 질문으로 쓰지 않는다.\n",
    "- 답 없는 질문은 만들지 않는다.\n",
)
assert "답 있는 질문 2개" in SYSTEM and "답 없는 질문은 만들지 않는다" in SYSTEM  # v1 문구가 바뀌면 여기서 멈춘다


def cmd_select(a) -> int:
    v1 = {n["notice_id"] for n in json.loads((B.OUT / "notices.json").read_text(encoding="utf-8"))["notices"]}
    notices = {n["notice_id"]: n for n in B._jsonl(B.CLEANED / "notices.jsonl")}
    chunks = B.load_chunks()
    pools: dict[str, list[str]] = defaultdict(list)
    skipped = Counter()
    for nid, n in sorted(notices.items()):
        cs = chunks.get(nid, [])
        if nid in v1:
            skipped["in_v1"] += 1
            continue
        if not n.get("is_open") or not cs:
            continue
        if not 3 <= len(cs) <= B.MAX_CHUNKS or sum(len(c["text"]) for c in cs) > B.MAX_CHARS:
            skipped["size"] += 1
            continue
        if not any(c["section"].split("@")[0] in ELIG_SECTIONS for c in cs):
            skipped["no_eligibility_chunk"] += 1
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
        picked += [{"notice_id": nid, "stratum": stratum, "title": notices[nid]["title"], "chunks": len(chunks[nid])} for nid in pool[:k]]
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"made_at": date.today().isoformat(), "source": str(B.CLEANED.relative_to(ROOT)), "seed": SEED, "strata": PICK,
            "excluded": "notice_qa v1 공고 40개", "pool_sizes": {k: len(v) for k, v in pools.items()}, "skipped": dict(skipped),
            "filter": f"모집 중, 청크 3~{B.MAX_CHUNKS}개, 글자 합 {B.MAX_CHARS} 이하, 자격·제외 구역 청크 있음", "notices": picked}
    (OUT / "notices.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("pool_sizes", "skipped")}, ensure_ascii=False), "선택", len(picked))
    return 0


async def _draft(a) -> int:
    from agent.llm.router import load_router

    router = load_router()
    meta = json.loads((OUT / "notices.json").read_text(encoding="utf-8"))
    chunks = B.load_chunks()
    sem = asyncio.Semaphore(a.workers)
    orig = B.SYSTEM
    B.SYSTEM = SYSTEM  # 초안 함수(B._draft_one)를 그대로 쓰고 시스템 프롬프트만 바꾼다
    try:
        res = await asyncio.gather(*[B._draft_one(router, n, chunks[n["notice_id"]], sem) for n in meta["notices"]])
    finally:
        B.SYSTEM = orig
    rows, dropped = [], Counter()
    by = {n["notice_id"]: n for n in meta["notices"]}
    for r in res:
        if r.get("error"):
            dropped["draft_error"] += 1
            continue
        for it in r["items"]:
            if it["kind"] != "answerable" or it["qtype"] not in QTYPES:
                dropped["not_eligibility"] += 1
                continue
            if it["check"]:
                dropped["auto_check:" + it["check"][0]] += 1
                continue
            rows.append({"qid": f"H{len(rows) + 1:03d}", "notice_id": r["notice_id"], "stratum": by[r["notice_id"]]["stratum"],
                         "kind": "answerable", "qtype": it["qtype"], "question": it["question"], "answer": it["answer"],
                         "answer_final": it["answer"], "chunk_ids": it["chunk_ids"], "quote": it["quote"],
                         "auto_check": [], "label_source": "model_draft"})
    B._write_jsonl(OUT / "questions.jsonl", rows)
    usage = Counter()
    for r in res:
        usage.update({k: v for k, v in (r.get("usage") or {}).items() if isinstance(v, int)})
    stats = {"made_at": date.today().isoformat(), "model": next((r.get("model") for r in res if r.get("model")), None),
             "questions": len(rows), "qtypes": dict(Counter(x["qtype"] for x in rows)), "dropped": dict(dropped), "usage": dict(usage)}
    (OUT / "draft_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))
    return 0


# ---------- 사람 검수(엑셀 만들기·반영은 v1 도구를 그대로 쓴다) ----------

HINT_COLS = ["사전 의견", "제안 답"]


def _use_holdout() -> None:
    """v1 도구가 holdout 폴더를 보게 하고, 판정 칸 앞에 사전 의견·제안 답 열을 넣는다."""
    B.OUT = OUT
    if HINT_COLS[0] not in B.SHEET_COLS:
        i = B.SHEET_COLS.index("판정")
        B.SHEET_COLS = B.SHEET_COLS[:i] + HINT_COLS + B.SHEET_COLS[i:]
    draft = OUT / "questions_draft.jsonl"
    if not draft.exists():  # 검수 전 초안을 남겨 둔다(merge가 questions.jsonl을 덮어쓴다)
        draft.write_bytes((OUT / "questions.jsonl").read_bytes())


def _hinted_rows(rows: list[dict]) -> list[dict]:
    p = OUT / "review_hints.jsonl"
    hints = {h["qid"]: h for h in B._jsonl(p)} if p.exists() else {}
    for r in rows:
        h = hints.get(r["qid"], {})
        r["사전 의견"] = f"[{h['hint']}] {h['reason']}" if h else ""
        r["제안 답"] = h.get("suggested_answer", "")
    return rows


def cmd_sheet(a) -> int:
    from openpyxl import load_workbook

    _use_holdout()
    path = Path(a.xlsx)
    if path.exists():
        print("이미 있는 파일은 덮어쓰지 않는다(채운 검수표 보호):", path)
        return 1
    rows = _hinted_rows(B._sheet_rows())
    B.write_xlsx(rows, path)
    wb = load_workbook(path)
    g = wb["안내"]
    g["A1"] = "공고 내용 질의 확인용 문항(holdout_v1) 검수"
    for row in g.iter_rows(min_col=1, max_col=2):
        if row[0].value == "수정":
            row[1].value = ("고치면 쓸 수 있다. '제안 답'이 괜찮으면 '수정'만 고르고 '수정 내용'은 비워 두세요(제안 답이 들어갑니다). "
                            "다르게 고치려면 '수정 내용'에 최종 답 문장만 적어 주세요('답:' 같은 머리말 없이).")
    n = g.max_row + 2
    g.cell(n, 1, "사전 의견").font = copy(g["A3"].font)
    c = g.cell(n, 2, "모델(Claude)이 원문 데이터와 대조해 미리 적은 의견입니다. 틀릴 수 있으니 근거 원문을 직접 보고 판정해 주세요.")
    c.font, c.alignment = copy(g["B3"].font), copy(g["B3"].alignment)
    wb.save(path)
    print(f"검수 시트 {len(rows)}행", path)
    return 0


def cmd_merge(a) -> int:
    from openpyxl import load_workbook

    _use_holdout()
    base = _hinted_rows(B._sheet_rows())
    wb = load_workbook(a.xlsx)
    ws = wb["검수"]
    col = {c.value: c.column for c in ws[1]}
    got = {ws.cell(i, col["qid"]).value: i for i in range(2, ws.max_row + 1)}
    empty = [r["qid"] for r in base if r["qid"] not in got or not ws.cell(got[r["qid"]], col["판정"]).value]
    if empty:  # 판정이 빈 문항은 questions.jsonl에서 빠지므로 다 채운 뒤에만 반영한다
        print(f"아직 판정하지 않은 문항 {len(empty)}개, 반영하지 않음:", empty)
        return 1
    fixes = {}
    for r in base:
        i = got[r["qid"]]
        if str(ws.cell(i, col["판정"]).value).strip() == "수정" and not str(ws.cell(i, col["수정 내용"]).value or "").strip():
            if not r["제안 답"]:
                print("'수정'인데 수정 내용도 제안 답도 없음:", r["qid"])
                return 1
            fixes[r["qid"]] = r["제안 답"]
    load, B._sheet_rows = B._sheet_rows, lambda: base
    try:
        if fixes:
            import tempfile

            for qid, text in fixes.items():
                ws.cell(got[qid], col["수정 내용"], text)
            with tempfile.TemporaryDirectory() as d:
                tmp = Path(d) / "filled.xlsx"
                wb.save(tmp)
                return B.cmd_merge(argparse.Namespace(xlsx=str(tmp)))
        return B.cmd_merge(a)
    finally:
        B._sheet_rows = load


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("select")
    d = sub.add_parser("draft")
    d.add_argument("--workers", type=int, default=4)
    for name in ("sheet", "merge"):
        sub.add_parser(name).add_argument("--xlsx", required=True)
    a = p.parse_args(argv)
    if a.cmd in ("sheet", "merge"):
        return cmd_sheet(a) if a.cmd == "sheet" else cmd_merge(a)
    return cmd_select(a) if a.cmd == "select" else asyncio.run(_draft(a))


if __name__ == "__main__":
    raise SystemExit(main())
