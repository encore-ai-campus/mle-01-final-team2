"""QLoRA 미세조정용 SFT 데이터 만들기(기초 설계 §6.1~6.3). 과제: 공고 자격 문장 → 조건 JSON.

- 입력: 개발용 정답 30건(`configs/condition_evaluation_v11_development.json`의 gold_dir). 정답 파일은 고치지 않는다
- 출력(`data/sft/conditions_v1/`):
  - `test.jsonl`: 최종 시험용. 학습·조정에 절대 쓰지 않는다(공고 단위 고정 분리)
  - `cv/fold_<k>/{train,eval}.jsonl`: 나머지 공고로 공고 단위 k겹 교차 검증(표본이 작아서, §6.3)
  - `train_all.jsonl`: 시험용을 뺀 전부(최종 어댑터 학습용)
  - `manifest.json`: 입력 해시, 분할 공고 목록, 오염 점검 결과, 생성 설정
- 형식: 한 줄에 `{"messages": [system, user, assistant], "metadata": {...}}`. assistant는 조건 JSON 문자열
- 분할 단위: 공고. 원문이 같은 공고는 한 묶음으로 같은 쪽에 둔다(같은 글이 학습·시험에 갈리지 않게)
- 오염 점검: 글자 n-그램(기본 10) 겹침 비율. 시험·검증 문장의 n-그램 중 학습 쪽에도 있는 비율이 기준(0.5) 이상이면 실패
- 위치(문자 오프셋)는 모델에 맡기지 않는다. 모델은 원문 그대로의 근거 문구(raw_text)를 내고, 채점 때 원문에서 찾아 위치를 붙인다

사용: python tools/build_sft_dataset.py [--folds 4] [--test 6] [--seed 20261129] [--out data/sft/conditions_v1] [--check]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "condition_evaluation_v11_development.json"
OUT = ROOT / "data" / "sft" / "conditions_v1"
TARGET_FIELDS = ("condition_type", "category", "field", "operator", "value", "unit", "raw_text")
FORMAT_VERSION = "sft-conditions-1"
SYSTEM = (
    "너는 정부 지원사업 공고의 신청 자격 문장을 조건 JSON으로 바꾸는 추출기다. "
    "문장에 적힌 조건만 뽑고 추측하지 않는다. 출력은 JSON 하나만 낸다: "
    '{"conditions": [{"condition_type": "ELIGIBILITY|EXCLUSION|...", "category": "...", "field": "...", '
    '"operator": "EQ|GTE|LTE|IN|...|null", "value": ..., "unit": "YEAR|...|null", "raw_text": "원문 그대로의 근거 문구"}]}. '
    "raw_text는 입력 문장에 있는 글자를 그대로 옮긴다. 값을 정할 수 없으면 operator·value·unit을 null로 둔다. 조건이 없으면 빈 목록."
)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def target(row: dict) -> dict:
    """정답 한 줄 → assistant가 낼 조건 JSON. 근거 문구는 정답 위치의 원문 글자를 쓴다."""
    out = []
    for g in row["gold_conditions"]:
        item = {k: g.get(k) for k in TARGET_FIELDS}
        ref = g.get("evidence_reference") or {}
        if ref.get("start_char") is not None and ref.get("end_char") is not None:
            item["raw_text"] = row["source_text"][ref["start_char"]:ref["end_char"]]
        out.append(item)
    return {"conditions": out}


def example(row: dict) -> dict:
    return {"messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": row["source_text"]},
                         {"role": "assistant", "content": json.dumps(target(row), ensure_ascii=False)}],
            "metadata": {"notice_id": row["notice_id"], "source_system": row["source_system"],
                         "source_field": row["source_field"], "condition_count": len(row["gold_conditions"]),
                         "format_version": FORMAT_VERSION}}


def groups(rows: list[dict]) -> list[list[dict]]:
    """원문이 같은 공고는 한 묶음."""
    by_text: dict[str, list[dict]] = {}
    for r in rows:
        by_text.setdefault(" ".join(r["source_text"].split()), []).append(r)
    return list(by_text.values())


def _order(key: str, seed: int) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


def split(rows: list[dict], folds: int, test_size: int, seed: int) -> tuple[list[dict], list[list[dict]]]:
    """(시험용, 교차 검증 겹들). 묶음을 시드 해시 순으로 섞어 앞에서부터 시험용을 채우고 나머지를 겹에 돌려 담는다."""
    gs = sorted(groups(rows), key=lambda g: _order(min(r["notice_id"] for r in g), seed))
    test: list[dict] = []
    rest: list[list[dict]] = []
    for g in gs:
        if len(test) + len(g) <= test_size:
            test.extend(g)
        else:
            rest.append(g)
    cv: list[list[dict]] = [[] for _ in range(folds)]
    for g in sorted(rest, key=len, reverse=True):  # 큰 묶음부터 가장 작은 겹에
        min(cv, key=len).extend(g)
    return test, cv


def ngrams(text: str, n: int) -> set[str]:
    t = "".join(text.split())
    return {t[i:i + n] for i in range(max(len(t) - n + 1, 0))} or ({t} if t else set())


def contamination(held: list[dict], train: list[dict], n: int = 10, threshold: float = 0.5) -> dict:
    """held 문장마다 학습 쪽 n-그램과 겹치는 비율. 최대값이 기준 이상이면 ok=False."""
    pool: set[str] = set()
    for r in train:
        pool |= ngrams(r["source_text"], n)
    ids = {r["notice_id"] for r in train}
    per = {}
    for r in held:
        g = ngrams(r["source_text"], n)
        per[r["notice_id"]] = round(len(g & pool) / len(g), 4) if g else 0.0
    worst = max(per.values(), default=0.0)
    return {"n": n, "threshold": threshold, "max_overlap": worst, "flagged": sorted(k for k, v in per.items() if v >= threshold),
            "notice_overlap": sorted({r["notice_id"] for r in held} & ids), "ok": worst < threshold and not ({r["notice_id"] for r in held} & ids)}


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(example(r), ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


def build(gold_dir: Path, out: Path, folds: int = 4, test_size: int = 6, seed: int = 20261129, n: int = 10,
          threshold: float = 0.5, write: bool = True) -> dict:
    gold_file = gold_dir / "reviewed_condition_gold.jsonl"
    rows = sorted(read_jsonl(gold_file), key=lambda r: r["notice_id"])
    test, cv = split(rows, folds, test_size, seed)
    test_ids = {r["notice_id"] for r in test}
    train_all = [r for r in rows if r["notice_id"] not in test_ids]
    checks = {"test_vs_train_all": contamination(test, train_all, n, threshold)}
    fold_info = []
    for k, ev_rows in enumerate(cv):
        ev_ids = {r["notice_id"] for r in ev_rows}
        tr = [r for r in train_all if r["notice_id"] not in ev_ids]
        checks[f"fold_{k}"] = contamination(ev_rows, tr, n, threshold)
        fold_info.append({"fold": k, "train": len(tr), "eval": sorted(ev_ids),
                          "eval_conditions": sum(len(r["gold_conditions"]) for r in ev_rows)})
        if write:
            write_jsonl(out / "cv" / f"fold_{k}" / "train.jsonl", tr)
            write_jsonl(out / "cv" / f"fold_{k}" / "eval.jsonl", ev_rows)
    manifest = {
        "format_version": FORMAT_VERSION, "status": "사용자 결정(2026-11-29, 팀 검토 전)",
        "task": "공고 자격 문장 → 조건 JSON(조건 유형·범주·필드·연산자·값·단위·근거 문구)",
        "source": {"gold_dir": gold_dir.relative_to(ROOT).as_posix(), "gold_sha256": sha256(gold_file),
                   "notice_count": len(rows), "condition_count": sum(len(r["gold_conditions"]) for r in rows)},
        "split": {"unit": "notice(같은 원문은 한 묶음)", "seed": seed, "test": sorted(test_ids),
                  "test_conditions": sum(len(r["gold_conditions"]) for r in test), "train_all": len(train_all),
                  "folds": fold_info},
        "contamination": checks, "ok": all(c["ok"] for c in checks.values()),
        "files": {"test": "test.jsonl", "train_all": "train_all.jsonl", "cv": "cv/fold_<k>/{train,eval}.jsonl"},
    }
    if write:
        write_jsonl(out / "test.jsonl", test)
        write_jsonl(out / "train_all.jsonl", train_all)
        manifest["file_sha256"] = {p.relative_to(out).as_posix(): sha256(p) for p in sorted(out.rglob("*.jsonl"))}
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--folds", type=int, default=4)
    ap.add_argument("--test", type=int, default=6, help="시험용 공고 수")
    ap.add_argument("--seed", type=int, default=20261129)
    ap.add_argument("--ngram", type=int, default=10)
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="파일을 쓰지 않고 분할·오염 점검만")
    a = ap.parse_args(argv)
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    m = build(ROOT / cfg["gold_dir"], a.out, a.folds, a.test, a.seed, a.ngram, a.threshold, write=not a.check)
    print(json.dumps({"ok": m["ok"], "test": len(m["split"]["test"]), "train_all": m["split"]["train_all"],
                      "folds": [(f["train"], len(f["eval"])) for f in m["split"]["folds"]],
                      "max_overlap": {k: v["max_overlap"] for k, v in m["contamination"].items()}}, ensure_ascii=False))
    return 0 if m["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
