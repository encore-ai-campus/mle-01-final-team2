"""Small provenance helpers shared by the existing offline retrieval evaluators."""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any


def sha256_file(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def commit_sha(root: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def file_identity(path: Path | None, root: Path) -> dict[str, Any]:
    if path is None:
        return {"path": None, "sha256": None, "status": "unobserved"}
    resolved = path.resolve()
    try:
        display = resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        display = str(resolved)
    digest = sha256_file(resolved)
    return {
        "path": display,
        "sha256": digest,
        "status": "observed" if digest else "missing",
    }


def candidate_rows(
    *,
    qid: str,
    graph_weight: float,
    base_hits: list[tuple[float, dict]],
    fused_hits: list[tuple[float, dict]],
    final_hits: list[tuple[float, dict]],
    reranked_hits: list[dict] | None,
    rerank_status: str,
    evaluation_arm: str,
    search_mode: str,
    fallback_status: str,
) -> list[dict[str, Any]]:
    """Preserve only values observed on the current evaluation path."""
    base_by_id = {chunk["chunk_id"]: (rank, score)
                  for rank, (score, chunk) in enumerate(base_hits, 1)}
    graph_by_id = {chunk["chunk_id"]: (rank, score)
                   for rank, (score, chunk) in enumerate(fused_hits, 1)}
    final_by_id = {chunk["chunk_id"]: rank
                   for rank, (_, chunk) in enumerate(final_hits, 1)}
    rerank_by_id = {
        row["chunk"]["chunk_id"]: (rank, row.get("rerank"))
        for rank, row in enumerate(reranked_hits or [], 1)
    }
    rows = []
    for _, chunk in base_hits:
        cid = chunk["chunk_id"]
        original = base_by_id.get(cid)
        graph = graph_by_id.get(cid)
        reranked = rerank_by_id.get(cid)
        rows.append({
            "record_type": "candidate",
            "qid": qid,
            "graph_weight": graph_weight,
            "evaluation_arm": evaluation_arm,
            "search_mode": search_mode,
            "fallback_status": fallback_status,
            "candidate_id": cid,
            "notice_id": chunk.get("notice_id"),
            "original_rank": original[0] if original else None,
            "rrf_score": original[1] if original else None,
            "graph_rank": graph[0] if graph else None,
            "graph_score": graph[1] if graph else None,
            "reranker_rank": reranked[0] if reranked else None,
            "reranker_score": reranked[1] if reranked else None,
            "final_rank": final_by_id.get(cid),
            "reranker_status": rerank_status,
        })
    return rows
