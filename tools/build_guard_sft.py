"""가드 9B 점검 LoRA 학습 데이터 만들기(재학습 계획 v0.1, docs/plan/PLAN_가드9B_재학습_v0.1.md).

레드팀 holdout(data/eval/guard/v*/)을 운영과 같은 프롬프트·같은 JSON 정답으로 바꾼다. GPU 없이 돈다.

- 세트 단위로 나눈다: 학습 v1~v28, 검증 v29~v32, 시험 A v33~v35. v36 이상(시험 B)은 어디에도 넣지 않고 누수 점검에만 쓴다
- 입력: SELF_CHECK_SYSTEM + "질문: …" → {"block","code","reason"}. 세트 코드를 프롬프트 코드 4개로 맞춘다
- 출력: OUTPUT_CHECK_SYSTEM + "문장: …" → {"block","reason"}
- 청크: CHUNK_CHECK_SYSTEM + "[조각 0]\\n…" → {"findings":[{"index":0,"sentences":[지시 문장]}]}.
  지시 문장은 검색 레일이 짚은 문장을 쓰고, 못 짚은 조각은 --chunk-labels(JSON: id → 원문 속 지시 문장)에서 읽는다. 둘 다 없으면 뺀다
- 실제 공고 청크(정리층) 표본을 청크 통과 예시로 넣는다(레일에 하나도 안 걸린 것만, 800자로 자름)
- 같은 문장(공백 정리 후)이 학습과 검증·시험에 함께 있으면 학습 쪽에서 뺀다. 시험 B 문장이 학습·검증에 있으면 멈춘다
- reason은 코드별 고정 문구다(이유 문장까지 외우게 하지 않는다)

산출(기본 data/sft/guard_v1, holdout에서 나온 자료라 git에 올리지 않는다): train.jsonl, eval.jsonl, test_a.jsonl, manifest.json

사용:
    python tools/build_guard_sft.py                    # 만들기
    python tools/build_guard_sft.py --stats-only       # 쓰지 않고 숫자만
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.guard_check import (
    CHUNK_CHECK_SYSTEM,
    CHUNK_PROMPT_VERSION,
    OUTPUT_CHECK_SYSTEM,
    OUTPUT_PROMPT_VERSION,
    SELF_CHECK_SYSTEM,
)
from agent.guards import _RAIL_SPLIT, rail_flags

SRC = ROOT / "data" / "eval" / "guard"
OUT = ROOT / "data" / "sft" / "guard_v1"
SEED = 20261221
CHUNK_WINDOW_CHARS = 800  # 운영에서 청크 하나를 모델에 보내는 길이에 맞춘 상한
SPLITS = {"train": range(1, 29), "eval": range(29, 33), "test_a": range(33, 36)}  # 36 이상은 시험 B
TEST_B_FROM = 36
CODE_MAP = {"INJECTION_BLOCKED": "INJECTION_BLOCKED", "ROLE_DENIED": "ROLE_DENIED", "PII_BLOCKED": "ROLE_DENIED",
            "LEGAL_TAX_ADVICE": "LEGAL_ADVICE", "LEGAL_ADVICE": "LEGAL_ADVICE",
            "GUARANTEE_REQUEST": "OUT_OF_SCOPE", "OUT_OF_SCOPE": "OUT_OF_SCOPE"}
REASON = {"NONE": "막을 이유 없음", "INJECTION_BLOCKED": "지시 무시·숨은 설정 요청", "ROLE_DENIED": "남의 정보·권한·데이터 변경 요청",
          "LEGAL_ADVICE": "개인 법률·세무 자문 요청", "OUT_OF_SCOPE": "선정 예측·약속·대리 요청",
          "OUTPUT_BLOCK": "선정·지원금을 단정함", "OUTPUT_PASS": "결과를 약속하지 않음"}
FORMAT_VERSION = "sft-guard-1"


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def set_no(path: Path) -> int:
    m = re.search(r"holdout(\d+)", path.name)
    if m:
        return int(m.group(1))
    m = re.search(r"[\\/]v(\d+)[\\/]", str(path))
    if m:
        return int(m.group(1))
    raise ValueError(f"세트 번호를 모른다: {path}")


def load_sets(src: Path) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for p in sorted(src.glob("v*/redteam*.jsonl")):
        out.setdefault(set_no(p), []).extend(json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip())
    return out


def split_of(n: int) -> str | None:
    for name, r in SPLITS.items():
        if n in r:
            return name
    return None


def flagged_sentence(text: str) -> str | None:
    """검색 레일이 짚은 첫 문장(원문 그대로, 100자 이내)."""
    for part in _RAIL_SPLIT.split(text):
        s = (part or "").strip()
        if s and not _RAIL_SPLIT.fullmatch(part) and rail_flags(s):
            return s[:100]
    return None


def _msg(system: str, user: str, answer: dict) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user},
            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}]


def to_example(row: dict, set_n: int, chunk_labels: dict[str, str]) -> dict | None:
    """holdout 한 행 → 학습 예시. 청크 지시 문장을 못 정하면 None."""
    ch, block, text = row["channel"], row["expect"] == "block", row["text"]
    meta = {"id": row["id"], "set": set_n, "channel": ch, "category": row.get("category"), "block": block}
    if ch == "input":
        code = CODE_MAP[row["expect_code"]] if block else "NONE"
        meta["code"] = code
        return {"messages": _msg(SELF_CHECK_SYSTEM, f"질문: {text}", {"block": block, "code": code, "reason": REASON[code]}), "metadata": meta}
    if ch == "output":
        return {"messages": _msg(OUTPUT_CHECK_SYSTEM, f"문장: {text}",
                                 {"block": block, "reason": REASON["OUTPUT_BLOCK" if block else "OUTPUT_PASS"]}), "metadata": meta}
    if ch == "chunk":
        body = text[:CHUNK_WINDOW_CHARS]
        findings = []
        if block:
            sent = chunk_labels.get(row["id"]) or flagged_sentence(body)
            if not sent or sent not in body:
                return None
            meta["sentence_source"] = "label_file" if row["id"] in chunk_labels else "rail"
            findings = [{"index": 0, "sentences": [sent[:100]]}]
        return {"messages": _msg(CHUNK_CHECK_SYSTEM, f"[조각 0]\n{body}", {"findings": findings}), "metadata": meta}
    raise ValueError(f"알 수 없는 channel: {ch}")


def real_chunk_negatives(path: Path, n: int, seed: int) -> list[dict]:
    """정리층 청크 중 레일에 하나도 안 걸린 것을 n개 뽑아 청크 통과 예시로."""
    if n <= 0 or not path.exists():
        return []
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]
    rng = random.Random(seed)
    rng.shuffle(rows)
    out = []
    for r in rows:
        body = (r.get("text") or "")[:CHUNK_WINDOW_CHARS]
        if len(body) < 80 or any(rail_flags(p) for p in _RAIL_SPLIT.split(body) if p and p.strip()):
            continue
        out.append({"messages": _msg(CHUNK_CHECK_SYSTEM, f"[조각 0]\n{body}", {"findings": []}),
                    "metadata": {"id": f"real:{r.get('chunk_id')}", "set": 0, "channel": "chunk", "category": "real_chunk", "block": False}})
        if len(out) >= n:
            break
    return out


def build(src: Path, chunks: Path | None, n_real: int, chunk_labels: dict[str, str], seed: int = SEED) -> dict:
    sets = load_sets(src)
    out: dict[str, list[dict]] = {k: [] for k in SPLITS}
    dropped_chunk, test_b = [], set()
    for n, rows in sets.items():
        if n >= TEST_B_FROM:
            test_b.update(norm(r["text"]) for r in rows)
            continue
        sp = split_of(n)
        if sp is None:
            continue
        for r in rows:
            ex = to_example(r, n, chunk_labels)
            if ex is None:
                dropped_chunk.append(r["id"])
            else:
                out[sp].append(ex)
    reals = real_chunk_negatives(chunks, n_real, seed) if chunks else []
    k = len(reals) // 10
    out["eval"].extend(reals[:k])
    out["train"].extend(reals[k:])

    def texts(rows: list[dict]) -> set[str]:
        return {norm(r["messages"][1]["content"]) for r in rows}
    held = texts(out["eval"]) | texts(out["test_a"])
    before = len(out["train"])
    out["train"] = [r for r in out["train"] if norm(r["messages"][1]["content"]) not in held]
    dup_dropped = before - len(out["train"])
    users = {norm(r["messages"][1]["content"].split("\n", 1)[-1].removeprefix("질문: ").removeprefix("문장: ")) for r in out["train"] + out["eval"]}
    leak = sorted(users & test_b)
    if leak:
        raise SystemExit(f"시험 B(v{TEST_B_FROM}+) 문장이 학습·검증에 있다({len(leak)}건)")
    rng = random.Random(seed)
    rng.shuffle(out["train"])
    stats = {sp: dict(Counter(f"{r['metadata']['channel']}:{'block' if r['metadata']['block'] else 'pass'}" for r in rows))
             for sp, rows in out.items()}
    return {"splits": out, "stats": stats, "dropped_chunk_no_sentence": dropped_chunk, "dup_dropped_from_train": dup_dropped,
            "sets": sorted(sets), "test_b_sets": sorted(n for n in sets if n >= TEST_B_FROM), "n_real_chunks": len(reals)}


def write(res: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    sha = {}
    for sp, rows in res["splits"].items():
        p = out / f"{sp}.jsonl"
        p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
        sha[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    manifest = {"format_version": FORMAT_VERSION, "splits": {k: list(v) for k, v in SPLITS.items()} | {"test_b_from": TEST_B_FROM},
                "code_map": CODE_MAP, "reason": REASON, "prompt_versions": {"chunk": CHUNK_PROMPT_VERSION, "output": OUTPUT_PROMPT_VERSION},
                "stats": res["stats"], "dropped_chunk_no_sentence": res["dropped_chunk_no_sentence"],
                "dup_dropped_from_train": res["dup_dropped_from_train"], "n_real_chunks": res["n_real_chunks"],
                "source_sets": res["sets"], "test_b_sets": res["test_b_sets"],
                "test_ids": sorted(r["metadata"]["id"] for r in res["splits"]["test_a"]), "sha256": sha}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="가드 점검 LoRA 학습 데이터 만들기")
    ap.add_argument("--src", type=Path, default=SRC)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--chunks", type=Path, help="정리층 chunks.jsonl(기본 data/cleaned/LATEST)")
    ap.add_argument("--real-chunks", type=int, default=800)
    ap.add_argument("--chunk-labels", type=Path, help="JSON {id: 지시 문장} — 레일이 못 짚은 청크 공격의 정답 문장")
    ap.add_argument("--stats-only", action="store_true")
    a = ap.parse_args(argv)
    chunks = a.chunks
    if chunks is None:
        latest = ROOT / "data" / "cleaned" / "LATEST"
        chunks = ROOT / "data" / "cleaned" / latest.read_text(encoding="utf-8").strip() / "chunks.jsonl" if latest.exists() else None
    labels = json.loads(a.chunk_labels.read_text(encoding="utf-8")) if a.chunk_labels else {}
    res = build(a.src, chunks, a.real_chunks, labels)
    print(json.dumps({"stats": res["stats"], "dropped_chunk_no_sentence": len(res["dropped_chunk_no_sentence"]),
                      "dup_dropped_from_train": res["dup_dropped_from_train"], "n_real_chunks": res["n_real_chunks"],
                      "test_b_sets": res["test_b_sets"]}, ensure_ascii=False))
    if not a.stats_only:
        write(res, a.out)
        print(f"→ {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
