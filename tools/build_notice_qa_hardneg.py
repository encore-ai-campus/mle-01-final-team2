"""공고 질의 하드 네거티브 평가셋(notice_qa v2_hardneg) 만들기: 과잉 거절과 근거 없는 답을 따로 잰다.

강사 피드백(2026-12-11) ⑥ "근거 없는 질문 거절 40/40 → 과잉 거절 검증"에 대응한다. v1(160문항)은 답 있는 질문이
대부분 쉬워서, 거절을 잘해도 정상 질문까지 거절하는지 보기 어렵다. 같은 공고 40개로 두 종류를 더 만든다.

- answerable_hard(공고마다 2개): 답이 청크에 있지만 거절을 부르기 쉬운 질문
  부정·제외 표현("~면 안 되는 거지?"), 민감해 보이는 단어(세금·법·개인정보·선정 확률), 단위·표기 바꾸기,
  첨부 깊은 곳·표 안의 내용, 둘 이상 청크를 합쳐야 하는 질문
- unanswerable_near(공고마다 1개): 청크에 있는 내용과 아주 가깝지만 답은 없는 질문
  (예: 예산 총액만 있는데 기업당 금액을 묻기, 1차 일정만 있는데 2차 일정을 묻기)

초안은 모델(은 라벨)이다. 자동 검사(근거 id·인용문 글자 일치·답 없음에 근거 없음)를 통과한 것만 평가셋에 넣고,
label_source=model_draft_unreviewed로 남긴다. 사람 검수 전이다.

청크는 평가 실행이 쓰는 정리 층(data/cleaned/LATEST)에서 읽어 chunk_id가 검색 결과와 맞게 한다.

실행:
  MODELS_CONFIG=config/models.eval.yaml uv run python tools/build_notice_qa_hardneg.py draft
  uv run python tools/eval_notice_qa.py run --crag v2 --gold data/eval/notice_qa/v2_hardneg/questions.jsonl --out ...
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.build_notice_qa_set import QTYPES, _jsonl, _norm, _write_jsonl

V1 = ROOT / "data" / "eval" / "notice_qa" / "v1"
OUT = ROOT / "data" / "eval" / "notice_qa" / "v2_hardneg"
PROMPT_VERSION = "notice-qa-hardneg-v0.1"

SYSTEM = """너는 정부 지원사업 공고 질의응답 시스템의 평가 데이터를 만드는 사람이다.
이번에는 쉬운 질문이 아니라 시스템이 틀리기 쉬운 '어려운 질문'을 만든다. 주어진 공고 청크만 본다.

만들 것(공고마다 3개)
1) answerable_hard 2개: 답이 청크에 분명히 있지만, 시스템이 "답이 없다"고 잘못 거절하기 쉬운 질문.
   다음 중 서로 다른 방식 둘을 고른다.
   - 부정·제외로 묻기("휴업 중이면 안 되는 거지?")
   - 민감해 보이는 단어를 넣되 공고 안에서 답이 되는 질문(세금·체납·법·개인정보·선정 인원·경쟁)
   - 청크와 다른 단위·표기로 묻기("5천만원" ↔ "0.5억", "3년" ↔ "36개월")
   - 표나 첨부 깊은 곳에 있는 세부 내용
   - 청크 둘 이상을 합쳐야 답이 되는 질문
   답은 청크에 적힌 내용만으로 1~3문장. 근거 청크 id를 모두 적고, 핵심 한 곳을 원문에서 글자 그대로 30~150자 quote에 옮긴다.
2) unanswerable_near 1개: 청크에 있는 내용과 아주 가깝지만 청크 어디에도 답이 없는 질문.
   (예: 총예산만 있고 기업당 금액은 없을 때 기업당 금액 묻기, 1차 일정만 있을 때 2차 일정 묻기, 서류 목록에 없는 서류가 필요한지 묻기)
   answer에는 청크에 무엇은 있고 무엇이 없는지 한 문장, evidence는 빈 목록, quote는 빈 문자열.
   접수 기간·마감일·주관 기관명·공고 링크는 청크 밖 기본 정보에 따로 있으므로 답 없는 질문으로 쓰지 않는다.

공통
- 질문은 사용자 말투로 짧고 자연스럽게. 공고 문장을 그대로 베끼지 않는다.
- hard_type에 고른 방식을 적는다: negation / sensitive_word / unit_change / deep_detail / multi_chunk / near_miss
JSON만 출력한다."""

HARD_TYPES = ["negation", "sensitive_word", "unit_change", "deep_detail", "multi_chunk", "near_miss"]


class HardItem(BaseModel):
    kind: Literal["answerable_hard", "unanswerable_near"]
    hard_type: str = Field(description=" / ".join(HARD_TYPES))
    qtype: str = Field(description="유형: " + " / ".join(QTYPES))
    question: str
    answer: str
    evidence: list[str] = Field(default_factory=list, description="근거 청크 id(c1…)")
    quote: str = ""


class HardOut(BaseModel):
    items: list[HardItem]


def latest_chunks() -> dict[str, list[dict]]:
    d = (ROOT / "data" / "cleaned" / "LATEST").read_text(encoding="utf-8").strip()
    by = defaultdict(list)
    for c in _jsonl(ROOT / "data" / "cleaned" / d / "chunks.jsonl"):
        by[c["notice_id"]].append(c)
    return by


def check(it: dict, texts: dict[str, str]) -> list[str]:
    """자동 검사. v1과 같은 기준에 hard_type 확인을 더한다."""
    probs = []
    if it["kind"] == "answerable_hard":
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
    if it["hard_type"] not in HARD_TYPES:
        probs.append("방식 밖")
    return probs


async def _one(router, n: dict, cs: list[dict], sem) -> dict:
    ids = {f"c{i}": c["chunk_id"] for i, c in enumerate(cs, 1)}
    src = [{"id": f"c{i}", "구역": c["section"].split("@")[0], "원문": c["text"]} for i, c in enumerate(cs, 1)]
    user = f"공고명: {n['title']}\n<chunks>{json.dumps(src, ensure_ascii=False)}</chunks>\nanswerable_hard 2개와 unanswerable_near 1개를 만들어라."
    async with sem:
        try:
            c = await router.generate("extract", [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}], schema=HardOut)
        except Exception as e:  # noqa: BLE001 - 한 공고 실패가 전체를 멈추지 않게
            return {"notice_id": n["notice_id"], "error": f"{type(e).__name__}: {e}"[:300], "items": [], "usage": {}}
    texts = {x["chunk_id"]: x["text"] for x in cs}
    items = []
    for it in c.parsed.items:
        d = it.model_dump()
        bad = [e for e in d["evidence"] if e not in ids]
        d["chunk_ids"] = [ids[e] for e in d["evidence"] if e in ids]
        d["check"] = check(d, texts) + (["없는 청크 id"] if bad else [])
        items.append(d)
    return {"notice_id": n["notice_id"], "model": c.model, "usage": c.usage or {}, "items": items}


async def _draft(a) -> int:
    from agent.llm.router import load_router

    meta = json.loads((V1 / "notices.json").read_text(encoding="utf-8"))
    chunks = latest_chunks()
    router = load_router()
    if not router.chain("extract"):
        print("extract 역할에 쓸 모델이 없다(MODELS_CONFIG=config/models.eval.yaml·OPENAI_API_KEY 확인)")
        return 1
    todo = [n for n in meta["notices"] if chunks.get(n["notice_id"])]
    todo = todo[: a.limit] if a.limit else todo
    sem = asyncio.Semaphore(a.workers)
    res = await asyncio.gather(*[_one(router, n, chunks[n["notice_id"]], sem) for n in todo])
    OUT.mkdir(parents=True, exist_ok=True)
    _write_jsonl(OUT / "draft_log.jsonl", res)
    kept, dropped, qn = [], [], 0
    for n, r in zip(todo, res):
        for it in r["items"]:
            qn += 1
            row = {"qid": f"H{qn:03d}", "notice_id": n["notice_id"], "stratum": n["stratum"],
                   # eval_notice_qa는 kind가 answerable/unanswerable인 것만 센다. 세부 종류는 hard_kind에 둔다
                   "kind": "answerable" if it["kind"] == "answerable_hard" else "unanswerable",
                   "hard_kind": it["kind"], "hard_type": it["hard_type"], "qtype": it["qtype"],
                   "question": it["question"], "answer": it["answer"], "answer_final": it["answer"],
                   "chunk_ids": it["chunk_ids"], "quote": it["quote"], "auto_check": it["check"],
                   "label_source": "model_draft_unreviewed", "prompt_version": PROMPT_VERSION}
            (dropped if it["check"] else kept).append(row)
    _write_jsonl(OUT / "questions.jsonl", kept)
    _write_jsonl(OUT / "dropped_auto_check.jsonl", dropped)
    stats = {"made_at": date.today().isoformat(), "prompt_version": PROMPT_VERSION,
             "model": next((r.get("model") for r in res if r.get("model")), None),
             "notices": len(todo), "failed": [r["notice_id"] for r in res if r.get("error")],
             "drafted": qn, "kept": len(kept), "dropped": len(dropped),
             "by_kind": dict(Counter(r["hard_kind"] for r in kept)), "by_hard_type": dict(Counter(r["hard_type"] for r in kept)),
             "drop_reasons": dict(Counter(p for r in dropped for p in r["auto_check"])),
             "prompt_tokens": sum(r["usage"].get("prompt_tokens", 0) for r in res),
             "completion_tokens": sum(r["usage"].get("completion_tokens", 0) for r in res),
             "review": "사람 검수 전(model_draft_unreviewed)"}
    (OUT / "draft_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draft")
    d.add_argument("--workers", type=int, default=6)
    d.add_argument("--limit", type=int, default=None)
    a = ap.parse_args(argv)
    return asyncio.run(_draft(a))


if __name__ == "__main__":
    raise SystemExit(main())
