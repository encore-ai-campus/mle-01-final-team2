"""조건 추출기 QLoRA 학습: Qwen 소형 지시 모델 + 4비트 양자화 + LoRA 어댑터(기초 설계 §6.1·§6.2, 데이터 카드 sft-conditions-1).

GPU(RunPod)에서 돈다. 안내: docs/guides/GUIDE_Qwen_QLoRA_학습_v0.1.md. 사용자 결정(2026-11-30, 팀 검토 전): 기본 하이퍼파라미터·데이터 선택.

- 데이터: data/sft/conditions_v2(기본). messages(system·user·assistant)를 prompt(system·user)·completion(assistant)으로 바꿔
  **답(조건 JSON) 부분에만 손실**을 건다(TRL prompt-completion, completion_only_loss)
- --train:
    train_all          사람이 검수한 정답 24건(최종 어댑터)
    train_plus_silver  정답 24 + 은 라벨 24(비교 실험용. 은 라벨은 사람 검수 전이라 결과를 따로 적는다)
    train_plus_silver2      정답 24 + 은 라벨 1차 24 + 2차(규칙이 못 잡는 필드 우선, 2026-11-30)
    train_plus_silver2_syn  위 + 합성 변형(정답 학습 공고의 숫자·지역만 바꿈, tools/sft_synthetic_variants.py)
    fold0..fold3       교차 검증 학습 18건, 검증 6건으로 eval loss를 잰다(하이퍼파라미터 고르기)
- **시험 6건(manifest의 split.test)이 학습·검증에 하나라도 섞이면 멈춘다.** 시험 셋은 마지막 비교에만 쓴다
- 산출: --out(기본 outputs/sft/<이름>)에 어댑터·토크나이저·run_manifest.json(베이스 모델, 데이터 SHA-256, 하이퍼파라미터,
  라이브러리 버전, GPU, 손실). outputs/는 git에 올리지 않는다
- 채점은 여기서 하지 않는다. vLLM에 어댑터를 올리고 tools/sft_compare_models.py(qlora 팔)로 base와 같은 시험 셋에서 비교한다
- 비밀 값: Qwen 공개 가중치는 토큰이 필요 없다. 필요하면 HF_TOKEN 환경 변수만 쓰고 출력·파일에 남기지 않는다

사용(로컬, GPU 없이 데이터만 점검):
    python tools/sft_train_qlora.py --base-model <허깅페이스 모델 ID> --dry-run
학습(RunPod):
    python tools/sft_train_qlora.py --base-model <모델 ID> --train fold0      # 하이퍼파라미터 고르기
    python tools/sft_train_qlora.py --base-model <모델 ID> --train train_all  # 최종 어댑터
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "sft" / "conditions_v2"
GUARD_DATA = ROOT / "data" / "sft" / "guard_v1"  # 2026-12-21 가드 점검 LoRA(tools/build_guard_sft.py)
OUT = ROOT / "outputs" / "sft"
TRAIN_CHOICES = ("train_all", "train_plus_silver", "train_plus_silver2", "train_plus_silver2_syn", "fold0", "fold1", "fold2", "fold3")
SEED = 20261129


# ---------- GPU 없이 도는 부분(시험 대상) ----------

def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def split_files(data_dir: Path, train: str) -> tuple[Path, Path | None]:
    """학습 파일과 검증 파일(교차 검증 겹만). train_all·train_plus_silver는 검증 없음(시험 셋은 여기서 쓰지 않는다)."""
    if train == "train_all" or train.startswith("train_plus_"):
        return data_dir / f"{train}.jsonl", None
    if train.startswith("fold") and train[4:].isdigit():
        d = data_dir / "cv" / f"fold_{train[4:]}"
        return d / "train.jsonl", d / "eval.jsonl"
    raise ValueError(f"알 수 없는 --train {train}")


def test_ids(data_dir: Path) -> set[str]:
    return set(json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))["split"]["test"])


def check_no_test_leak(rows: list[dict], forbidden: set[str], what: str) -> None:
    leaked = sorted({r.get("metadata", {}).get("notice_id") for r in rows} & forbidden)
    if leaked:
        raise SystemExit(f"{what}에 시험 공고가 섞였다({len(leaked)}건): {', '.join(leaked)}. 시험 셋은 학습에 쓰지 않는다")


def to_prompt_completion(row: dict) -> dict:
    """messages → TRL 대화형 prompt-completion. 마지막 assistant 하나가 답이다. metadata는 버린다."""
    msgs = row["messages"]
    if not msgs or msgs[-1]["role"] != "assistant":
        raise ValueError(f"마지막 메시지가 assistant가 아니다: {row.get('metadata', {}).get('notice_id')}")
    if any(m["role"] == "assistant" for m in msgs[:-1]):
        raise ValueError("assistant가 여러 번 나온다(한 번만 지원)")
    json.loads(msgs[-1]["content"])  # 답이 JSON인지 미리 확인
    return {"prompt": [{"role": m["role"], "content": m["content"]} for m in msgs[:-1]],
            "completion": [{"role": "assistant", "content": msgs[-1]["content"]}]}


def gold_ids(data_dir: Path) -> set[str]:
    return {r["metadata"]["notice_id"] for r in read_jsonl(data_dir / "train_all.jsonl")}


def prepare(data_dir: Path, train: str) -> dict:
    """학습·검증 예시를 만들고 누수·형식을 점검한다. 숫자만 담은 요약도 돌려준다."""
    train_path, eval_path = split_files(data_dir, train)
    forbidden = test_ids(data_dir)
    tr = read_jsonl(train_path)
    check_no_test_leak(tr, forbidden, "학습 데이터")
    check_no_test_leak([{"metadata": {"notice_id": r["metadata"]["synthetic_of"]}} for r in tr if r["metadata"].get("synthetic_of")],
                       forbidden, "합성 변형의 원본")
    ev = read_jsonl(eval_path) if eval_path else []
    check_no_test_leak(ev, forbidden, "검증 데이터")
    overlap = {r["metadata"]["notice_id"] for r in tr} & {r["metadata"]["notice_id"] for r in ev}
    if overlap:
        raise SystemExit(f"학습과 검증에 같은 공고가 있다: {sorted(overlap)}")
    golds = gold_ids(data_dir)
    chars = [sum(len(m["content"]) for m in r["messages"]) for r in tr + ev]
    summary = {
        "train_file": str(train_path.relative_to(ROOT)).replace("\\", "/"), "train_sha256": sha256(train_path),
        "eval_file": str(eval_path.relative_to(ROOT)).replace("\\", "/") if eval_path else None,
        "eval_sha256": sha256(eval_path) if eval_path else None,
        "n_train": len(tr), "n_eval": len(ev),
        "n_train_gold": sum(r["metadata"]["notice_id"] in golds for r in tr),
        "n_train_silver": sum(r["metadata"].get("label_source") == "SILVER_AI_ADJUDICATED" for r in tr),
        "n_train_synthetic": sum(r["metadata"].get("label_source") == "SYNTHETIC_FROM_GOLD" for r in tr),
        "n_train_other": sum(r["metadata"]["notice_id"] not in golds and not r["metadata"].get("label_source") for r in tr),
        "n_conditions_train": sum(r["metadata"].get("condition_count", 0) for r in tr),
        "max_chars": max(chars) if chars else 0, "test_notices_excluded": len(forbidden),
    }
    return {"train": [to_prompt_completion(r) for r in tr], "eval": [to_prompt_completion(r) for r in ev], "summary": summary}


def prepare_guard(data_dir: Path) -> dict:
    """가드 점검 데이터(train·eval)를 읽고 해시·시험 누수를 점검한다(재학습 계획 v0.1)."""
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format_version") != "sft-guard-1":
        raise ValueError("가드 데이터 매니페스트가 아니다(tools/build_guard_sft.py로 만든다)")
    rows = {}
    for name in ("train", "eval"):
        p = data_dir / f"{name}.jsonl"
        if hashlib.sha256(p.read_bytes()).hexdigest() != manifest["sha256"][p.name]:
            raise ValueError(f"데이터 해시 불일치: {p.name}")
        rows[name] = [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip()]
    forbidden = set(manifest["test_ids"])
    test_sets = set(manifest["splits"]["test_a"]) | {n for n in manifest.get("source_sets", []) if n >= manifest["splits"]["test_b_from"]}
    for name, rs in rows.items():
        bad = [r["metadata"]["id"] for r in rs if r["metadata"]["id"] in forbidden or r["metadata"].get("set") in test_sets]
        if bad:
            raise SystemExit(f"{name}에 시험 세트 문장이 섞였다({len(bad)}건): {', '.join(bad[:5])}")
    tr, ev = rows["train"], rows["eval"]
    chars = [sum(len(m["content"]) for m in r["messages"]) for r in tr + ev]
    summary = {"train_file": str((data_dir / "train.jsonl").relative_to(ROOT)).replace("\\", "/") if data_dir.is_relative_to(ROOT) else str(data_dir / "train.jsonl"),
               "train_sha256": manifest["sha256"]["train.jsonl"], "eval_sha256": manifest["sha256"]["eval.jsonl"],
               "n_train": len(tr), "n_eval": len(ev), "stats": manifest["stats"], "test_a_excluded": len(forbidden),
               "max_chars": max(chars) if chars else 0}
    # 운영은 Qwen3.5 생각 모드를 끄고 부른다(enable_thinking=false). 학습 예시도 같은 템플릿으로 만든다(TRL 예시별 chat_template_kwargs)
    off = {"chat_template_kwargs": {"enable_thinking": False}}
    return {"train": [to_prompt_completion(r) | off for r in tr], "eval": [to_prompt_completion(r) | off for r in ev], "summary": summary}


def _warmup_steps(n_train: int, a) -> int:
    """warmup 10%를 step 수로 바꾼다(Transformers 5.x의 SFTConfig는 warmup_ratio를 받지 않는다, 2026-12-21 가드 학습에서 확인)."""
    import math
    steps = math.ceil(n_train / (a.batch * a.grad_accum)) * a.epochs
    return max(1, math.ceil(steps * 0.1))


def run_name(base_model: str, train: str, r: int) -> str:
    short = base_model.rstrip("/").split("/")[-1].lower().replace(".", "_")
    return f"qwen-cond-{short}-{train}-r{r}"


# ---------- GPU에서 도는 부분 ----------

def _versions() -> dict:
    out = {"python": platform.python_version()}
    for m in ("torch", "transformers", "peft", "trl", "bitsandbytes", "accelerate", "datasets"):
        try:
            out[m] = __import__(m).__version__
        except Exception:  # noqa: BLE001 — 없는 패키지는 기록만 비운다
            out[m] = None
    return out


def token_lengths(base_model: str, rows: list[dict]) -> list[int]:
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(base_model)
    return [len(tok.apply_chat_template(r["prompt"] + r["completion"], tokenize=True)) for r in rows]


def train(a: argparse.Namespace, prep: dict, out: Path) -> dict:
    import torch
    from datasets import Dataset
    from peft import LoraConfig, prepare_model_for_kbit_training
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        set_seed,
    )
    from trl import SFTConfig, SFTTrainer

    if not torch.cuda.is_available():
        raise SystemExit("GPU가 없다. 학습은 RunPod GPU에서 돌린다(로컬은 --dry-run)")
    set_seed(a.seed)
    bf16 = torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if bf16 else torch.float16
    tok = AutoTokenizer.from_pretrained(a.base_model)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        a.base_model, torch_dtype=dtype, device_map="auto",
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=dtype,
                                               bnb_4bit_use_double_quant=True))
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    peft_config = LoraConfig(r=a.r, lora_alpha=a.alpha, lora_dropout=a.dropout, bias="none", task_type="CAUSAL_LM",
                             target_modules="all-linear")
    has_eval = bool(prep["eval"])
    args = SFTConfig(
        output_dir=str(out), num_train_epochs=a.epochs, per_device_train_batch_size=a.batch,
        gradient_accumulation_steps=a.grad_accum, learning_rate=a.lr, lr_scheduler_type="cosine", warmup_steps=_warmup_steps(len(prep["train"]), a),
        logging_steps=1, save_strategy="no", eval_strategy="epoch" if has_eval else "no", per_device_eval_batch_size=1,
        bf16=bf16, fp16=not bf16, gradient_checkpointing=True, max_length=a.max_length, completion_only_loss=True,
        seed=a.seed, report_to="none")
    trainer = SFTTrainer(model=model, args=args, processing_class=tok, peft_config=peft_config,
                         train_dataset=Dataset.from_list(prep["train"]),
                         eval_dataset=Dataset.from_list(prep["eval"]) if has_eval else None)
    t0 = time.time()
    result = trainer.train()
    elapsed = time.time() - t0
    trainer.model.save_pretrained(str(out))
    tok.save_pretrained(str(out))
    logs = trainer.state.log_history
    return {
        "train_loss": round(result.training_loss, 4), "seconds": round(elapsed, 1),
        "eval_loss_by_epoch": [round(x["eval_loss"], 4) for x in logs if "eval_loss" in x],
        "loss_curve": [round(x["loss"], 4) for x in logs if "loss" in x],
        "gpu": torch.cuda.get_device_name(0), "bf16": bf16,
        "peak_gpu_mem_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
    }


def log_mlflow(name: str, params: dict, metrics: dict, out: Path, experiment: str = "sft-conditions-qlora") -> None:
    import mlflow

    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=name):
        mlflow.log_params({k: v for k, v in params.items() if not isinstance(v, (dict, list))})
        mlflow.log_metrics({k: v for k, v in metrics.items() if isinstance(v, (int, float)) and not isinstance(v, bool)})
        for i, v in enumerate(metrics.get("eval_loss_by_epoch", []), 1):
            mlflow.log_metric("eval_loss", v, step=i)
        mlflow.log_artifact(str(out / "run_manifest.json"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="조건 추출기 QLoRA 학습(Qwen 소형)")
    ap.add_argument("--base-model", required=True, help="허깅페이스 모델 ID 또는 로컬 경로(지시 모델). 크기는 팀이 정한다")
    ap.add_argument("--task", choices=("conditions", "guard"), default="conditions",
                    help="guard: 가드 점검 LoRA(data/sft/guard_v1, --train 무시). 권장 --epochs 2 --lr 1e-4 --max-length 1536 --grad-accum 8")
    ap.add_argument("--data", type=Path, help="기본: conditions는 data/sft/conditions_v2, guard는 data/sft/guard_v1")
    ap.add_argument("--train", choices=TRAIN_CHOICES, default="train_all")
    ap.add_argument("--out", type=Path, help="기본 outputs/sft/<이름>")
    ap.add_argument("--epochs", type=float, default=4)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--r", type=int, default=16, help="LoRA 차수. vLLM 기본 --max-lora-rank가 16이라 넘기면 서빙 때 올려야 한다")
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument("--dropout", type=float, default=0.05)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--grad-accum", type=int, default=4)
    ap.add_argument("--max-length", type=int, default=4096, help="토큰. 넘는 예시는 잘리므로 --dry-run --tokens로 먼저 본다")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--dry-run", action="store_true", help="데이터 변환·누수 점검만(모델을 받지 않는다)")
    ap.add_argument("--tokens", action="store_true", help="--dry-run에서 토크나이저만 받아 토큰 길이를 잰다(transformers 필요)")
    ap.add_argument("--mlflow", action="store_true", help="MLflow에 파라미터·손실을 남긴다(MLFLOW_TRACKING_URI)")
    a = ap.parse_args(argv)

    guard = a.task == "guard"
    data_dir = a.data or (GUARD_DATA if guard else DATA)
    if guard:
        prep = prepare_guard(data_dir)
        short = a.base_model.rstrip("/").split("/")[-1].lower().replace(".", "_")
        name = f"qwen-guard-{short}-r{a.r}"
        s = prep["summary"]
        print(f"[{name}] 학습 {s['n_train']}건 · 검증 {s['n_eval']}건 · 시험 A {s['test_a_excluded']}건 제외 · 최대 {s['max_chars']}자 · {s['stats']['train']}")
        return _run(a, prep, name, s, guard=True)
    prep = prepare(data_dir, a.train)
    name = run_name(a.base_model, a.train, a.r)
    s = prep["summary"]
    print(f"[{name}] 학습 {s['n_train']}건(정답 {s['n_train_gold']}·은 {s['n_train_silver']}·합성 {s['n_train_synthetic']}) · 조건 {s['n_conditions_train']}개 · "
          f"검증 {s['n_eval']}건 · 시험 {s['test_notices_excluded']}건 제외 · 최대 {s['max_chars']}자")
    return _run(a, prep, name, s, guard=False)


def _run(a: argparse.Namespace, prep: dict, name: str, s: dict, guard: bool) -> int:
    if a.dry_run:
        if a.tokens:
            lens = token_lengths(a.base_model, prep["train"] + prep["eval"])
            over = sum(x > a.max_length for x in lens)
            print(f"토큰 최대 {max(lens)} · 평균 {sum(lens) // len(lens)} · --max-length {a.max_length} 넘음 {over}건")
            if over:
                return 1
        print("dry-run: 모델을 받지 않았다")
        return 0

    out = a.out or OUT / name
    out.mkdir(parents=True, exist_ok=True)
    params = {"base_model": a.base_model, "task": a.task, "train": "guard_v1" if guard else a.train, "epochs": a.epochs, "lr": a.lr, "r": a.r, "alpha": a.alpha,
              "dropout": a.dropout, "batch": a.batch, "grad_accum": a.grad_accum, "max_length": a.max_length, "seed": a.seed,
              "quant": "nf4-double", "target_modules": "all-linear", "loss": "completion_only"}
    metrics = train(a, prep, out)
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")  # noqa: UP017 (RunPod 파이썬 3.10 호환)
    manifest = {"name": name, "created_at": created,
                "status": "사용자 결정(2026-12-21 가드 재학습 계획 v0.1)" if guard else "사용자 결정(2026-11-30, 팀 검토 전)",
                "params": params, "data": s, "metrics": metrics,
                "versions": _versions(), "format_version": "sft-guard-1" if guard else "sft-conditions-1",
                "serve": f"vllm serve {a.base_model} --enable-lora --lora-modules {name}={out.name} --max-lora-rank {max(16, a.r)}"}
    (out / "run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"끝: 손실 {metrics['train_loss']} · {metrics['seconds']}초 · 검증 손실 {metrics['eval_loss_by_epoch']} → {out}")
    if a.mlflow:
        log_mlflow(name, params, metrics, out, "sft-guard-qlora" if guard else "sft-conditions-qlora")
    return 0


if __name__ == "__main__":
    sys.exit(main())
