"""SFT 분할(시험용·교차 검증 겹)에서 모델을 잰다. 미세조정 전 베이스 모델과 어댑터를 같은 방법으로 비교하려는 도구다.

- 모델 호출: OpenAI 호환 `/chat/completions`(vLLM·RunPod). 주소·모델·키는 환경 변수 `VLLM_BASE_URL`·`VLLM_MODEL`·`VLLM_API_KEY`
  (없으면 저장소 `.env`)에서 읽는다. 값은 출력·파일에 남기지 않는다(모델 이름만 남긴다)
- 채점: 모델 출력 JSON → 평가기 예측 모양으로 바꿔 팀 평가기 `evaluate_records`(정책 1.1.0)로 잰다. 근거 문구(raw_text)는
  입력 문장에서 찾아 위치를 붙인다(못 찾으면 위치 없음 → 근거 불일치로 부분 일치). 논리(AND/OR) 지표는 내지 않는다
- `--oracle`: 모델 대신 정답(assistant 문자열)을 그대로 예측으로 쓴다. 변환·채점 경로 점검용(점수 상한)
- `--fields`: 닫힌 필드 목록(configs/condition_field_map_v1.json)을 시스템 지시에 붙인다. `--fewshot k`: 학습 묶음
  (test → train_all, cv/fold_k/eval → 같은 겹 train)에서만 짧은 예시 k개를 넣는다. 평가 공고와 ID·원문이 같은 예시는 뺀다
- `--structured json_schema|guided_json|off`(기본 off, 측정 전): vLLM 구조화 출력으로 조건 목록 JSON 모양을 강제한다.
  json_schema는 `response_format`(vLLM 최근판·OpenAI 형식), guided_json은 요청 본문의 vLLM 확장 필드(옛 판, 0.10대까지).
  스키마는 SFT 학습 답 모양(`condition_output_schema`)이고, 학습 답 필드가 닫힌 목록 안이거나 `--fields`면 필드를 그 목록으로 묶는다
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
import condition_recall_analysis as ra  # noqa: E402
import evaluate_condition_pipeline_v11 as ev  # noqa: E402
import evaluate_conditions_easy as easy  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402
import region_canon as rc  # noqa: E402

SFT = ROOT / "data" / "sft" / "conditions_v1"
ENV_KEYS = ("VLLM_BASE_URL", "VLLM_MODEL", "VLLM_API_KEY")
STRUCTURED = ("off", "json_schema", "guided_json")
# SFT 학습 답(data/sft/conditions_v*)의 조건 모양. 유형·연산자는 schemas/conditions/condition-vocabularies-v1.schema.json,
# 단위는 학습 답에 나온 값. 값(value)은 문자열·수·참거짓·문자열 목록·BETWEEN의 {lower, upper}({value, inclusive})·null
CONDITION_TYPES = ["ELIGIBILITY", "EXCLUSION", "PREFERENCE", "UNCLASSIFIED"]
OPERATORS = ["EQ", "NEQ", "GT", "GTE", "LT", "LTE", "IN", "NOT_IN", "BETWEEN", "EXISTS", "NOT_EXISTS"]
UNITS = ["YEAR", "MONTH", "PERSON", "COUNT", "PERCENT", "KRW", "USD", "KRW_PER_COMPANY", "DUTY"]


def load_env(env_file: Path = ROOT / ".env") -> dict[str, str]:
    """필요한 세 키만 읽는다. 다른 키는 보지 않는다."""
    out = {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() in ENV_KEYS and k.strip() not in out and v.strip():
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def condition_output_schema(closed_fields: bool = True) -> dict:
    """SFT 답 {"conditions": [...]}의 JSON 스키마. closed_fields면 field·category를 닫힌 18개 목록(+미분류)으로 묶는다."""
    m = json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))
    names = list(m["fields"])
    nullable_str = {"type": ["string", "null"]}
    field = {"enum": [*names, None]} if closed_fields else nullable_str
    category = {"enum": [*names, "UNCLASSIFIED", None]} if closed_fields else nullable_str
    scalar = [{"type": "string"}, {"type": "number"}, {"type": "boolean"}, {"type": "null"}]
    bound = {"anyOf": [{"type": "object", "properties": {"value": {"type": ["number", "string"]}, "inclusive": {"type": "boolean"}},
                        "required": ["value", "inclusive"], "additionalProperties": False}, {"type": "null"}]}
    value = {"anyOf": [*scalar, {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "number"}]}},
                       {"type": "object", "properties": {"lower": bound, "upper": bound},  # BETWEEN
                        "required": ["lower", "upper"], "additionalProperties": False}]}
    cond = {"type": "object",
            "properties": {"condition_type": {"enum": CONDITION_TYPES}, "category": category, "field": field,
                           "operator": {"enum": [*OPERATORS, None]}, "value": value, "unit": {"enum": [*UNITS, None]},
                           "raw_text": {"type": "string"}},
            "required": ["condition_type", "category", "field", "operator", "value", "unit", "raw_text"],
            "additionalProperties": False}
    return {"type": "object", "properties": {"conditions": {"type": "array", "items": cond}},
            "required": ["conditions"], "additionalProperties": False}


def structured_body(mode: str, schema: dict) -> dict:
    """요청 본문에 더할 구조화 출력 필드. json_schema: response_format(vLLM 최근판·OpenAI), guided_json: vLLM 옛 확장 필드."""
    if mode == "json_schema":
        return {"response_format": {"type": "json_schema", "json_schema": {"name": "condition_list", "schema": schema, "strict": True}}}
    if mode == "guided_json":
        return {"guided_json": schema}
    if mode == "off":
        return {}
    raise ValueError(f"모르는 구조화 출력 방식: {mode} ({'|'.join(STRUCTURED)})")


def closed_fields_in(examples: list[dict]) -> bool:
    """학습 답의 field가 모두 닫힌 목록(또는 null) 안이면 True(conditions_v2). v1처럼 열린 이름이 있으면 False."""
    allowed = set(json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))["fields"]) | {None}
    for e in examples:
        try:
            conds = json.loads(e["messages"][2]["content"]).get("conditions", [])
        except (json.JSONDecodeError, IndexError, KeyError, AttributeError):
            continue
        if any(c.get("field") not in allowed for c in conds if isinstance(c, dict)):
            return False
    return True


class OpenAICompatClient:
    def __init__(self, base_url: str, model: str, api_key: str | None = None, timeout_s: float = 120, max_tokens: int = 1024,
                 structured: str = "off"):
        self.url, self.model, self.key, self.timeout, self.max_tokens = base_url.rstrip("/") + "/chat/completions", model, api_key, timeout_s, max_tokens
        structured_body(structured, {})  # 모르는 방식이면 여기서 멈춘다
        self.structured = structured

    def __repr__(self) -> str:  # 주소·키를 남기지 않는다
        return f"OpenAICompatClient(model={self.model!r}, structured={self.structured!r})"

    def request_body(self, messages: list[dict], schema: dict | None = None) -> dict:
        body = {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": self.max_tokens}
        if self.structured != "off":
            body |= structured_body(self.structured, schema or condition_output_schema())
        return body

    def complete(self, messages: list[dict], schema: dict | None = None) -> str:
        body = json.dumps(self.request_body(messages, schema), ensure_ascii=False).encode("utf-8")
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


# ----------------------------------------------------------------------------- 프롬프트 보강(재현율 계획 4번)
def fields_hint() -> str:
    """닫힌 필드 목록(configs/condition_field_map_v1.json, 사용자 결정 2026-11-29·팀 검토 전)을 시스템 지시에 붙일 글."""
    m = json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))
    lines = [f"- {f}: {spec['desc']}" for f, spec in m["fields"].items()]
    return (f"\n\nfield와 category는 아래 목록의 이름만 쓴다. 맞는 것이 없으면 {m['default']}로 둔다.\n" + "\n".join(lines))


def shot_pool(split: str, sft_dir: Path = SFT) -> Path | None:
    """예시를 뽑을 학습 묶음. 시험(test)은 train_all, 교차 검증 eval은 같은 겹의 train. 그 밖에는 없다."""
    if split == "test":
        return sft_dir / "train_all.jsonl"
    m = re.fullmatch(r"cv/fold_(\d+)/eval", split)
    return sft_dir / f"cv/fold_{m[1]}/train.jsonl" if m else None


def _closed_target(content: str) -> str:
    fm = ra.field_map()
    obj = json.loads(content)
    for c in obj.get("conditions", []):
        if c.get("field"):
            c["field"] = c["category"] = fm.get(c["field"], fm["__default__"])
    return json.dumps(obj, ensure_ascii=False)


def pick_shots(pool: list[dict], k: int, held_ids: set[str], held_texts: set[str], max_chars: int = 1200) -> list[dict]:
    """짧고 조건이 2개 이상인 학습 예시 k개(결정적). 평가 공고와 ID·원문이 같은 것은 뺀다."""
    cands = [e for e in pool if e["metadata"]["notice_id"] not in held_ids and e["messages"][1]["content"] not in held_texts
             and e["metadata"].get("condition_count", 0) >= 2 and len(e["messages"][1]["content"]) <= max_chars]
    return sorted(cands, key=lambda e: (len(e["messages"][1]["content"]), e["metadata"]["notice_id"]))[:k]


def build_messages(e: dict, shots: list[dict], with_fields: bool) -> list[dict]:
    system = e["messages"][0]["content"] + (fields_hint() if with_fields else "")
    msgs = [{"role": "system", "content": system}]
    for s in shots:
        answer = s["messages"][2]["content"]
        msgs += [{"role": "user", "content": s["messages"][1]["content"]},
                 {"role": "assistant", "content": _closed_target(answer) if with_fields else answer}]
    return msgs + [e["messages"][1]]


def run(split: str, client=None, oracle: bool = False, limit: int | None = None, sft_dir: Path = SFT,
        with_fields: bool = False, fewshot: int = 0, policy: str = "1.1.0") -> dict:
    examples = ev.read_jsonl(sft_dir / f"{split}.jsonl")[:limit or None]
    shots: list[dict] = []
    if fewshot:
        pool = shot_pool(split, sft_dir)
        if pool is None:
            raise ValueError(f"{split}에는 예시를 뽑을 학습 묶음이 없다(test 또는 cv/fold_<k>/eval만)")
        shots = pick_shots(ev.read_jsonl(pool), fewshot, {e["metadata"]["notice_id"] for e in examples},
                           {e["messages"][1]["content"] for e in examples})
    cfg = json.loads(ev.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    gold_dir = ROOT / cfg["gold_dir"]
    pre = ev.preflight(gold_dir, ROOT / cfg["condition_predictions"], ROOT / cfg["logic_predictions"])
    pre["errors"] = cb.portable_component_errors(pre["errors"], gold_dir)
    if policy == "1.2.0":  # 정답 v1.2 + 예측 정규화(tools/evaluate_conditions_v12.py)
        gold_dir = v12.GOLD_DIR
    elif policy != "1.1.0":
        raise ValueError(f"모르는 채점 정책: {policy}")
    sft_manifest = sft_dir / "manifest.json"
    if sft_manifest.exists():
        source = json.loads(sft_manifest.read_text(encoding="utf-8")).get("source", {})
        expected = source.get("gold_sha256")
        if expected and ev.digest(gold_dir / "reviewed_condition_gold.jsonl") != expected:
            pre["errors"].append("SFT_GOLD_HASH_MISMATCH")
    ids = {e["metadata"]["notice_id"] for e in examples}
    gold = [r for r in ev.read_jsonl(gold_dir / "reviewed_condition_gold.jsonl") if r["notice_id"] in ids]
    logic = [r for r in ev.read_jsonl(gold_dir / "reviewed_logic_gold.jsonl") if r["notice_id"] in ids]
    by_id = {r["notice_id"]: r for r in gold}
    structured = "off" if oracle else getattr(client, "structured", "off")
    schema = None
    if structured != "off":  # 학습 답 모양에 맞춘다: 시험·검증은 학습 묶음, 그 밖은 같은 분할의 답으로 필드가 닫혔는지 본다
        pool = shot_pool(split, sft_dir)
        closed = with_fields or closed_fields_in(ev.read_jsonl(pool) if pool and pool.exists() else examples)
        schema = condition_output_schema(closed)
    preds, failures, latencies = [], [], []
    for e in examples:
        nid = e["metadata"]["notice_id"]
        msgs = build_messages(e, shots, with_fields)
        if oracle:
            text = e["messages"][2]["content"]
        else:
            t0 = time.perf_counter()
            try:
                text = client.complete(msgs, schema) if schema is not None else client.complete(msgs)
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
    if policy == "1.2.0":
        preds = v12.normalize_predictions(preds, {r["notice_id"]: r["source_text"] for r in gold})
        gold, preds = rc.canon_gold(gold), rc.canon_preds(preds)
    result = ev.evaluate_records(gold, logic, preds, [])
    model = "oracle(정답 그대로)" if oracle else getattr(client, "model", "unknown")
    summary = cb.summarize(result, pre, f"SFT {split} · {model} · 예측 {len(preds)}개", with_logic=False)
    summary["policy_version"] = policy
    summary["easy"] = easy.score_easy(gold, preds)  # 참고 점수(필드 있음 판정). 공식 점수는 위 엄격 micro
    lat = sorted(latencies)
    summary["sft"] = {"split": split, "model": model, "examples": len(examples), "failures": failures,
                      "parse_ok_rate": round(1 - len(failures) / len(examples), 4) if examples else None,
                      "latency_s": {"p50": round(lat[len(lat) // 2], 3), "max": round(lat[-1], 3)} if lat else None,
                      "structured": structured,
                      "schema_fields": None if schema is None else ("closed" if "enum" in schema["properties"]["conditions"]["items"]["properties"]["field"] else "open"),
                      "prompt": {"fields_hint": with_fields, "fewshot": len(shots),
                                 "shot_notice_ids": [s["metadata"]["notice_id"] for s in shots]}}
    if with_fields:  # 닫힌 목록으로 답하게 했으니 정답도 같은 목록으로 바꾼 진단 점수를 함께 낸다(공식 점수는 위 micro)
        g, p = ra.normalize(gold, preds, n1=True, n3=True)
        summary["sft"]["diagnostic_N1_N3"] = ra.causes(g, logic, p, rare=set())["micro"]
    return summary


def log_mlflow(summary: dict, label: str) -> None:
    import mlflow  # 선택 의존성

    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "http://127.0.0.1:5000"))
    mlflow.set_experiment("sft-conditions")
    m = summary["common"]["micro"]
    with mlflow.start_run(run_name=f"{label}:{summary['sft']['split']}"):
        mlflow.log_params({"label": label, "split": summary["sft"]["split"], "model": summary["sft"]["model"],
                           "policy_version": summary["policy_version"], "structured": summary["sft"].get("structured", "off")})
        mlflow.log_metrics({k: float(m[k]) for k in ("precision", "recall", "f1") if m.get(k) is not None}
                           | {"parse_ok_rate": float(summary["sft"]["parse_ok_rate"] or 0)}
                           | {f"easy_{k}": float(v) for k, v in summary.get("easy", {}).items() if k in ("precision", "recall", "f1") and v is not None}
                           | ({"easy_age_f1": float(summary["easy"]["focus"]["f1"])} if (summary.get("easy") or {}).get("focus", {}).get("f1") is not None else {}))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", default="test", help="test, train_all, cv/fold_<k>/eval")
    ap.add_argument("--label", default="base", help="결과 이름(base, qlora-r16 등)")
    ap.add_argument("--oracle", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--mlflow", action="store_true")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--fields", action="store_true", help="닫힌 필드 목록을 시스템 지시에 붙인다(진단 점수 N1+N3도 낸다)")
    ap.add_argument("--fewshot", type=int, default=0, help="학습 묶음에서만 뽑은 예시 수")
    ap.add_argument("--policy", default="1.1.0", choices=("1.1.0", "1.2.0"), help="1.2.0이면 정답 v1.2·예측 정규화")
    ap.add_argument("--sft-dir", type=Path, default=SFT, help="SFT 묶음(정책 1.2.0이면 data/sft/conditions_v2 권장)")
    ap.add_argument("--structured", default="off", choices=STRUCTURED,
                    help="vLLM 구조화 출력. json_schema(최근판 response_format)·guided_json(옛 판 확장 필드)·off(기본, 측정 전)")
    a = ap.parse_args(argv)
    client = None
    if not a.oracle:
        env = load_env()
        if not (env.get("VLLM_BASE_URL") and env.get("VLLM_MODEL")):
            print("VLLM_BASE_URL·VLLM_MODEL이 비어 있다(.env 또는 환경 변수). --oracle로 경로만 점검할 수 있다", file=sys.stderr)
            return 2
        client = OpenAICompatClient(env["VLLM_BASE_URL"], env["VLLM_MODEL"], env.get("VLLM_API_KEY"), structured=a.structured)
    s = run(a.split, client, a.oracle, a.limit, sft_dir=a.sft_dir, with_fields=a.fields, fewshot=a.fewshot, policy=a.policy)
    label = ("oracle" if a.oracle else a.label) + ("-fields" if a.fields else "") + (f"-shot{a.fewshot}" if a.fewshot else "") \
        + ("" if a.oracle or a.structured == "off" else f"-{a.structured}")
    out = a.out or ROOT / "data" / "eval" / f"sft_{label}_{a.split.replace('/', '-')}_{date.today():%Y%m%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if a.mlflow:
        log_mlflow(s, label)
    m = s["common"]["micro"]
    print(json.dumps({"out": out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else str(out),
                      "f1": m.get("f1"), "precision": m.get("precision"), "recall": m.get("recall"),
                      "easy_f1": s["easy"]["f1"], "easy_age_f1": s["easy"]["focus"]["f1"],
                      "parse_ok_rate": s["sft"]["parse_ok_rate"], "structured": s["sft"]["structured"], "failures": len(s["sft"]["failures"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
