"""일일 파이프라인·알림 메일 실행 요약(2026-12-04 사용자 결정, 팀 검토 전).

서버 로그를 열지 않고도 아침 점검을 할 수 있게, 실행이 끝날 때 요약을 두 곳에 남긴다.
- 로그 끝 한 줄: `요약 {...}` (data/pipeline/cron.log, alerts.log)
- Supabase `ingest_runs.steps`: 그날 수집 기록 행에 `pipeline`·`alerts` 키로 붙인다(새 표 없음)

요약에는 건수·상태만 넣는다. 공고 원문·사용자 ID·이메일·키·주소는 넣지 않는다.
"""
from __future__ import annotations

from collections.abc import Iterable


def _info(steps: Iterable[dict], name: str) -> dict:
    for s in steps:
        if s.get("step") == name:
            return s
    return {}


def aura_summary(step: dict, plan: dict | None, max_delete: int) -> dict:
    """Aura 적재 단계 결과 + 비교 보고서(aura_plan.json)의 삭제 수. rc=3이면 상한을 넘어 쓰지 않은 것."""
    out: dict = {"status": step.get("status"), "rc": step.get("rc")}
    if step.get("reason"):
        out["reason"] = step["reason"]
    diff = (plan or {}).get("diff") or {}
    if diff:
        nodes = dict(diff.get("delete_nodes") or {})
        edges = sum((diff.get("delete_edges") or {}).values())
        detached = int(diff.get("detached_edges") or 0)
        total = sum(nodes.values()) + edges + detached
        out.update(new_nodes=diff.get("nodes_new"), new_edges=diff.get("edges_new"), delete_nodes=nodes,
                   delete_edges=edges, detached_edges=detached, delete_total=total, max_delete=max_delete,
                   applied=step.get("rc") == 0, over_cap=total > max_delete)
    return out


def pipeline_summary(steps: list[dict], status: str, prev: str | None, now: str | None, plan: dict | None,
                     max_delete: int, degraded: list[str] | None = None) -> dict:
    """status: ok / warn / degraded(LATEST는 바뀌었지만 그래프·검수 큐·Supabase 쓰기 실패) / fail.
    degraded_steps에 어긋난 단계 이름을 남긴다(아침 점검에서 ingest_runs.steps.pipeline으로 본다)."""
    v, arch, dense = _info(steps, "validate"), _info(steps, "archive_closed"), _info(steps, "dense_index_summary")
    failed = [s["step"] for s in steps if s.get("status") in ("fail", "warn")]
    return {"status": status, "snapshot": {"previous": prev, "now": now},
            "notices": v.get("notices"), "open": v.get("open"),
            "newly_archived": arch.get("newly_archived"), "archive_total": arch.get("archive_total"),
            "embedded_now": dense.get("embedded_now"),
            "aura": aura_summary(_info(steps, "aura_sync"), plan, max_delete),
            "warn_steps": failed, "degraded_steps": list(degraded or [])}


def attach(db, key: str, summary: dict, since_iso: str) -> int:
    """since_iso 이후에 시작한 ingest_runs 행의 steps에 {key: summary}를 붙인다(다른 키는 그대로). 붙인 행 수."""
    rows = db.select("ingest_runs", "id,steps", {"started_at": f"gte.{since_iso}"})
    for r in rows:
        db.update("ingest_runs", {"id": f"eq.{r['id']}"}, {"steps": {**(r.get("steps") or {}), key: summary}}, returning=False)
    return len(rows)
