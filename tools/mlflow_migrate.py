"""로컬 MLflow 기록을 DagsHub(원격 MLflow)로 옮긴다. 사용자 결정(2026-12-01, 팀 검토 전).

- 원격 주소·계정은 `.env`의 DAGS_HUB_TRACKING_URI·DAGS_HUB_TRACKING_USERNAME·DAGS_HUB_TOKEN에서 읽어
  이 프로세스 안에서만 MLFLOW_TRACKING_USERNAME·MLFLOW_TRACKING_PASSWORD로 넘긴다. 값은 출력하지 않는다.
- 끝난(FINISHED) run만 옮긴다. run 이름·시작/끝 시각·param·지표(단계별 기록 포함)·태그·artifact(summary.json·per_case.json)를 그대로 옮기고,
  원래 run ID를 `migrated_from` 태그로 남긴다. 같은 태그의 run이 원격에 이미 있으면 건너뛴다(여러 번 돌려도 한 번만 옮겨진다).
- 옮기는 기록은 지표·param·공고 ID·질의 ID뿐이다(eval_mlflow.py가 원문·첨부·답변 문장을 남기지 않는다).

사용:
  python tools/mlflow_migrate.py --dry-run        # 무엇을 옮길지 개수만 본다
  python tools/mlflow_migrate.py                  # 로컬 http://127.0.0.1:5000 → DagsHub, 실험 jiwongak-eval
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = "jiwongak-eval"
LOCAL_URI = "http://127.0.0.1:5000"
SKIP_TAGS = ("mlflow.user", "mlflow.source.", "mlflow.log-model.history", "mlflow.runName")  # 원격에서 새로 붙거나 run_name으로 넘기는 태그


def dagshub_env(env_file: Path = ROOT / ".env") -> tuple[str, dict[str, str]]:
    """(원격 주소, 인증 환경변수). .env 값은 이 프로세스 안에서만 쓴다."""
    from dotenv import dotenv_values

    v = {**dotenv_values(env_file), **{k: x for k, x in os.environ.items() if k.startswith("DAGS_HUB_")}}
    missing = [k for k in ("DAGS_HUB_TRACKING_URI", "DAGS_HUB_TRACKING_USERNAME", "DAGS_HUB_TOKEN") if not v.get(k)]
    if missing:
        raise SystemExit(f".env에 없는 키: {', '.join(missing)}")
    return v["DAGS_HUB_TRACKING_URI"].rstrip("/"), {"MLFLOW_TRACKING_USERNAME": v["DAGS_HUB_TRACKING_USERNAME"],
                                                    "MLFLOW_TRACKING_PASSWORD": v["DAGS_HUB_TOKEN"]}


def plan(src_runs: list, migrated: set[str]) -> tuple[list, dict[str, int]]:
    """옮길 run과 건너뛴 이유별 개수."""
    todo, skipped = [], {"not_finished": 0, "already_migrated": 0}
    for r in src_runs:
        if r.info.status != "FINISHED":
            skipped["not_finished"] += 1
        elif r.info.run_id in migrated:
            skipped["already_migrated"] += 1
        else:
            todo.append(r)
    return todo, skipped


def copy_run(src, dst, run, dst_exp_id: str) -> str:
    from mlflow.entities import Metric, Param

    tags = {k: v for k, v in run.data.tags.items() if not k.startswith(SKIP_TAGS)}
    tags["migrated_from"] = run.info.run_id
    new = dst.create_run(dst_exp_id, start_time=run.info.start_time, tags=tags, run_name=run.info.run_name)
    rid = new.info.run_id
    params = [Param(k, str(v)) for k, v in run.data.params.items()]
    metrics = [Metric(m.key, m.value, m.timestamp, m.step) for k in run.data.metrics for m in src.get_metric_history(run.info.run_id, k)]
    for i in range(0, len(params), 100):  # MLflow log_batch 한 번에 param 100·지표 1000 제한
        dst.log_batch(rid, params=params[i:i + 100])
    for i in range(0, len(metrics), 1000):
        dst.log_batch(rid, metrics=metrics[i:i + 1000])
    with tempfile.TemporaryDirectory() as d:
        if src.list_artifacts(run.info.run_id):
            local = src.download_artifacts(run.info.run_id, "", d)
            dst.log_artifacts(rid, local)
    dst.set_terminated(rid, status="FINISHED", end_time=run.info.end_time)
    return rid


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="로컬 MLflow 기록 → DagsHub")
    ap.add_argument("--src", default=os.environ.get("MLFLOW_SRC_URI", LOCAL_URI))
    ap.add_argument("--experiment", default=EXPERIMENT)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    from mlflow.tracking import MlflowClient

    src = MlflowClient(tracking_uri=a.src)
    exp = src.get_experiment_by_name(a.experiment)
    if exp is None:
        raise SystemExit(f"로컬에 실험이 없음: {a.experiment}")
    runs = src.search_runs([exp.experiment_id], max_results=5000, order_by=["attributes.start_time ASC"])
    dst_uri, auth = dagshub_env()
    os.environ.update(auth)
    dst = MlflowClient(tracking_uri=dst_uri)
    dexp = dst.get_experiment_by_name(a.experiment)
    migrated, broken = set(), []
    if dexp is not None:
        for r in dst.search_runs([dexp.experiment_id], max_results=5000):
            if r.data.tags.get("migrated_from"):
                # 옮기다 끊긴 run(끝나지 않음)은 지우고 다시 옮긴다
                (migrated.add(r.data.tags["migrated_from"]) if r.info.status == "FINISHED" else broken.append(r.info.run_id))
    todo, skipped = plan(runs, migrated)
    print(f"로컬 run {len(runs)}개 → 옮길 것 {len(todo)}개, 건너뜀 {skipped}, 끊겨 다시 옮길 원격 run {len(broken)}개")
    if a.dry_run:
        return 0
    for rid in broken:
        dst.delete_run(rid)
    dexp_id = dexp.experiment_id if dexp is not None else dst.create_experiment(a.experiment)
    for i, r in enumerate(todo, 1):
        rid = copy_run(src, dst, r, dexp_id)
        print(f"[{i}/{len(todo)}] {r.info.run_name} → {rid}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
