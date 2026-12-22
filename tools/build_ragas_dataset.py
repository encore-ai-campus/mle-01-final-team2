"""사람 검수가 끝난 공고 질의 평가셋(v1 160 + holdout_v1 40)과 저장된 답변 실행을 RAGAS 형식 한 파일로 묶는다.

RAGAS SingleTurnSample 이름을 쓴다: user_input, retrieved_contexts, response, reference, reference_contexts.
모델·DB를 부르지 않는다. 답변을 새로 만들면 --v1-run / --holdout-run만 바꿔 다시 묶는다.

실행:
  python tools/build_ragas_dataset.py
  python tools/build_ragas_dataset.py --v1-run <eval_notice_qa.py run 결과> --holdout-run <결과>
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "data" / "eval" / "notice_qa"
CHUNKS = ROOT / "data" / "cleaned" / "20261129" / "chunks.jsonl"
OUT = ROOT / "data" / "eval" / "ragas" / "v1"
CITE = re.compile(r"\[[^\[\]\s]+#[^\[\]\s]+\]")
RAGAS_KEYS = ("user_input", "retrieved_contexts", "response", "reference", "reference_contexts")


def _jsonl(p: Path) -> list[dict]:
    with p.open(encoding="utf-8") as f:  # splitlines는 원문 속 특수 줄바꿈(U+2028 등)에서도 잘린다
        return [json.loads(x) for x in f if x.strip()]


def build(gold: list[dict], run: dict, split: str, chunk: dict[str, str]) -> list[dict]:
    rows = {r["qid"]: r for r in run["rows"]}
    if set(rows) != {g["qid"] for g in gold}:
        raise SystemExit(f"{split}: 평가셋과 실행 결과의 문항이 다르다")
    out = []
    for g in gold:
        r = rows[g["qid"]]
        if g["label_source"] != "human_reviewed":
            raise SystemExit(f"{g['qid']}: 사람 검수 전 문항이다")
        if r["question"] != g["question"]:
            raise SystemExit(f"{g['qid']}: 실행 때의 질문과 다르다. 답변을 다시 만들어야 한다")
        text = {**chunk, **(r.get("graph_text") or {})}
        out.append({
            "user_input": g["question"],
            "retrieved_contexts": [text[c] for c in r["context"]],
            "response": re.sub(r" {2,}", " ", CITE.sub("", r["text"] or "")).strip(),
            "reference": g["answer_final"],
            "reference_contexts": [chunk[c] for c in g["chunk_ids"]],
            "qid": g["qid"], "split": split, "kind": g["kind"], "qtype": g["qtype"], "notice_id": g["notice_id"],
            "retrieved_context_ids": r["context"], "reference_context_ids": g["chunk_ids"],
            "outcome": r["outcome"], "answered_by_model": bool(r.get("provider")) and r.get("provider") != "rule_template",
        })
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--v1-run", default=str(QA / "v1/runs/ftnat_1216/v1_full.json"))
    p.add_argument("--holdout-run", default=str(QA / "holdout_v1/runs/ftnat_1216/off_1.json"))
    p.add_argument("--out", default=str(OUT))
    a = p.parse_args(argv)
    chunk = {c["chunk_id"]: c["text"] for c in _jsonl(CHUNKS)}
    data, runs = [], {}
    for split, d, path in (("v1", "v1", a.v1_run), ("holdout", "holdout_v1", a.holdout_run)):
        path = Path(path).resolve()
        run = json.loads(path.read_text(encoding="utf-8"))
        data += build(_jsonl(QA / d / "questions.jsonl"), run, split, chunk)
        runs[split] = {"file": path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name,
                       "made_at": run["made_at"], "crag": run["crag"], "retrieval_mode": run["retrieval_mode"],
                       "graph_context": run.get("graph_context")}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "ragas_dataset.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in data)
    count = lambda k: dict(Counter(r[k] for r in data))  # noqa: E731
    man = {"rows": len(data), "split": count("split"), "kind": count("kind"), "qtype": count("qtype"),
           "notices": len({r["notice_id"] for r in data}), "label_source": "human_reviewed",
           "chunks": CHUNKS.relative_to(ROOT).as_posix(), "response_runs": runs}
    (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(man, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
