"""LLM 조건 추출 비교 실행기: 같은 분할(기본 시험 6건)에서 프롬프트·어댑터 팔(arm)을 차례로 재고 표 하나로 묶는다.

- 팔(기본 순서): base(프롬프트 그대로) → fields(허용 필드 목록) → fields-shot2 → fields-shot3 → qlora(어댑터, `--adapter-model`을 줄 때만)
  · 팔 이름 문법: [base|qlora][-fields][-shot<k>], 모델을 빼면 base. 예: fields-shot2, qlora-fields-shot2
  · qlora는 vLLM이 LoRA 어댑터를 따로 올린 모델 이름(`--lora-modules 이름=경로`)으로 부른다
- 채점은 `tools/sft_eval_model.run`(팀 평가기 정책 1.1.0 엄격 일치)을 그대로 쓴다. fields 팔은 진단 점수(N1+N3)도 함께 적는다
- 모델 주소·이름·키는 `VLLM_BASE_URL`·`VLLM_MODEL`·`VLLM_API_KEY`(환경 변수 또는 `.env`)에서만 읽고, 주소·키는 출력·파일에 남기지 않는다
- 외부 모델 막기: 모델 이름이 gpt·o1·o3·claude·gemini로 시작하면 멈춘다(기초 설계 §10 #11, 외부 LLM API 기본 비활성).
  사람이 승인했을 때만 `--allow-external`
- `--dry-run`: 모델을 부르지 않고 팔마다 프롬프트 길이(글자 수)와 예시 공고 ID만 보여 준다
- `--structured json_schema|guided_json|off`: 모든 팔에 vLLM 구조화 출력을 건다(`sft_eval_model.structured_body`). 끈 실행과
  견주려면 한 번은 off(기본), 한 번은 json_schema로 돌린다. 파일 이름에 방식이 붙는다
- 출력: `data/eval/sft_compare_<split>_<날짜>.json`과 같은 이름의 `.md` 표. `--mlflow`면 팔마다 MLflow 실행도 남긴다

사용: python tools/sft_compare_models.py --dry-run
      python tools/sft_compare_models.py [--split test] [--arms base,fields,fields-shot2] [--adapter-model qwen-cond-qlora-r16] [--mlflow]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import sft_eval_model as s  # noqa: E402

DEFAULT_ARMS = ("base", "fields", "fields-shot2", "fields-shot3")
ARM_RE = re.compile(r"(?:(base|qlora)-?)?(fields)?-?(?:shot(\d+))?")  # 모델을 빼면 base
EXTERNAL = re.compile(r"^(gpt|o1|o3|o4|claude|gemini)", re.IGNORECASE)


def parse_arm(name: str) -> dict:
    m = ARM_RE.fullmatch(name)
    if not m or not name or name.startswith("-") or name.endswith("-") or "--" in name:
        raise ValueError(f"팔 이름을 읽을 수 없다: {name} ([base|qlora][-fields][-shot<k>])")
    return {"name": name, "model": m[1] or "base", "fields": bool(m[2]), "fewshot": int(m[3] or 0)}


def arms_from(text: str | None, adapter_model: str | None) -> list[dict]:
    names = [a.strip() for a in text.split(",")] if text else [*DEFAULT_ARMS, *(["qlora"] if adapter_model else [])]
    arms = [parse_arm(n) for n in names if n]
    if any(a["model"] == "qlora" for a in arms) and not adapter_model:
        raise ValueError("qlora 팔에는 --adapter-model(vLLM에 올린 어댑터 이름)이 필요하다")
    return arms


def prompt_preview(split: str, arm: dict, sft_dir: Path = s.SFT) -> dict:
    """첫 공고 기준 프롬프트 길이와 고른 예시."""
    examples = s.ev.read_jsonl(sft_dir / f"{split}.jsonl")
    shots = []
    if arm["fewshot"]:
        pool = s.shot_pool(split, sft_dir)
        if pool is None:
            raise ValueError(f"{split}에는 예시를 뽑을 학습 묶음이 없다")
        shots = s.pick_shots(s.ev.read_jsonl(pool), arm["fewshot"], {e["metadata"]["notice_id"] for e in examples},
                             {e["messages"][1]["content"] for e in examples})
    lengths = [sum(len(m["content"]) for m in s.build_messages(e, shots, arm["fields"])) for e in examples]
    return {"arm": arm["name"], "examples": len(examples), "prompt_chars_max": max(lengths, default=0),
            "prompt_chars_mean": round(sum(lengths) / len(lengths)) if lengths else 0,
            "shot_notice_ids": [x["metadata"]["notice_id"] for x in shots]}


def row_of(arm: dict, summary: dict) -> dict:
    m, sft = summary["common"]["micro"], summary["sft"]
    diag = sft.get("diagnostic_N1_N3") or {}
    return {"arm": arm["name"], "model": sft["model"], "tp": m.get("tp"), "fp": m.get("fp"), "fn": m.get("fn"),
            "precision": m.get("precision"), "recall": m.get("recall"), "f1": m.get("f1"),
            "diag_f1_N1_N3": diag.get("f1"), "easy_f1": (summary.get("easy") or {}).get("f1"),
            "easy_age_f1": ((summary.get("easy") or {}).get("focus") or {}).get("f1"), "parse_ok_rate": sft["parse_ok_rate"], "failures": len(sft["failures"]), "structured": sft.get("structured", "off"),
            "latency_p50_s": (sft.get("latency_s") or {}).get("p50"), "shots": sft["prompt"]["shot_notice_ids"],
            "preflight_errors": summary.get("preflight_errors", [])}


def _f(x) -> str:
    return "–" if x is None else f"{x:.3f}" if isinstance(x, float) else str(x)


def to_markdown(split: str, rows: list[dict], reference: dict | None = None, policy: str = "1.1.0") -> str:
    head = ["| 팔 | TP/FP/FN | 정밀도 | 재현율 | **엄격 F1** | 쉬운 F1 | 쉬운 F1(업력) | 진단 F1(N1+N3) | JSON 성공률 | p50 지연(s) |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    lines = [f"| {r['arm']} | {r['tp']}/{r['fp']}/{r['fn']} | {_f(r['precision'])} | {_f(r['recall'])} | **{_f(r['f1'])}** | "
             f"{_f(r.get('easy_f1'))} | {_f(r.get('easy_age_f1'))} | "
             f"{_f(r['diag_f1_N1_N3'])} | {_f(r['parse_ok_rate'])} | {_f(r['latency_p50_s'])} |" for r in rows]
    ref = [f"| (참고) 규칙 최신판({'v4' if policy == '1.2.0' else 'v3'}) | {reference['tp']}/{reference['fp']}/{reference['fn']} | {_f(reference['precision'])} | "
           f"{_f(reference['recall'])} | **{_f(reference['f1'])}** | {_f(reference.get('easy_f1'))} | {_f(reference.get('easy_age_f1'))} | – | – | – |"] if reference else []
    warnings = sorted({error for row in rows for error in row.get("preflight_errors", [])})
    warning_text = ["사전 점검 경고: " + ", ".join(warnings), ""] if warnings else []
    return "\n".join([f"# LLM 조건 추출 비교 · {split} · 정책 {policy} · {date.today().isoformat()}", "",
                      "엄격 F1이 공식 점수다. 쉬운 F1은 (공고, 필드)마다 그 필드 조건이 있는지만 본 참고값이다"
                      "(`tools/evaluate_conditions_easy.py`). 진단 F1은 닫힌 필드 목록으로 바꿔 잰 참고값이다(fields 팔만).", "",
                      *warning_text, *head, *lines, *ref, ""])


def rules_reference(split: str, policy: str = "1.1.0") -> dict | None:
    """같은 분할·같은 정책에서의 규칙 최신판 점수(비교 기준). 요약 파일이 있을 때만."""
    if split != "test":
        return None
    if policy == "1.2.0":
        files = sorted((ROOT / "data" / "eval").glob("rules_v4_*.json"))
        ref = json.loads(files[-1].read_text(encoding="utf-8"))["scores_policy_1_2_0"]["v4"]["test6"] if files else None
        return ref | rules_easy("rule_v4") if ref else None
    files = sorted((ROOT / "data" / "eval").glob("rules_v3_*.json"))
    return json.loads(files[-1].read_text(encoding="utf-8"))["scores"]["v3"].get("test6_heldout") if files else None


def rules_easy(name: str, ids: str = "test6") -> dict:
    """규칙 예측 파일이 있으면 같은 공고에서 쉬운 점수(필드 있음 판정)를 잰다."""
    import evaluate_conditions_easy as easy
    import evaluate_conditions_v12 as v12

    path = ROOT / "data/evaluations/conditions/v1.2/20261129/development" / name / "development_conditions.jsonl"
    if not path.exists():
        return {}
    gold, _ = v12.load_gold()
    keep = v12.split_ids(ids, gold)
    preds = v12.normalize_predictions([x for x in s.ev.read_jsonl(path) if x["notice_id"] in keep],
                                      {r["notice_id"]: r["source_text"] for r in gold})
    e = easy.score_easy(gold, preds, keep)
    return {"easy_f1": e["f1"], "easy_age_f1": e["focus"]["f1"]}


def compare(split: str, arms: list[dict], base_client, adapter_client=None, limit: int | None = None,
            sft_dir: Path = s.SFT, mlflow: bool = False, policy: str = "1.1.0") -> dict:
    rows = []
    for arm in arms:
        client = adapter_client if arm["model"] == "qlora" else base_client
        summary = s.run(split, client, limit=limit, sft_dir=sft_dir, with_fields=arm["fields"], fewshot=arm["fewshot"], policy=policy)
        rows.append(row_of(arm, summary))
        if mlflow:
            s.log_mlflow(summary, arm["name"])
        print(json.dumps({k: rows[-1][k] for k in ("arm", "f1", "recall", "parse_ok_rate")}, ensure_ascii=False), flush=True)
    return {"measured_at": date.today().isoformat(), "split": split, "policy_version": policy, "sft_dir": str(sft_dir.relative_to(s.ROOT).as_posix()) if sft_dir.is_relative_to(s.ROOT) else str(sft_dir),
            "limit": limit, "rows": rows, "rules_v3_reference": rules_reference(split, policy)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", default="test")
    ap.add_argument("--arms", help="쉼표로 구분. 기본: " + ",".join(DEFAULT_ARMS) + "(+qlora)")
    ap.add_argument("--adapter-model", help="vLLM에 올린 LoRA 어댑터 모델 이름")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--mlflow", action="store_true")
    ap.add_argument("--allow-external", action="store_true", help="외부 모델 사용을 사람이 승인했을 때만")
    ap.add_argument("--policy", default="1.2.0", choices=("1.1.0", "1.2.0"))
    ap.add_argument("--sft-dir", type=Path, help="기본: 정책 1.2.0이면 data/sft/conditions_v2, 1.1.0이면 conditions_v1")
    ap.add_argument("--structured", default="off", choices=s.STRUCTURED, help="vLLM 구조화 출력(기본 off, 측정 전)")
    a = ap.parse_args(argv)
    arms = arms_from(a.arms, a.adapter_model)
    sft_dir = a.sft_dir or (ROOT / "data/sft/conditions_v2" if a.policy == "1.2.0" else s.SFT)
    if a.dry_run:
        for arm in arms:
            print(json.dumps(prompt_preview(a.split, arm, sft_dir), ensure_ascii=False))
        return 0
    env = s.load_env()
    if not (env.get("VLLM_BASE_URL") and env.get("VLLM_MODEL")):
        print("VLLM_BASE_URL·VLLM_MODEL이 비어 있다(.env 또는 환경 변수). --dry-run으로 프롬프트만 볼 수 있다", file=sys.stderr)
        return 2
    names = [env["VLLM_MODEL"], *([a.adapter_model] if a.adapter_model else [])]
    if not a.allow_external and any(EXTERNAL.match(n) for n in names):
        print(f"외부 모델로 보인다({', '.join(n for n in names if EXTERNAL.match(n))}). 승인 없이 부르지 않는다", file=sys.stderr)
        return 3
    base = s.OpenAICompatClient(env["VLLM_BASE_URL"], env["VLLM_MODEL"], env.get("VLLM_API_KEY"), structured=a.structured)
    adapter = s.OpenAICompatClient(env["VLLM_BASE_URL"], a.adapter_model, env.get("VLLM_API_KEY"),
                                   structured=a.structured) if a.adapter_model else None
    out = compare(a.split, arms, base, adapter, a.limit, sft_dir=sft_dir, mlflow=a.mlflow, policy=a.policy)
    stem = ROOT / "data" / "eval" / f"sft_compare_{a.split.replace('/', '-')}_p{a.policy.replace('.', '')}" \
        f"{'' if a.structured == 'off' else '_' + a.structured}_{date.today():%Y%m%d}"
    stem.with_suffix(".json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    stem.with_suffix(".md").write_text(to_markdown(a.split, out["rows"], out["rules_v3_reference"], a.policy), encoding="utf-8", newline="\n")
    print("저장:", stem.with_suffix(".json").relative_to(ROOT).as_posix(), "·", stem.with_suffix(".md").name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
