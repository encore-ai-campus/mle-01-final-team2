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
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from collections import Counter, defaultdict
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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("select")
    d = sub.add_parser("draft")
    d.add_argument("--workers", type=int, default=4)
    a = p.parse_args(argv)
    return cmd_select(a) if a.cmd == "select" else asyncio.run(_draft(a))


if __name__ == "__main__":
    raise SystemExit(main())
