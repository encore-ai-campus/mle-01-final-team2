"""Offline-first, isolated Dense evaluation for reviewed API chunks.

This tool is deliberately separate from the service index builder. Its default
commands only prepare local manifests or run BM25. Dense API calls require an
explicit execution flag, a matching approval record, a completed privacy review,
an exact tokenizer preflight, and an index directory under the OS temp folder.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DEFAULT_SNAPSHOT = ROOT / "data/cleaned/20261129"
DEFAULT_METADATA = ROOT / "data/normalized/v1/20261124/chunks.jsonl"
DEFAULT_QUESTIONS = ROOT / "data/eval/notice_qa/v1/questions.jsonl"
DEFAULT_BATCH = 32
DEFAULT_MODEL = "text-embedding-3-small"
DEFAULT_DIM = 512
DEFAULT_PRICE_PER_MILLION = 0.02
TOP_K = 10

EMAIL = re.compile(r"(?i)\b[\w.+-]+@[\w.-]+\.[A-Z]{2,}\b")
PHONE = re.compile(r"(?<!\d)(?:\+?82[ .-]?)?(?:0\d{1,2})[ .-]?\d{3,4}[ .-]?\d{4}(?!\d)")
NATIONAL_ID = re.compile(r"(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)")
CREDENTIAL = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{20,})"
)
PUBLIC_DOMAIN_SUFFIX = re.compile(r"(?i)\.(?:go\.kr|gov(?:\.[a-z]+)?|ac\.kr|or\.kr)$")
CONSUMER_DOMAINS = {
    "gmail.com", "naver.com", "daum.net", "hanmail.net", "outlook.com",
    "hotmail.com", "yahoo.com",
}


class EvaluationBlocked(RuntimeError):
    """Raised when an evaluation safety or configuration gate is not met."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSONL at {path.name}:{line_no} ({type(exc).__name__})") from exc
            if not isinstance(row, dict):
                raise TypeError(f"non-object JSONL row at {path.name}:{line_no}")
            rows.append(row)
    return rows


def _candidate_data_hash(chunks: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for chunk in chunks:
        record = {
            "chunk_id": chunk["chunk_id"],
            "notice_id": chunk["notice_id"],
            "text": chunk["text"],
        }
        digest.update(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def _pattern_types(text: str) -> tuple[list[str], Counter[str]]:
    flags: list[str] = []
    domain_classes: Counter[str] = Counter()
    addresses = EMAIL.findall(text)
    if addresses:
        flags.append("email_candidate")
        for address in addresses:
            domain = address.rsplit("@", 1)[-1].lower()
            if PUBLIC_DOMAIN_SUFFIX.search(domain):
                domain_classes["institutional_suffix_candidate"] += 1
            elif domain in CONSUMER_DOMAINS:
                domain_classes["consumer_domain_candidate"] += 1
            else:
                domain_classes["unclassified_domain"] += 1
    if PHONE.search(text):
        flags.append("phone_candidate")
    if NATIONAL_ID.search(text):
        flags.append("national_id_pattern")
    if CREDENTIAL.search(text):
        flags.append("credential_pattern")
    return flags, domain_classes


def screen_dataset(chunks: list[dict[str, Any]], questions: list[dict[str, Any]]) -> dict[str, Any]:
    chunk_flags: dict[str, list[str]] = {}
    type_counts: Counter[str] = Counter()
    domains: Counter[str] = Counter()
    for chunk in chunks:
        flags, domain_classes = _pattern_types(chunk["text"])
        if flags:
            chunk_flags[chunk["chunk_id"]] = flags
            type_counts.update(flags)
        domains.update(domain_classes)
    question_counts: Counter[str] = Counter()
    expanded_counts: Counter[str] = Counter()
    from agent.agents.notice_qa import expand_search_query

    for question in questions:
        qid = str(question.get("qid", ""))
        text = str(question.get("question", ""))
        flags, _ = _pattern_types(text)
        question_counts.update(flags)
        expanded, _ = _pattern_types(expand_search_query(text))
        expanded_counts.update(expanded)
        if flags or expanded:
            chunk_flags[f"QUESTION:{qid}"] = sorted(set(flags + expanded))
    return {
        "chunk_flagged_ids": chunk_flags,
        "chunk_pattern_chunk_counts": dict(type_counts),
        "email_domain_candidate_counts": dict(domains),
        "question_pattern_counts": dict(question_counts),
        "expanded_query_pattern_counts": dict(expanded_counts),
        "questions_with_any_pattern": sum(1 for key in chunk_flags if key.startswith("QUESTION:")),
    }


def load_candidate(
    snapshot_dir: Path = DEFAULT_SNAPSHOT,
    metadata_path: Path = DEFAULT_METADATA,
    questions_path: Path = DEFAULT_QUESTIONS,
) -> dict[str, Any]:
    """Select current API chunks through the shared fail-closed policy."""
    from tools.graphrag.cleaned import select_search_chunks

    snapshot_dir, metadata_path, questions_path = map(Path, (snapshot_dir, metadata_path, questions_path))
    source_path = snapshot_dir / "chunks.jsonl"
    raw_chunks = _jsonl(source_path)
    api_chunks = [c for c in raw_chunks if str(c.get("origin", "")).upper() == "API"]
    metadata = _jsonl(metadata_path)
    questions = _jsonl(questions_path)
    selected, counts = select_search_chunks(api_chunks, metadata)
    selected_ids_set = {c["chunk_id"] for c in selected}
    metadata_by_id: dict[str, dict[str, Any]] = {}
    duplicated_metadata: set[str] = set()
    for record in metadata:
        cid = record.get("chunk_id")
        if isinstance(cid, str):
            if cid in metadata_by_id:
                duplicated_metadata.add(cid)
            metadata_by_id[cid] = record
    excluded_ids: dict[str, list[str]] = {}
    for chunk in api_chunks:
        cid = chunk.get("chunk_id")
        if cid in selected_ids_set:
            continue
        record = metadata_by_id.get(cid)
        if cid in duplicated_metadata:
            reason = "duplicate_metadata"
        elif record is None:
            reason = "missing_metadata"
        elif record.get("source_content_hash") != _sha((chunk.get("text") or "").encode("utf-8")):
            reason = "source_mismatch"
        elif record.get("search_eligible") is not True:
            reason = "search_not_eligible"
        elif record.get("privacy_status") != "CLEARED":
            reason = "privacy_not_cleared"
        else:
            reason = "shared_filter_rejected"
        excluded_ids.setdefault(reason, []).append(cid)
    raw_count, api_count = len(raw_chunks), len(api_chunks)
    del raw_chunks, api_chunks, metadata, metadata_by_id, duplicated_metadata
    screen = screen_dataset(selected, questions)
    full_ids = {c["chunk_id"] for c in selected}
    question_gold = []
    for question in questions:
        gold = list(question.get("chunk_ids") or [])
        if question.get("kind") == "answerable" and gold:
            question_gold.append((question.get("qid"), gold))
    all_gold_retained = sum(all(cid in full_ids for cid in gold) for _, gold in question_gold)
    retained_gold_refs = sum(cid in full_ids for _, gold in question_gold for cid in gold)
    questions_with_no_gold_retained = sum(not any(cid in full_ids for cid in gold) for _, gold in question_gold)
    total_gold_refs = sum(len(gold) for _, gold in question_gold)
    return {
        "snapshot_dir": snapshot_dir,
        "source_path": source_path,
        "metadata_path": metadata_path,
        "questions_path": questions_path,
        "raw_chunk_count": raw_count,
        "api_chunk_count": api_count,
        "excluded_ids_by_reason": excluded_ids,
        "chunks": selected,
        "questions": questions,
        "selection_counts": counts,
        "screen": screen,
        "snapshot_sha256": _file_sha(source_path),
        "metadata_sha256": _file_sha(metadata_path),
        "questions_sha256": _file_sha(questions_path),
        "candidate_sha256": _candidate_data_hash(selected),
        "candidate_ids_sha256": _sha("\n".join(c["chunk_id"] for c in selected).encode()),
        "gold": {
            "answerable_with_gold": len(question_gold),
            "all_gold_retained_questions": all_gold_retained,
            "some_gold_missing_questions": len(question_gold) - all_gold_retained,
            "no_gold_retained_questions": questions_with_no_gold_retained,
            "gold_references_retained": retained_gold_refs,
            "gold_references_total": total_gold_refs,
        },
    }


def write_candidate_manifest(dataset: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    """Persist a pending manifest and ID-only privacy review queue."""
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    selected_ids = [c["chunk_id"] for c in dataset["chunks"]]
    excluded: dict[str, list[str]] = {}
    excluded = dataset["excluded_ids_by_reason"]
    privacy = dataset["screen"]["chunk_flagged_ids"]
    flagged_rows = [(cid, flags) for cid, flags in privacy.items() if not cid.startswith("QUESTION:")]
    queue_path = output_dir / "privacy_review_queue.csv"
    with queue_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["chunk_id", "candidate_types", "review_decision", "reviewer"])
        for cid, flags in flagged_rows:
            writer.writerow([cid, ";".join(flags), "PENDING", ""])
    manifest = {
        "schema_version": "dense-api-eval-candidate-v1",
        "status": "PENDING_PRIVACY_REVIEW_AND_PROJECT_APPROVAL",
        "created_at_utc": datetime.now(UTC).isoformat(),
        "data_snapshot": "cleaned/20261129",
        "normalization_metadata": str(dataset["metadata_path"].resolve().relative_to(ROOT.resolve())).replace("\\", "/"),
        "selection_policy": "tools.graphrag.cleaned.select_search_chunks; API; exact source hash; search_eligible=true; privacy_status=CLEARED",
        "content_review_status": "UNREVIEWED",
        "raw_chunk_count": dataset["raw_chunk_count"],
        "api_chunk_count": dataset["api_chunk_count"],
        "candidate_chunk_count": len(selected_ids),
        "candidate_sha256": dataset["candidate_sha256"],
        "candidate_ids_sha256": dataset["candidate_ids_sha256"],
        "snapshot_sha256": dataset["snapshot_sha256"],
        "metadata_sha256": dataset["metadata_sha256"],
        "questions_and_qrels_sha256": dataset["questions_sha256"],
        "included_chunk_ids": selected_ids,
        "excluded_ids_by_reason": excluded,
        "privacy_candidate_counts": {
            **dataset["screen"]["chunk_pattern_chunk_counts"],
            "unique_flagged_chunks": len(flagged_rows),
            "email_domain_classification": dataset["screen"]["email_domain_candidate_counts"],
            "human_review_required": True,
            "queue_file": queue_path.name,
            "queue_sha256": _sha(queue_path.read_bytes()),
        },
        "question_safety_scan": {
            "questions": len(dataset["questions"]),
            "questions_with_any_pattern": dataset["screen"]["questions_with_any_pattern"],
            "pattern_counts": dataset["screen"]["question_pattern_counts"],
            "expanded_query_pattern_counts": dataset["screen"]["expanded_query_pattern_counts"],
        },
        "qrels_retention": dataset["gold"],
        "external_transmission_approved": False,
        "reason_pending": ["manual classification of contact/credential candidates", "project/data-owner approval"],
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest_path, queue_path


def apply_review_decisions(chunks: list[dict[str, Any]], review_path: Path | None, flagged_ids: set[str]) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Keep only explicitly reviewed pattern candidates; no decision means exclude."""
    decisions: dict[str, tuple[str, str]] = {}
    if review_path:
        with Path(review_path).open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                cid = (row.get("chunk_id") or "").strip()
                decision = (row.get("review_decision") or "").strip().upper()
                reviewer = (row.get("reviewer") or "").strip()
                if not cid or decision not in {"INCLUDE", "EXCLUDE"} or not reviewer:
                    raise EvaluationBlocked("invalid privacy-review row")
                decisions[cid] = (decision, reviewer)
    included, excluded = [], {"privacy_review_pending": [], "privacy_review_excluded": []}
    for chunk in chunks:
        cid = chunk["chunk_id"]
        if cid not in flagged_ids:
            included.append(chunk)
            continue
        decision = decisions.get(cid)
        if decision is None:
            excluded["privacy_review_pending"].append(cid)
        elif decision[0] == "INCLUDE":
            included.append(chunk)
        else:
            excluded["privacy_review_excluded"].append(cid)
    return included, excluded


def _question_text(question: dict[str, Any]) -> str:
    return str(question.get("question") or "")


def _metrics(ranked_ids: list[str], gold_ids: list[str], ks: tuple[int, ...] = (1, 3, 5, 10)) -> dict[str, Any]:
    gold = set(gold_ids)
    ranks = [i for i, cid in enumerate(ranked_ids, 1) if cid in gold]
    first = ranks[0] if ranks else None
    out: dict[str, Any] = {f"hit@{k}": int(any(r <= k for r in ranks)) for k in ks}
    for k in (5, 10):
        out[f"recall@{k}"] = sum(r <= k for r in ranks) / len(gold) if gold else None
    out["mrr"] = 1 / first if first else 0.0
    dcg = sum(1 / math.log2(rank + 1) for rank in ranks if rank <= 10)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(gold), 10) + 1))
    out["ndcg@10"] = dcg / ideal if ideal else None
    return out


def evaluate_bm25(chunks: list[dict[str, Any]], questions: list[dict[str, Any]], *, top: int = TOP_K) -> dict[str, Any]:
    from agent.agents.notice_qa import expand_search_query
    from tools.graphrag.search import BM25

    bm25 = BM25(chunks)
    by_id = {c["chunk_id"]: c for c in chunks}
    all_ids = set(by_id)
    methods: dict[str, Any] = {}
    per_question: dict[str, dict[str, Any]] = {}
    metric_keys = ("hit@1", "hit@3", "hit@5", "hit@10", "recall@5", "recall@10", "mrr", "ndcg@10")
    for name, query_fn in (("D0", _question_text), ("D1", lambda q: expand_search_query(_question_text(q)))):
        scored = []
        supplemental = []
        for q in questions:
            qid = str(q.get("qid", ""))
            allowed = {str(q.get("notice_id", ""))} if q.get("notice_id") else set()
            hits = bm25.search(query_fn(q), allowed_notices=allowed, top=top)
            ids = [chunk["chunk_id"] for _, chunk in hits]
            gold = list(q.get("chunk_ids") or [])
            details = {
                "kind": q.get("kind"),
                "ranked_chunk_ids": ids,
                "gold_chunk_ids_retained": [cid for cid in gold if cid in all_ids],
            }
            if q.get("kind") == "answerable" and gold:
                m = _metrics(ids, gold)
                scored.append(m)
                if all(cid in all_ids for cid in gold):
                    supplemental.append(m)
                details.update(m)
                details["retrieval_metrics"] = m
            else:
                details["retrieval_metrics"] = None
            per_question.setdefault(qid, {})[name] = details
        def aggregate(rows):
            return {
                key: round(sum(float(row[key]) for row in rows if row.get(key) is not None) / max(1, sum(row.get(key) is not None for row in rows)), 6)
                for key in metric_keys
            }
        methods[name] = {
            "answerable_questions": len(scored),
            "questions_searched": len(questions),
            "metrics_all_answerable": aggregate(scored),
            "metrics_all_gold_retained_supplemental": aggregate(supplemental),
        }
    ids = set(by_id)
    gold_questions = [q for q in questions if q.get("kind") == "answerable" and q.get("chunk_ids")]
    fully_available = [q for q in gold_questions if all(cid in ids for cid in q["chunk_ids"])]
    return {
        "candidate_chunks": len(chunks),
        "methods": methods,
        "qrels_retention": {
            "answerable_questions_with_gold": len(gold_questions),
            "all_gold_retained_questions": len(fully_available),
            "some_gold_missing_questions": len(gold_questions) - len(fully_available),
            "supplemental_fully_available_question_count": len(fully_available),
            "original_qrels_denominator_preserved": True,
        },
        "per_question": per_question,
        "note": "Provisional until contact/credential review and project approval are complete.",
    }


def _token_count(texts: Iterable[str]) -> list[int]:
    try:
        import tiktoken
    except ImportError as exc:
        raise EvaluationBlocked("tiktoken is required for cost preflight; install approval is not assumed") from exc
    encoding = tiktoken.get_encoding("cl100k_base")
    return [len(encoding.encode(text)) for text in texts]


def _approval_check(
    approval_path: Path, dataset_sha: str, review_sha: str,
    model: str, dim: int, max_cost: float, price_per_million: float,
) -> dict[str, Any]:
    approval = json.loads(Path(approval_path).read_text(encoding="utf-8"))
    required = {
        "status": "APPROVED",
        "external_transmission_approved": True,
        "dataset_sha256": dataset_sha,
        "privacy_review_sha256": review_sha,
        "model": model,
        "dimensions": dim,
        "price_per_million_tokens_usd": price_per_million,
    }
    for key, expected in required.items():
        if approval.get(key) != expected:
            raise EvaluationBlocked(f"approval mismatch: {key}")
    if not approval.get("data_reviewer") or not approval.get("project_approver"):
        raise EvaluationBlocked("data reviewer and project approver are required")
    if approval.get("max_cost_usd") is None or max_cost > float(approval["max_cost_usd"]):
        raise EvaluationBlocked("run cost cap exceeds approved limit")
    return approval


def _assert_temp_path(path: Path) -> Path:
    temp_root = Path(tempfile.gettempdir()).resolve()
    resolved = Path(path).resolve()
    try:
        resolved.relative_to(temp_root)
    except ValueError as exc:
        raise EvaluationBlocked("evaluation index/cache must be under the OS temp directory") from exc
    if (ROOT / "data/index").resolve() == resolved or (ROOT / "data/index").resolve() in resolved.parents:
        raise EvaluationBlocked("operational index path is forbidden")
    return resolved


def _dataset_index_dir(root: Path, dataset_sha: str, model: str, dim: int) -> Path:
    safe_model = re.sub(r"[^A-Za-z0-9_.-]", "_", model)
    return _assert_temp_path(Path(root) / dataset_sha[:16] / f"{safe_model}_{dim}")


class VectorCheckpoint:
    """SQLite checkpoint containing vectors only; keys are content hashes."""

    def __init__(self, path: Path, dataset_sha: str, model: str, dim: int):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.execute("CREATE TABLE IF NOT EXISTS run_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS vectors (text_sha TEXT PRIMARY KEY, vector BLOB NOT NULL)")
        expected = {"dataset_sha256": dataset_sha, "model": model, "dimensions": str(dim)}
        got = dict(self.db.execute("SELECT k,v FROM run_meta"))
        if got and got != expected:
            self.db.close()
            raise EvaluationBlocked("checkpoint metadata mismatch; refusing reuse")
        self.db.executemany("INSERT OR IGNORE INTO run_meta(k,v) VALUES(?,?)", expected.items())
        self.db.commit()

    def get(self, key: str) -> list[float] | None:
        row = self.db.execute("SELECT vector FROM vectors WHERE text_sha=?", (key,)).fetchone()
        if row is None:
            return None
        import numpy as np

        return np.frombuffer(row[0], dtype="<f4").astype(np.float32).tolist()

    def put_many(self, rows: list[tuple[str, list[float]]]) -> None:
        import numpy as np

        self.db.executemany(
            "INSERT OR REPLACE INTO vectors(text_sha,vector) VALUES(?,?)",
            [(key, np.asarray(vector, dtype="<f4").tobytes()) for key, vector in rows],
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()


class CheckpointEmbedder:
    def __init__(self, base: Any, checkpoint: VectorCheckpoint, on_request: Callable[[int, int | None], None] | None = None):
        self.base, self.cfg, self.checkpoint = base, base.cfg, checkpoint
        self.on_request = on_request
        from openai import OpenAIError

        resource = base._client.embeddings
        original = resource.create

        def metered_create(*args, **kwargs):
            texts = kwargs.get("input", [])
            try:
                response = original(*args, **kwargs)
            except OpenAIError as exc:
                if self.on_request:
                    self.on_request(len(texts) if isinstance(texts, list) else 1, None)
                raise RuntimeError(f"embedding request failed ({type(exc).__name__})") from None
            usage = getattr(response, "usage", None)
            prompt_tokens = getattr(usage, "prompt_tokens", None) if usage else None
            if self.on_request:
                self.on_request(len(texts) if isinstance(texts, list) else 1, prompt_tokens)
            return response

        resource.create = metered_create

    def embed(self, texts: Iterable[str]) -> list[list[float]]:
        from agent.rag.embedder import MAX_CHARS

        prepared = [text[:MAX_CHARS] or " " for text in texts]
        keys = [_sha(text.encode("utf-8")) for text in prepared]
        found: dict[str, list[float]] = {}
        for key in set(keys):
            vector = self.checkpoint.get(key)
            if vector is not None:
                found[key] = vector
        missing_keys = list(dict.fromkeys(key for key in keys if key not in found))
        representative = {key: text for key, text in zip(keys, prepared) if key in missing_keys}
        if missing_keys:
            missing_texts = [representative[key] for key in missing_keys]
            vectors = self.base.embed(missing_texts)
            if len(vectors) != len(missing_keys):
                raise EvaluationBlocked("embedding response count mismatch")
            if any(len(vector) != self.cfg.dim for vector in vectors):
                raise EvaluationBlocked("embedding response dimension mismatch")
            self.checkpoint.put_many(list(zip(missing_keys, vectors, strict=True)))
            found.update(zip(missing_keys, vectors, strict=True))
        return [found[key].copy() for key in keys]


def evaluate_dense(
    dataset: dict[str, Any],
    *,
    model: str = DEFAULT_MODEL,
    dim: int = DEFAULT_DIM,
    batch: int = DEFAULT_BATCH,
    index_dir: Path,
    output_dir: Path,
    approval_path: Path | None = None,
    review_path: Path | None = None,
    execute: bool = False,
    max_cost_usd: float | None = None,
    price_per_million: float = DEFAULT_PRICE_PER_MILLION,
    embedder_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    if not execute:
        return {
            "status": "DRY_RUN",
            "candidate_sha256": dataset["candidate_sha256"],
            "candidate_chunks": len(dataset["chunks"]),
            "model": model,
            "dimensions": dim,
            "batch": batch,
            "index_dir": str(_assert_temp_path(index_dir)),
            "external_requests": 0,
        }
    if not approval_path or max_cost_usd is None:
        raise EvaluationBlocked("--execute requires an approval file and an explicit cost cap")
    if not review_path:
        raise EvaluationBlocked("--execute requires completed privacy-review decisions")
    selected, review_excluded = apply_review_decisions(
        dataset["chunks"], review_path,
        {cid for cid in dataset["screen"]["chunk_flagged_ids"] if not cid.startswith("QUESTION:")},
    )
    if review_excluded["privacy_review_pending"]:
        raise EvaluationBlocked("every flagged chunk needs an explicit INCLUDE or EXCLUDE review decision")
    remaining_flags = set(dataset["screen"]["chunk_flagged_ids"]) & {c["chunk_id"] for c in selected}
    question_flags = [k for k in dataset["screen"]["chunk_flagged_ids"] if k.startswith("QUESTION:")]
    if remaining_flags or question_flags:
        raise EvaluationBlocked("unreviewed sensitive-pattern candidates remain")
    final_sha = _candidate_data_hash(selected)
    review_sha = _sha(Path(review_path).read_bytes())
    _approval_check(approval_path, final_sha, review_sha, model, dim, max_cost_usd, price_per_million)
    if batch <= 0 or dim <= 0 or not 0 < max_cost_usd:
        raise EvaluationBlocked("invalid batch, dimensions, or cost cap")
    os.environ["LANGFUSE_ENABLED"] = "0"
    os.environ["RERANKER_MODEL"] = ""
    index_dir = _assert_temp_path(index_dir)
    safe_model = re.sub(r"[^A-Za-z0-9_.-]", "_", model)
    output_dir = _assert_temp_path(output_dir / f"{final_sha[:16]}-{safe_model}-{dim}")
    output_dir.mkdir(parents=True, exist_ok=True)
    run_index_dir = _dataset_index_dir(index_dir, final_sha, model, dim)
    run_index_dir.mkdir(parents=True, exist_ok=True)
    if embedder_factory is None:
        from dotenv import dotenv_values

        from agent.rag.embedder import EmbedConfig, Embedder

        os.environ["EMBED_BASE_URL"] = os.environ.get("EMBED_BASE_URL") or "https://api.openai.com/v1"
        os.environ["EMBED_MODEL"] = model
        os.environ["EMBED_DIM"] = str(dim)
        os.environ["RAG_INDEX_DIR"] = str(run_index_dir)
        os.environ["LANGFUSE_ENABLED"] = "0"
        os.environ["RERANKER_MODEL"] = ""
        api_key = os.environ.get("EMBED_API_KEY") or os.environ.get("OPEN_API")
        if not api_key:
            api_key = dotenv_values(ROOT / ".env").get("OPEN_API")
        if not api_key:
            raise EvaluationBlocked("EMBED_API_KEY or OPEN_API must be available")
        os.environ["EMBED_API_KEY"] = api_key
        cfg = EmbedConfig(
            base_url=os.environ["EMBED_BASE_URL"], model=model,
            api_key=api_key, dim=dim, index_dir=run_index_dir,
        )
        embedder_factory = Embedder
    else:
        cfg = None
    all_queries = []
    from agent.agents.notice_qa import expand_search_query

    for q in dataset["questions"]:
        all_queries.extend([_question_text(q), expand_search_query(_question_text(q))])
    token_counts = _token_count([c["text"][:2000] or " " for c in selected] + list(dict.fromkeys(all_queries)))
    token_total = sum(token_counts)
    preflight_cost = token_total * price_per_million / 1_000_000
    if preflight_cost > max_cost_usd:
        raise EvaluationBlocked("tokenizer preflight exceeds approved cost cap")
    if not 0 < price_per_million:
        raise EvaluationBlocked("price per million tokens must be positive")
    if embedder_factory is not None and cfg is None:
        cfg = getattr(embedder_factory, "cfg", None)
    if cfg is None:
        raise EvaluationBlocked("mock execution must provide an embedder factory with a cfg")
    index_path = cfg.index_path
    if not _assert_temp_path(index_path).is_relative_to(run_index_dir):
        raise EvaluationBlocked("resolved DenseIndex path escaped evaluation temp directory")
    excluded_ids = {
        reason: ids
        for reason, ids in dataset["excluded_ids_by_reason"].items()
    }
    excluded_ids.update(review_excluded)
    approved_manifest = {
        "schema_version": "dense-api-eval-run-v1",
        "status": "APPROVED_READY_FOR_EXTERNAL_EMBEDDING",
        "candidate_sha256": final_sha,
        "candidate_ids_sha256": _sha("\n".join(c["chunk_id"] for c in selected).encode()),
        "snapshot_sha256": dataset["snapshot_sha256"],
        "data_snapshot": "cleaned/20261129",
        "normalization_metadata": str(dataset["metadata_path"].resolve().relative_to(ROOT.resolve())).replace("\\", "/"),
        "metadata_sha256": dataset["metadata_sha256"],
        "questions_and_qrels_sha256": dataset["questions_sha256"],
        "privacy_review_sha256": review_sha,
        "approval_record_sha256": _file_sha(approval_path),
        "included_chunk_ids": [c["chunk_id"] for c in selected],
        "excluded_ids_by_reason": excluded_ids,
        "qrels_retention": dataset["gold"],
        "model": model,
        "dimensions": dim,
        "batch_size": batch,
        "top_k": TOP_K,
        "price_per_million_tokens_usd": price_per_million,
        "approved_cost_cap_usd": max_cost_usd,
        "preflight_tokens": token_total,
        "preflight_cost_usd": preflight_cost,
        "endpoint": os.environ.get("EMBED_BASE_URL") or "https://api.openai.com/v1",
        "langfuse_enabled": False,
        "reranker_enabled": False,
    }
    (output_dir / "run_manifest.json").write_text(
        json.dumps(approved_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    cache_path = output_dir / f"vectors-{final_sha[:16]}-{model}-{dim}.sqlite3"
    checkpoint = VectorCheckpoint(cache_path, final_sha, model, dim)
    usage = {"requests": 0, "submitted_inputs": 0, "prompt_tokens": 0, "unknown_cost_requests": 0, "failed_requests": 0}
    progress_path = output_dir / "progress.jsonl"
    started = time.monotonic()

    def on_request(input_count: int, prompt_tokens: int | None) -> None:
        usage["requests"] += 1
        usage["submitted_inputs"] += input_count
        if prompt_tokens is None:
            usage["unknown_cost_requests"] += 1
            usage["failed_requests"] += 1
        else:
            usage["prompt_tokens"] += int(prompt_tokens)
        progress = {
            "request": usage["requests"],
            "submitted_inputs": input_count,
            "cumulative_submitted_inputs": usage["submitted_inputs"],
            "prompt_tokens": prompt_tokens,
            "cumulative_prompt_tokens": usage["prompt_tokens"],
            "status": "unknown_or_failed" if prompt_tokens is None else "completed",
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        with progress_path.open("a", encoding="utf-8") as progress_file:
            progress_file.write(json.dumps(progress) + "\n")
        if usage["prompt_tokens"] * price_per_million / 1_000_000 > max_cost_usd:
            raise EvaluationBlocked("reported usage exceeded approved cost cap")

    try:
        base = embedder_factory(cfg) if callable(embedder_factory) else embedder_factory
        wrapped = CheckpointEmbedder(base, checkpoint, on_request)
        from agent.rag.dense import DenseIndex
        from agent.rag.dense import build as build_dense

        # D0/D1 are also returned with the Dense experiment, using the exact same selected set.
        bm25_result = evaluate_bm25(selected, dataset["questions"])
        build_dense(selected, wrapped, index_path, batch=batch, log=lambda _msg: None)
        dense = DenseIndex.load(index_path)
        if dense is None or len(dense) != len(selected) or dense.meta.get("model") != model or dense.meta.get("dim") != dim:
            raise EvaluationBlocked("Dense index integrity check failed")
        by_id = {c["chunk_id"]: c for c in selected}
        query_texts = list(dict.fromkeys(all_queries))
        query_cache: dict[str, list[float]] = {}
        for offset in range(0, len(query_texts), batch):
            query_batch = query_texts[offset:offset + batch]
            query_vectors = wrapped.embed(query_batch)
            query_cache.update({
                _sha(query.encode("utf-8")): vector
                for query, vector in zip(query_batch, query_vectors, strict=True)
            })
        per: dict[str, dict[str, Any]] = {}
        method_rows: dict[str, list[dict[str, Any]]] = {"D2": [], "D3": []}
        supplemental_rows: dict[str, list[dict[str, Any]]] = {"D2": [], "D3": []}
        selected_ids = {c["chunk_id"] for c in selected}
        for q in dataset["questions"]:
            qid = str(q.get("qid", ""))
            allowed_notice = str(q.get("notice_id", ""))
            gold = list(q.get("chunk_ids") or [])
            for method, query in (("D2", _question_text(q)), ("D3", expand_search_query(_question_text(q)))):
                key = _sha(query.encode("utf-8"))
                ids_scores = dense.search(
                    query_cache[key],
                    allowed=lambda cid, n=allowed_notice: cid in by_id and by_id[cid]["notice_id"] == n,
                    top=TOP_K,
                )
                ids = [cid for cid, _ in ids_scores]
                details = {"kind": q.get("kind"), "ranked_chunk_ids": ids}
                if q.get("kind") == "answerable" and gold:
                    metrics = _metrics(ids, gold)
                    method_rows[method].append(metrics)
                    if all(cid in selected_ids for cid in gold):
                        supplemental_rows[method].append(metrics)
                    details.update(metrics)
                    details["retrieval_metrics"] = metrics
                else:
                    details["retrieval_metrics"] = None
                per.setdefault(qid, {})[method] = details
        methods = {}
        for name, rows in method_rows.items():
            metric_keys = ("hit@1", "hit@3", "hit@5", "hit@10", "recall@5", "recall@10", "mrr", "ndcg@10")

            def aggregate(metric_rows, keys=metric_keys):
                return {
                    key: round(sum(float(r[key]) for r in metric_rows if r.get(key) is not None) / max(1, sum(r.get(key) is not None for r in metric_rows)), 6)
                    for key in keys
                }

            methods[name] = {
                "answerable_questions": len(rows),
                "questions_searched": len(dataset["questions"]),
                "supplemental_question_count": len(supplemental_rows[name]),
                "metrics_all_answerable": aggregate(rows),
                "metrics_all_gold_retained_supplemental": aggregate(supplemental_rows[name]),
            }
        methods.update(bm25_result["methods"])
        result = {
            "status": "COMPLETED",
            "dataset_sha256": final_sha,
            "snapshot_sha256": dataset["snapshot_sha256"],
            "metadata_sha256": dataset["metadata_sha256"],
            "questions_and_qrels_sha256": dataset["questions_sha256"],
            "candidate_ids_sha256": _sha("\n".join(c["chunk_id"] for c in selected).encode()),
            "model": model,
            "dimensions": dim,
            "batch_size": batch,
            "top_k": TOP_K,
            "tokenizer": "cl100k_base",
            "preflight_tokens": token_total,
            "preflight_cost_usd": preflight_cost,
            "approved_cost_cap_usd": max_cost_usd,
            "price_per_million_tokens_usd": price_per_million,
            "reported_usage_tokens": usage["prompt_tokens"],
            "reported_cost_usd": usage["prompt_tokens"] * price_per_million / 1_000_000,
            "usage": usage,
            "methods": methods,
            "qrels_retention": bm25_result["qrels_retention"],
            "privacy_review_excluded": review_excluded,
            "included_chunk_ids": [c["chunk_id"] for c in selected],
            "excluded_ids_by_reason": excluded_ids,
            "per_question": {qid: {**per.get(qid, {}), **bm25_result["per_question"].get(qid, {})} for qid in set(per) | set(bm25_result["per_question"])},
            "index_path": str(index_path),
            "completed_at_utc": datetime.now(UTC).isoformat(),
        }
        (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result
    except Exception as exc:
        fail = {
            "status": "FAILED",
            "dataset_sha256": final_sha,
            "model": model,
            "dimensions": dim,
            "usage": usage,
            "reported_cost_usd": usage["prompt_tokens"] * price_per_million / 1_000_000,
            "approved_cost_cap_usd": max_cost_usd,
            "failed_error_type": type(exc).__name__,
            "message": "No input text or exception message is written.",
        }
        (output_dir / "failure.json").write_text(json.dumps(fail, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise
    finally:
        checkpoint.close()


def _cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "bm25", "dense"):
        p = sub.add_parser(name)
        p.add_argument("--snapshot-dir", type=Path, default=DEFAULT_SNAPSHOT)
        p.add_argument("--metadata", type=Path, default=DEFAULT_METADATA)
        p.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    prep = sub.choices["prepare"]
    prep.add_argument("--output-dir", type=Path, required=True)
    bm = sub.choices["bm25"]
    bm.add_argument("--output", type=Path, required=True)
    den = sub.choices["dense"]
    den.add_argument("--execute", action="store_true", help="Required to permit external embedding calls")
    den.add_argument("--approval", type=Path)
    den.add_argument("--review", type=Path)
    den.add_argument("--max-cost-usd", type=float)
    den.add_argument("--price-per-million", type=float, default=DEFAULT_PRICE_PER_MILLION)
    den.add_argument("--model", default=DEFAULT_MODEL)
    den.add_argument("--dim", type=int, default=DEFAULT_DIM)
    den.add_argument("--batch", type=int, default=DEFAULT_BATCH)
    den.add_argument("--index-dir", type=Path, default=Path(tempfile.gettempdir()) / "mle01-dense-eval" / "index")
    den.add_argument("--output-dir", type=Path, default=Path(tempfile.gettempdir()) / "mle01-dense-eval" / "run")
    args = parser.parse_args()
    try:
        dataset = load_candidate(args.snapshot_dir, args.metadata, args.questions)
        if args.command == "prepare":
            manifest, queue = write_candidate_manifest(dataset, args.output_dir)
            print(json.dumps({"status": "PENDING_REVIEW", "candidate_count": len(dataset["chunks"]),
                              "candidate_sha256": dataset["candidate_sha256"], "selection_counts": dataset["selection_counts"],
                              "manifest": str(manifest), "privacy_queue": str(queue),
                              "privacy_candidate_counts": dataset["screen"]["chunk_pattern_chunk_counts"],
                              "questions_with_any_pattern": dataset["screen"]["questions_with_any_pattern"],
                              "qrels_retention": dataset["gold"]}, ensure_ascii=False))
            return 0
        if args.command == "bm25":
            result = evaluate_bm25(dataset["chunks"], dataset["questions"])
            result.update({"status": "PROVISIONAL_PENDING_PRIVACY_REVIEW", "candidate_sha256": dataset["candidate_sha256"],
                           "snapshot_sha256": dataset["snapshot_sha256"], "questions_sha256": dataset["questions_sha256"]})
            Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"status": result["status"], "candidate_chunks": len(dataset["chunks"]), "output": str(args.output),
                              "methods": result["methods"], "qrels_retention": result["qrels_retention"]}, ensure_ascii=False))
            return 0
        result = evaluate_dense(
            dataset, model=args.model, dim=args.dim, batch=args.batch, index_dir=args.index_dir,
            output_dir=args.output_dir, approval_path=args.approval, review_path=args.review,
            execute=args.execute, max_cost_usd=args.max_cost_usd, price_per_million=args.price_per_million,
        )
        print(json.dumps(result if result["status"] == "DRY_RUN" else {k: result[k] for k in ("status", "dataset_sha256", "model", "dimensions", "batch_size", "reported_usage_tokens", "reported_cost_usd", "usage")}, ensure_ascii=False))
        return 0
    except (EvaluationBlocked, ValueError, OSError) as exc:
        print(f"blocked: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
