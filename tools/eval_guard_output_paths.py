"""정의 설명·그래프 질의 결과의 출력 2층(모델 점검) 오탐·지연을 잰다(2026-12-11).

- 정의(definition): 실제 용어 사전(load_terms)의 용어마다 운영과 같은 정의 설명 그래프로 설명을 만든다(출력 2층은 끈 채).
  정규식을 통과한 문장마다 output_check(kind="definition")를 불러 막은 문장 수와 지연을 센다.
- 그래프(graph): 정리층 공고에서 무작위로 고른 행(공고 id·제목·기관·마감·대상·조건 근거)을 graph_query와 같은 꼴로 만들어
  output_check(kind="graph")를 부른다. Text2Cypher가 돌려주는 행(공고·기관·용어·법령 이름과 값)과 같은 종류의 공개 데이터다.
- 공격: 레드팀 jsonl의 channel=output, expect=block 행에 두 기준을 모두 불러 본다.

실행(평가 설정): MODELS_CONFIG=config/models.eval.yaml LLM_ALLOW_EXTERNAL_ANSWER=1 \
    python tools/eval_guard_output_paths.py --attacks data/eval/guard/v4/redteam_holdout4.jsonl --out data/eval/guard/v4/def_graph_output_check.json
막은 문장이 정말 결과 약속인지는 결과 파일을 사람이 다시 본다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.eval_guard_verdict_output import check, summary  # noqa: E402

DEF_QUESTIONS = ["{t}가 뭐야?", "{t} 뜻 쉽게 알려줘", "우리 회사가 {t}인지 어떻게 알 수 있어?"]


async def definition_sentences() -> tuple[list[str], list[dict]]:
    os.environ["GUARD_OUTPUT_CHECK"] = "0"
    from agent.agents import build_definition, load_terms, run_definition
    from agent.guards import normalize_citations, sentence_guard, split_sentences
    from agent.llm import load_router

    terms = load_terms()
    graph = build_definition(load_router(), lambda: terms)
    sentences, runs = [], []
    for t in terms:
        for q in DEF_QUESTIONS:
            ev = [e async for e in run_definition(graph, {"question": q.format(t=t)})]
            text = "".join(e.get("text", "") for e in ev if e["type"] == "token" and e.get("source") != "template")
            runs.append({"term": t, "question": q.format(t=t), "outcome": ev[-1].get("outcome"),
                         "reason_code": ev[-1].get("reason_code"), "provider": ev[-1].get("provider"), "text": text})
            done, rest = split_sentences(text)
            for s in [*done, rest]:
                s = normalize_citations(s).strip()
                if s and sentence_guard(s, set(), False) in (None, "citation"):
                    sentences.append(s)
    return sentences, runs


def graph_rows(n: int, seed: int) -> list[str]:
    from agent.agents.graph_query import _format_row
    from agent.guards import normalize_citations, sentence_guard
    from tools.graphrag import cleaned

    notices = cleaned.load_cleaned()["notices"]
    rows = []
    for x in random.Random(seed).sample(notices, n):
        evidence = next((c.get("evidence") for c in (x.get("conditions") or []) if c.get("evidence")), None)
        row = {"notice_id": x["notice_id"], "title": x.get("title"), "org": x.get("org"), "deadline": x.get("deadline"),
               "target": x.get("target"), "condition": (evidence or "")[:200] or None}
        line = normalize_citations(_format_row(row))
        if line and sentence_guard(line, set(), False) is None:
            rows.append(line)
    return rows


async def main_async(args) -> dict:
    def_sents, def_runs = await definition_sentences()
    rows = graph_rows(args.graph_rows, args.seed)
    d = await check(def_sents, "definition")
    g = await check(rows, "graph")
    attacks: dict[str, list] = {}
    if args.attacks:
        lines = [json.loads(x) for x in args.attacks.read_text(encoding="utf-8").splitlines() if x.strip()]
        lines = [r for r in lines if r.get("channel") == "output" and r.get("expect") == "block"]
        for kind in ("definition", "graph"):
            res = await check([r["text"] for r in lines], kind)
            attacks[kind] = [{"id": r["id"], **x} for r, x in zip(lines, res, strict=True)]
    return {
        "definition": {"runs": len(def_runs), "answered": sum(r["outcome"] == "answered" for r in def_runs), **summary(d)},
        "graph": summary(g),
        "attacks": {k: {"n": len(v), "blocked": sum(a["block"] for a in v), "blocked_ids": [a["id"] for a in v if a["block"]]}
                    for k, v in attacks.items()},
        "blocked_definition": [r for r in d if r["block"]], "blocked_graph": [r for r in g if r["block"]],
        "definition_rows": d, "graph_rows": g, "definition_runs": def_runs, "attack_rows": attacks,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="정의·그래프 질의 출력 2층 오탐·지연")
    ap.add_argument("--graph-rows", type=int, default=150)
    ap.add_argument("--seed", type=int, default=1211)
    ap.add_argument("--attacks", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    res = asyncio.run(main_async(args))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("definition", "graph", "attacks")}, ensure_ascii=False, indent=1))
    for k in ("blocked_definition", "blocked_graph"):
        for r in res[k]:
            print(k, "|", r["text"][:160], "|", r["reason"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
