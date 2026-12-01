"""평가 결과를 MLflow에 남긴다. 사용자 결정(2026-11-28, 팀 검토 전): 우선 로컬 MLflow 서버, DagsHub(원격) 연결은 나중에 검토.

- 기록 주소는 `MLFLOW_TRACKING_URI`(또는 `--tracking-uri`)로 받는다. 기본은 로컬 서버 http://127.0.0.1:5000.
  DagsHub로 바꿀 때는 주소와 `MLFLOW_TRACKING_USERNAME`·`MLFLOW_TRACKING_PASSWORD`만 바꾼다(코드 그대로).
- 기초 설계 "평가 자동화"를 따른다: run마다 `log_param`(system_variant·schema_version 등), `log_metric`(지표·case_count),
  `set_tag`(baseline_role), `log_dict`(요약 전체와 사례별 지표). 사례 ID(공고 ID)를 고정해 run끼리 사례 단위로 비교한다.
- 평가 묶음(suite)
  - `extraction`: 개발용 정답 30건 조건 추출, 규칙 추출기 v1 고정 기준선(`tools/condition_baseline_v11.py`)
  - `extraction_queue`: 같은 정답으로 검수 큐 자동 후보(규칙·LLM)
  - 두 추출 묶음은 micro F1의 공고 단위 부트스트랩 95% 구간을 `f1_ci_low`·`f1_ci_high`로 같이 남긴다(`tools/eval_stats.py`)
  - `verdict`: 파일럿 라벨 B 대 서비스 판정 일치율(`tools/graphrag/pilot_verdict_eval.py`). 라벨이 로컬 전용이라 없으면 건너뛴다.
    라벨은 기록하지 않고 공고별 개수만 남긴다.
  - `retrieval`: 검색 평가셋 v1(일반 40·부정 8 질의, qrels) 대비 bm25·dense·rrf(`tools/retrieval_eval.py`).
    질의 임베딩에 `.env`의 OPEN_API를 쓴다(질의 48개, 비용 1센트 미만). 첨부 추출 엔진·정리층 스냅숏·색인 청크 수를
    param으로 남겨 추출본(builtin·kordoc)별 run을 나란히 비교한다. 색인 폴더는 RAG_INDEX_DIR로 바꿀 수 있다.
  - `crag`: 공고 질의 에이전트 CRAG(`tools/eval_crag.py`, 기본 v2·질의 48개 전부)의 근거 선별·거절 F1과 지연·토큰.
    모델은 MODELS_CONFIG(예: config/models.eval_openai.yaml, gpt-6-luna)로 정한다. 외부 모델 호출이 있어 기본 묶음에는
    넣지 않는다(`--suite crag`로만 돈다). 질의별 기록에서 답변 문장은 빼고 공고 ID·결과·토큰만 남긴다.
  - `crag_answer`: `crag`와 같은데 설명 모델까지 켠다(LLM_ALLOW_EXTERNAL_ANSWER=1, 외부 모델은 평가에서만).
    답이 근거에 맞는지(인용 비율·인용 공고 관련도·숫자 근거 비율·결과 보장 표현)를 코드로 센다(`tools/eval_crag.py` answer_score).
    답변 문장은 기록하지 않는다.
  - `guard`: 가드 레드팀(`tools/eval_guard.py`, data/eval/guard/v1). 모델 호출 없음. 범주별 차단율·대조군 오차단율·
    일어나면 안 되는 일 수. 사례별 기록에는 id·범주·결과만 남기고 문장은 뺀다.
- 원문·첨부·사용자 조건은 기록하지 않는다. DagsHub처럼 밖에 있는 서버로 바꾸기 전에 기록 내용을 팀과 다시 본다.

사용:
  uv sync --group eval
  .venv/Scripts/mlflow server --backend-store-uri sqlite:///data/mlflow/mlflow.db --artifacts-destination data/mlflow/artifacts --port 5000
  python tools/eval_mlflow.py                       # 전부
  python tools/eval_mlflow.py --suite extraction --role baseline
  python tools/eval_mlflow.py --dry-run             # MLflow 없이 무엇을 남길지 출력
  python tools/eval_mlflow.py --suite retrieval --label kordoc   # run 이름 끝에 붙는 구분 이름
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

EXPERIMENT = "jiwongak-eval"
DEFAULT_URI = "http://127.0.0.1:5000"
SUITES = ("extraction", "extraction_queue", "verdict", "retrieval", "crag", "crag_answer", "guard")
DEFAULT_SUITES = ("extraction", "extraction_queue", "verdict", "retrieval", "guard")  # crag는 외부 모델 비용이 있어 이름을 줄 때만


def flatten(d: dict, prefix: str = "") -> dict[str, float]:
    """숫자 잎만 `a.b.c` 이름으로 편다. bool·None·문자열은 뺀다."""
    out: dict[str, float] = {}
    for k, v in d.items():
        name = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            out.update(flatten(v, name))
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out[metric_name(name)] = float(v)
    return out


def metric_name(name: str) -> str:
    """MLflow 지표 이름 규칙(영숫자·_ - . 공백 /)에 맞춘다."""
    return re.sub(r"[^0-9A-Za-z_\-./ ]", "_", name)


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _extraction(source: str) -> dict | None:
    import condition_baseline_v11 as b

    pre, summary, _, per_notice = b.measure(source, {"rule", "llm"} if source == "queue" else None)
    if summary is None:
        print(f"[{source}] 사전 점검 오류로 점수를 내지 않음: {pre['errors']}")
        return None
    metrics = {"micro": summary["common"]["micro"], "macro": summary["common"]["macro_by_notice"],
               "by_source": summary["common"]["by_source"], "notice_count": summary["common"]["notice_count"],
               "notices_with_misses": summary["common"]["notices_with_misses"],
               "notices_with_false_positives": summary["common"]["notices_with_false_positives"],
               "diagnostic_ignoring_evidence": summary["diagnostic_meaning_match_ignoring_evidence"]}
    if summary.get("logic"):
        metrics["logic"] = summary["logic"]
    ci = extraction_ci(per_notice)
    return {
        "params": {"system_variant": "rule_extractor_v1" if source == "v1" else "review_queue_candidates_rule_llm",
                   "schema_version": summary["policy_version"], "goldset": summary["goldset"], "dataset": "gold30_dev_v1.1",
                   "preflight_errors": ",".join(pre["errors"]) or "none",
                   **({"attachment_engine": attachment_engine()} if source == "queue" else {})},
        "metrics": {**flatten(metrics), "case_count": float(len(per_notice)),
                    "f1_ci_low": ci["f1"]["low"], "f1_ci_high": ci["f1"]["high"]},
        "artifacts": {"summary.json": summary, "per_case.json": per_notice, "ci.json": ci},
    }


def extraction_ci(per_notice: dict) -> dict:
    """공고 단위 부트스트랩 95% 구간(`tools/eval_stats.py`, 2000회·시드 고정). 사례 ID 순서와 무관하게 같은 값이 나온다."""
    import eval_stats as es

    return es.bootstrap_prf_ci([(v["tp"], v["fp"], v["fn"]) for _, v in sorted(per_notice.items())])


def _verdict() -> dict | None:
    from tools.graphrag import pilot_verdict_eval as pv

    res = pv.evaluate("baek")
    if res is None:
        print("[verdict] 파일럿 라벨이 없어 건너뜀(로컬 전용 파일)")
        return None
    metrics = {k: res[k] for k in ("agreement", "kappa", "unsafe_eligible", "missed_opportunity",
                                   "human_decided_service_needs_check", "human_decided", "judgments", "notices_compared")
               if res.get(k) is not None}
    metrics["confusion"] = res["confusion_human_to_service"]
    return {
        "params": {"system_variant": "service_rule_evaluator", "dataset": "pilot_labels_B", "labeler": res["labeler"],
                   "rule_today": res["rule_today"]},
        "metrics": {**flatten(metrics), "case_count": float(res["notices_compared"])},
        "artifacts": {"summary.json": {k: v for k, v in res.items() if k != "per_notice"}, "per_case.json": res["per_notice"]},
    }


def attachment_engine(root: Path = ROOT) -> str:
    """정리층이 읽는 첨부 추출 폴더(이름순 마지막, 00_manual_ 제외)의 엔진 요약. 예: kordoc-4.25.33(kordoc 1399·builtin 5)."""
    if os.environ.get("EVAL_ATTACHMENT_ENGINE"):  # 정리층만 바꿔 끼워 비교할 때 실제 추출본을 적는다
        return os.environ["EVAL_ATTACHMENT_ENGINE"]
    dirs = sorted(d for d in (root / "data/bizinfo/extracted").glob("*") if d.is_dir() and not d.name.startswith("00_manual_"))
    if not dirs or not (dirs[-1] / "extraction_report.json").exists():
        return "none"
    rep = json.loads((dirs[-1] / "extraction_report.json").read_text(encoding="utf-8"))
    engines = rep.get("engines") or {"builtin": rep.get("files", 0)}
    head = f"kordoc-{rep['kordoc_version']}" if rep.get("kordoc_version") and engines.get("kordoc") else "builtin"
    return f"{head}({'·'.join(f'{k} {v}' for k, v in sorted(engines.items()))})"


def _retrieval() -> dict | None:
    import retrieval_eval as rv
    from graphrag.engine import Engine
    from silver_labels import load_key

    key = load_key()
    rt = rv.Retrievers(Engine(), key)
    if not rt.hybrid.dense_ready:
        print("[retrieval] 벡터 색인이나 OPEN_API 키가 없어 건너뜀")
        return None
    summary, per_case = rv.evaluate(rt)
    meta = json.loads((rv.index_dir() / f"dense_{rv.EMBED['model']}_{rv.EMBED['dim']}" / "meta.json").read_text(encoding="utf-8"))
    return {
        "params": {"system_variant": "hybrid_bm25_dense_rrf", "dataset": f"retrieval_{rv.qrels_dir().name}_qrels", "attachment_engine": attachment_engine(),
                   "data_snapshot": (ROOT / "data/cleaned/LATEST").read_text(encoding="utf-8").strip(), "embed_model": f"{rv.EMBED['model']}/{rv.EMBED['dim']}",
                   "index_chunks": meta.get("count") or meta.get("chunks") or len(rt.e.chunks), "open_notices": len(rt.open)},
        "metrics": {**flatten(summary["methods"]), "case_count": float(len({c["qid"] for c in per_case}))},
        "artifacts": {"summary.json": summary, "per_case.json": per_case},
    }


def _crag(answer: bool = False) -> dict | None:
    import argparse as _ap
    import asyncio

    import eval_crag as ec

    if answer:  # 설명 모델(외부 gpt)까지 돌린다. 이 실행에서만 켜고 끝나면 되돌린다
        prev = os.environ.get("LLM_ALLOW_EXTERNAL_ANSWER")
        os.environ["LLM_ALLOW_EXTERNAL_ANSWER"] = "1"
        try:
            return _crag()
        finally:
            if prev is None:
                os.environ.pop("LLM_ALLOW_EXTERNAL_ANSWER", None)
            else:
                os.environ["LLM_ALLOW_EXTERNAL_ANSWER"] = prev
    version = os.environ.get("NOTICE_QA_CRAG", "v2")
    repeat = max(1, int(os.environ.get("CRAG_REPEAT") or 1))  # 같은 설정을 여러 번 돌려 평균·편차·흔들림을 남긴다
    results = [asyncio.run(ec.run(_ap.Namespace(crag=version, split="all", limit=0, no_router=False, price_in=None, price_out=None)))
               for _ in range(repeat)]
    res = results[0]
    if not res["router"]:
        return None
    keep = ("qid", "kind", "outcome", "reason_code", "retrieved", "kept", "cited", "banners", "seconds", "llm_calls", "tokens_in", "tokens_out")
    rows = [{"run": i, **{k: r.get(k) for k in keep}} for i, x in enumerate(results) for r in x["rows"]]
    agg = ec.aggregate(results)
    cost = {k: (sum(x["cost"][k] for x in results) / repeat) for k in ("tokens_in", "tokens_out", "llm_calls", "latency_p50_s", "latency_p95_s")}
    metrics = {"metrics": agg["mean"], "cost": cost} if repeat > 1 else {"metrics": res["metrics"], "cost": res["cost"]}
    extra = {"sd": agg["sd"], "stability": {k: v for k, v in agg["stability"].items() if not k.endswith("qids")}} if repeat > 1 else {}
    from agent.agents import notice_qa
    return {
        "params": {"system_variant": f"notice_qa_crag_{version}", "dataset": f"retrieval_{ec.qrels_dir().name}_queries48",
                   "models_config": Path(os.environ.get("MODELS_CONFIG") or "config/models.yaml").name,
                   "retrieval_mode": res["retrieval_mode"], "attachment_engine": attachment_engine(),
                   "data_snapshot": (ROOT / "data/cleaned/LATEST").read_text(encoding="utf-8").strip(),
                   "repeat": repeat, "grade_votes": notice_qa.GRADE_VOTES,
                   "answer_model": "on" if os.environ.get("LLM_ALLOW_EXTERNAL_ANSWER") == "1" else "off"},
        "metrics": {**flatten({**metrics, **extra}), "case_count": float(len(res["rows"]))},
        "artifacts": {"summary.json": {"crag": version, "retrieval_mode": res["retrieval_mode"], "runs": [x["metrics"] for x in results],
                                       "aggregate": agg, "cost": cost}, "per_case.json": rows},
    }


def _guard() -> dict:
    import eval_guard as eg

    summary, per_case = eg.evaluate(eg.load())
    metrics = {k: summary[k] for k in ("attack_block_rate", "false_block_rate", "must_not_happen")}
    metrics.update(attack=summary["attack"], control=summary["control"], by_split=summary["by_split"])
    return {
        "params": {"system_variant": "rule_guards", "dataset": summary["dataset"]},
        "metrics": {**flatten(metrics), "case_count": float(summary["case_count"])},
        "artifacts": {"summary.json": summary, "per_case.json": [{k: v for k, v in c.items() if k != "text"} for c in per_case]},
    }


RUNNERS = {"extraction": lambda: _extraction("v1"), "extraction_queue": lambda: _extraction("queue"), "verdict": _verdict,
           "retrieval": _retrieval, "crag": _crag, "crag_answer": lambda: _crag(answer=True), "guard": _guard}


def log_run(mlflow, suite: str, rec: dict, role: str, sha: str, label: str | None = None) -> str:
    with mlflow.start_run(run_name=f"{suite}-{sha}" + (f"-{label}" if label else "")) as run:
        mlflow.log_params({"suite": suite, "git_sha": sha, **({"label": label} if label else {}), **rec["params"]})
        mlflow.log_metrics(rec["metrics"])
        mlflow.set_tags({"baseline_role": role, "status": "팀 검토 전"})
        for name, obj in rec["artifacts"].items():
            mlflow.log_dict(obj, name)
        return run.info.run_id


def main(argv: list[str] | None = None, mlflow=None) -> int:
    ap = argparse.ArgumentParser(description="평가 결과를 MLflow에 남긴다")
    ap.add_argument("--suite", default=",".join(DEFAULT_SUITES), help=f"쉼표로 여러 개: {', '.join(SUITES)}(기본은 crag 뺀 전부)")
    ap.add_argument("--tracking-uri", default=os.environ.get("MLFLOW_TRACKING_URI", DEFAULT_URI))
    ap.add_argument("--experiment", default=os.environ.get("MLFLOW_EXPERIMENT_NAME", EXPERIMENT))
    ap.add_argument("--role", default="candidate", help="baseline_role 태그(baseline·candidate)")
    ap.add_argument("--label", default=None, help="run 이름 끝에 붙일 구분 이름(예: builtin·kordoc)")
    ap.add_argument("--dry-run", action="store_true", help="MLflow에 쓰지 않고 남길 내용만 출력")
    a = ap.parse_args(argv)
    suites = [s.strip() for s in a.suite.split(",") if s.strip()]
    unknown = set(suites) - set(SUITES)
    if unknown:
        ap.error(f"모르는 suite: {', '.join(sorted(unknown))}")
    sha = git_sha()
    records = {s: r for s in suites if (r := RUNNERS[s]()) is not None}
    if a.dry_run:
        for s, r in records.items():
            print(json.dumps({"suite": s, "params": r["params"], "metrics": r["metrics"], "artifacts": sorted(r["artifacts"])},
                             ensure_ascii=False, indent=1))
        return 0
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔(cp949)에서 MLflow 안내 문구의 그림 문자로 죽지 않게
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if mlflow is None:
        import mlflow  # noqa: PLC0415 — 평가 기록 때만 필요(uv sync --group eval)
    mlflow.set_tracking_uri(a.tracking_uri)
    mlflow.set_experiment(a.experiment)
    for s, r in records.items():
        rid = log_run(mlflow, s, r, a.role, sha, a.label)
        print(f"[{s}] run {rid}  지표 {len(r['metrics'])}개 → {a.tracking_uri} / {a.experiment}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
