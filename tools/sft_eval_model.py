"""SFT 분할(시험용·교차 검증 겹)에서 모델을 잰다. 미세조정 전 베이스 모델과 어댑터를 같은 방법으로 비교하려는 도구다.

- 모델 호출: OpenAI 호환 `/chat/completions`(vLLM·RunPod). 주소·모델·키는 환경 변수 `VLLM_BASE_URL`·`VLLM_MODEL`·`VLLM_API_KEY`
  (없으면 저장소 `.env`)에서 읽는다. 값은 출력·파일에 남기지 않는다(모델 이름만 남긴다)
- 채점: 모델 출력 JSON → 평가기 예측 모양으로 바꿔 팀 평가기 `evaluate_records`(정책 1.1.0)로 잰다. 근거 문구(raw_text)는
  입력 문장에서 찾아 위치를 붙인다(못 찾으면 위치 없음 → 근거 불일치로 부분 일치). 논리(AND/OR) 지표는 내지 않는다
- `--oracle`: 모델 대신 정답(assistant 문자열)을 그대로 예측으로 쓴다. 변환·채점 경로 점검용(점수 상한)
- 출력: `data/eval/sft_<label>_<split>_<날짜>.json`. `--mlflow`면 로컬 MLflow(`MLFLOW_TRACKING_URI`, 기본 http://127.0.0.1:5000)에도 남긴다

사용: python tools/sft_eval_model.py --split test --label base [--limit 3] [--mlflow]
      python tools/sft_eval_model.py --split cv/fold_0/eval --oracle
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_baseline_v11 as cb  # noqa: E402
import evaluate_condition_pipeline_v11 as ev  # noqa: E402

SFT = ROOT / "data" / "sft" / "conditions_v1"
ENV_KEYS = ("VLLM_BASE_URL", "VLLM_MODEL", "VLLM_API_KEY")


def load_env(env_file: Path = ROOT / ".env") -> dict[str, str]:
    """필요한 세 키만 읽는다. 다른 키는 보지 않는다."""
    out = {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() in ENV_KEYS and k.strip() not in out and v.strip():
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


class OpenAICompatClient:
    def __init__(self, base_url: str, model: str, api_key: str | None = None, timeout_s: float = 120, max_tokens: int = 1024):
        self.url, self.model, self.key, self.timeout, self.max_tokens = base_url.rstrip("/") + "/chat/completions", model, api_key, timeout_s, max_tokens

    def __repr__(self) -> str:  # 주소·키를 남기지 않는다
        return f"OpenAICompatClient(model={self.model!r})"

    def complete(self, messages: list[dict]) -> str:
        body = json.dumps({"model": self.model, "messages": messages, "temperature": 0, "max_tokens": self.max_tokens}).encode()
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        req = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:  # noqa: S310 (설정한 주소만)
            return json.loads(r.read())["choices"][0]["message"]["content"] or ""


def parse_output(text: str) -> list[dict] | None:
    """모델 출력에서 {"conditions": [...]}를 꺼낸다. 코드 울타리·앞뒤 설명은 무시한다. 실패하면 None."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(t[start:end + 1])
    except json.JSONDecodeError:
        return None
    conds = obj.get("conditions") if isinstance(obj, dict) else None
    return [c for c in conds if isinstance(c, dict)] if isinstance(conds, list) else None


def to_predictions(notice_id: str, source_text: str, source_field: str, conditions: list[dict]) -> list[dict]:
    out, used = [], {}
    for i, c in enumerate(conditions):
        quote = str(c.get("raw_text") or "")
        at = source_text.find(quote, used.get(quote, 0)) if quote else -1
        if at < 0 and quote:
            at = source_text.find(quote)
        ref = {"start_char": at, "end_char": at + len(quote)} if at >= 0 else None
        if ref:
            used[quote] = ref["end_char"]
        field = c.get("field")
        out.append({"condition_id": f"SFT:{notice_id}:{i}", "notice_id": notice_id, "condition_type": c.get("condition_type"),
                    "category_id": c.get("category"), "field": field, "operator": c.get("operator"), "value": c.get("value"),
                    "unit": c.get("unit"), "raw_text": quote,
                    "source": {"source_field": source_field if ref else None, "location": ref, "evidence_text": quote}})
    return out


def run(split: str, client=None, oracle: bool = False, limit: int | None = None, sft_dir: Path = SFT) -> dict:
    examples = ev.read_jsonl(sft_dir / f"{split}.jsonl")[:limit or None]
    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    gold_dir = ROOT / cfg["gold_dir"]
    pre = ev.preflight(gold_dir, ROOT / cfg["condition_predictions"], ROOT / cfg["logic_predictions"])
    pre["errors"] = cb.portable_component_errors(pre["errors"], gold_dir)
    ids = {e["metadata"]["notice_id"] for e in examples}
    gold = [r for r in ev.read_jsonl(gold_dir / "reviewed_condition_gold.jsonl") if r["notice_id"] in ids]
    logic = [r for r in ev.read_jsonl(gold_dir / "reviewed_logic_gold.jsonl") if r["notice_id"] in ids]
    by_id = {r["notice_id"]: r for r in gold}
    preds, failures, latencies = [], [], []
    for e in examples:
        nid = e["metadata"]["notice_id"]
        msgs = e["messages"][:2]
        if oracle:
            text = e["messages"][2]["content"]
        else:
            t0 = time.perf_counter()
            try:
                text = client.complete(msgs)
            except Exception as exc:  # 네트워크·서버 오류는 그 공고를 실패로 세고 계속한다
                failures.append({"notice_id": nid, "reason": type(exc).__name__})
                continue
            finally:
                latencies.append(time.perf_counter() - t0)
        conds = parse_output(text)
        if conds is None:
            failures.append({"notice_id": nid, "reason": "JSON_PARSE"})
            continue
        g = by_id[nid]
        preds += to_predictions(nid, g["source_text"], g["source_field"], conds)
    result = ev.evaluate_records(gold, logic, preds, [])
    model = "oracle(정답 그대로)" if oracle else getattr(client, "model", "unknown")
    summary = cb.summarize(result, pre, f"SFT {split} · {model} · 예측 {len(preds)}개", with_logic=False)
    lat = sorted(latencies)
    summary["sft"] = {"split": split, "model": model, "examples": len(examples), "failures": failures,
                      "parse_ok_rate": round(1 - len(failures) / len(examples), 4) if examples else None,
                      "latency_s": {"p50": round(lat[len(lat) // 2], 3), "max": round(lat[-1], 3)} if lat else None}
    return summary


def log_mlflow(summary: dict, label: str) -> None:
    import mlflow  # 선택 의존성

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "http://127.0.0.1:5000"))
    mlflow.set_experiment("sft-conditions")
    m = summary["common"]["micro"]
    with mlflow.start_run(run_name=f"{label}:{summary['sft']['split']}"):
        mlflow.log_params({"label": label, "split": summary["sft"]["split"], "model": summary["sft"]["model"],
                           "policy_version": summary["policy_version"]})
        mlflow.log_metrics({k: float(m[k]) for k in ("precision", "recall", "f1") if m.get(k) is not None}
                           | {"parse_ok_rate": float(summary["sft"]["parse_ok_rate"] or 0)})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", default="test", help="test, train_all, cv/fold_<k>/eval")
    ap.add_argument("--label", default="base", help="결과 이름(base, qlora-r16 등)")
    ap.add_argument("--oracle", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--mlflow", action="store_true")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    client = None
    if not a.oracle:
        env = load_env()
        if not (env.get("VLLM_BASE_URL") and env.get("VLLM_MODEL")):
            print("VLLM_BASE_URL·VLLM_MODEL이 비어 있다(.env 또는 환경 변수). --oracle로 경로만 점검할 수 있다", file=sys.stderr)
            return 2
        client = OpenAICompatClient(env["VLLM_BASE_URL"], env["VLLM_MODEL"], env.get("VLLM_API_KEY"))
    s = run(a.split, client, a.oracle, a.limit)
    label = "oracle" if a.oracle else a.label
    out = a.out or ROOT / "data" / "eval" / f"sft_{label}_{a.split.replace('/', '-')}_{date.today():%Y%m%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if a.mlflow:
        log_mlflow(s, label)
    m = s["common"]["micro"]
    print(json.dumps({"out": out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else str(out),
                      "f1": m.get("f1"), "precision": m.get("precision"), "recall": m.get("recall"),
                      "parse_ok_rate": s["sft"]["parse_ok_rate"], "failures": len(s["sft"]["failures"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
