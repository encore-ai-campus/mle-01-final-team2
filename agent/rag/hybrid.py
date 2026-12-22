"""하이브리드 검색: BM25 + Dense → RRF.

- 정형 조건으로 검색 범위를 먼저 제한한다.
- Dense 검색 장애 시 BM25 순위로 복귀한다.
- 모델·색인·현재 청크 내용의 정합성을 검증한다.
- LRU 캐시와 동일 질의 Single-flight를 적용한다.
- 기존 RRF 설정과 검색 결과 인터페이스를 유지한다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import Future
from time import perf_counter

from .dense import DenseIndex, sha
from .embedder import (
    MAX_CHARS,
    EmbedConfig,
    Embedder,
    EmbeddingError,
    embed_with_prefix,
)

log = logging.getLogger("jiwongak.rag")

K_RRF = 60
POOL = 100
QCACHE_SIZE = 256


class HybridRetriever:
    def __init__(
        self,
        chunks: list[dict],
        bm25,
        dense: DenseIndex | None = None,
        embedder: Embedder | None = None,
        k: int = K_RRF,
        w_bm25: float = 1.0,
        w_dense: float = 1.0,
        *,
        valid_dense_ids: set[str] | None = None,
    ):
        self.chunks = chunks
        self.bm25 = bm25
        self.dense = dense
        self.embedder = embedder

        self.by_id = {
            c["chunk_id"]: c
            for c in chunks
        }

        self.k = k
        self.w_bm25 = w_bm25
        self.w_dense = w_dense
        self.graph_boost = None  # agent/rag/graph_boost.GraphBoost(RAG_GRAPH_BOOST>0일 때만, 기본 끔)

        self._valid_dense_ids = (
            frozenset(valid_dense_ids)
            if valid_dense_ids is not None
            else None
        )

        self._qcache: OrderedDict[
            str, list[float]
        ] = OrderedDict()

        self._inflight: dict[
            str, Future[list[float] | None]
        ] = {}

        self._lock = threading.Lock()
        self.last_error: str | None = None

    @property
    def dense_ready(self) -> bool:
        return (
            self.dense is not None
            and self.embedder is not None
            and len(self.dense) > 0
            and (
                self._valid_dense_ids is None
                or bool(self._valid_dense_ids)
            )
        )

    def status(self) -> dict:
        dense = self.dense

        return {
            "dense": self.dense_ready,
            "chunks": len(self.chunks),
            "indexed": len(dense) if dense is not None else 0,
            "model": (
                dense.meta.get("model")
                if dense is not None
                else None
            ),
            "dim": (
                dense.meta.get("dim")
                if dense is not None
                else None
            ),
            "rrf": {"k": self.k, "w_bm25": self.w_bm25, "w_dense": self.w_dense},
            # 벡터를 어디서 읽었나: supabase(시작할 때 내려받음) / file(서버 파일 색인)
            "source": getattr(self, "source", "file") if dense is not None else None,
            "last_error": self.last_error,
            # 그래프 신호(RAG_GRAPH_BOOST): 끔이면 None, 켜져 있으면 가중치와 색인 출처(neo4j / file)
            "graph_boost": (
                {"weight": self.graph_boost.weight, "index": getattr(self.graph_boost.index, "source", "file")}
                if self.graph_boost is not None
                else None
            ),
        }

    def _set_error(
        self,
        error: str | None,
    ) -> None:
        with self._lock:
            self.last_error = error

    def _qvec(
        self,
        query: str,
    ) -> list[float] | None:
        """LRU 캐시 및 동일 질의 Single-flight."""

        embedder = self.embedder

        if embedder is None:
            return None

        with self._lock:
            cached = self._qcache.get(query)

            if cached is not None:
                self._qcache.move_to_end(query)
                self.last_error = None
                return cached.copy()

            pending = self._inflight.get(query)

            if pending is None:
                pending = Future()
                self._inflight[query] = pending
                owner = True
            else:
                owner = False

        # 동일 질의의 임베딩이 진행 중이면
        # 중복 API 호출 없이 결과를 기다린다.
        if not owner:
            result = pending.result()

            return (
                result.copy()
                if result is not None
                else None
            )

        vector: list[float] | None = None
        error: str | None = None

        try:
            result = embed_with_prefix(
                embedder,
                [query],
                getattr(getattr(embedder, "cfg", None), "query_prefix", ""),
            )

            if len(result) != 1:
                raise EmbeddingError(
                    "QUERY_EMBEDDING_COUNT_MISMATCH"
                )

            candidate = result[0]

            if not candidate:
                raise EmbeddingError(
                    "EMPTY_QUERY_EMBEDDING"
                )

            if not all(
                math.isfinite(x)
                for x in candidate
            ):
                raise EmbeddingError(
                    "INVALID_QUERY_EMBEDDING"
                )

            if not any(
                x != 0.0
                for x in candidate
            ):
                raise EmbeddingError(
                    "ZERO_QUERY_EMBEDDING"
                )

            vector = list(candidate)

        except Exception as e:  # noqa: BLE001
            # 임베딩은 선택 기능이므로 장애 시
            # BM25로 검색을 계속한다.
            error = (
                str(e)
                if isinstance(e, EmbeddingError)
                else type(e).__name__
            )

            if isinstance(e, EmbeddingError):
                # 기존 어댑터의 오류 코드는 유지한다.
                # 원문을 포함할 수 있는 임의의 메시지는
                # 로그에 출력하지 않는다.
                log.warning(
                    "query embedding failed (%s)",
                    type(e).__name__,
                )
            else:
                log.warning(
                    "unexpected embedding failure (%s)",
                    error,
                )

        finally:
            with self._lock:
                if vector is not None:
                    self._qcache[query] = vector
                    self._qcache.move_to_end(query)

                    if len(self._qcache) > QCACHE_SIZE:
                        self._qcache.popitem(last=False)

                self.last_error = error

                self._inflight.pop(query, None)

            # 임베딩 실패 시에도 대기 중인 요청을 해제한다.
            pending.set_result(vector)

        return (
            vector.copy()
            if vector is not None
            else None
        )

    def _allowed_chunk(
        self,
        cid: str,
        allowed: set[str] | None,
    ) -> bool:
        """현재 원문에 존재하며 허용된 공고인지 확인한다."""

        chunk = self.by_id.get(cid)

        if chunk is None:
            return False

        return (
            allowed is None
            or chunk["notice_id"] in allowed
        )

    def _allowed_dense(
        self,
        cid: str,
        allowed: set[str] | None,
    ) -> bool:
        """원문과 일치하는 유효한 Dense 벡터만 허용한다."""

        if (
            self._valid_dense_ids is not None
            and cid not in self._valid_dense_ids
        ):
            return False

        return self._allowed_chunk(cid, allowed)

    def _dense_search(
        self,
        query: str,
        allowed: set[str] | None,
        top: int,
    ) -> list[tuple[str, float]] | None:
        """Dense 검색 공통 경로.

        None: Dense 사용 불가 또는 장애.
        []: 정상 검색했으나 결과 없음.
        """

        dense = self.dense

        if (
            dense is None
            or not self.dense_ready
            or not query.strip()
        ):
            return None

        if top <= 0:
            return []

        if allowed is not None and not allowed:
            return []

        qvec = self._qvec(query)

        if qvec is None:
            return None

        try:
            results = dense.search(
                qvec,
                lambda cid: self._allowed_dense(
                    cid, allowed
                ),
                top=top,
            )

            validated: list[
                tuple[str, float]
            ] = []

            for cid, score in results:
                if not self._allowed_dense(
                    cid, allowed
                ):
                    continue

                value = float(score)

                if not math.isfinite(value):
                    raise EmbeddingError(
                        "INVALID_DENSE_SCORE"
                    )

                validated.append((cid, value))

        except Exception as e:  # noqa: BLE001
            error = type(e).__name__

            with self._lock:
                # 비정상 검색 벡터가 캐시에 남는 것을 방지.
                self._qcache.pop(query, None)
                self.last_error = error

            log.warning(
                "dense search failed (%s); BM25 only",
                error,
            )

            return None

        self._set_error(None)

        return validated

    def search_detailed(
        self,
        query: str,
        allowed_notices: Iterable[str] | None = None,
        top: int = 20,
    ) -> dict:
        from agent.observability import get_observer

        allowed = (
            set(allowed_notices)
            if allowed_notices is not None
            else None
        )

        with get_observer().child(
            "rag.search",
            as_type="retriever",
            input=query,
        ) as o:
            out = self._search_detailed(
                query,
                allowed,
                top,
            )

            o.update(
                metadata={
                    "mode": out["mode"],
                    "hits": len(out["hits"]),
                    "top": top,
                    "allowed_notices": (
                        None
                        if allowed is None
                        else len(allowed)
                    ),
                    "dense_ready": self.dense_ready,
                    "dense_error": self.last_error,
                    "graph_applied": out.get("graph_applied", False),
                    "graph_source": out.get("graph_source"),
                    "graph_error": out.get("graph_error"),
                    "timings_ms": out.get("timings_ms", {}),
                    "notices": sorted({
                        h["chunk"]["notice_id"]
                        for h in out["hits"]
                    })[:20],
                }
            )

            return out

    def _search_detailed(
        self,
        query: str,
        allowed: set[str] | None,
        top: int,
    ) -> dict:
        if (
            top <= 0
            or not query.strip()
            or (
                allowed is not None
                and not allowed
            )
        ):
            return {
                "mode": "bm25",
                "hits": [],
            }

        started = perf_counter()
        bm = self.bm25.search(
            query,
            allowed,
            top=POOL,
        )

        timings = {"bm25": (perf_counter() - started) * 1000}
        fusion_started = perf_counter()
        rows: dict[str, dict] = {}

        for rank, (score, chunk) in enumerate(
            bm, 1
        ):
            cid = chunk["chunk_id"]

            if cid in rows:
                continue

            if not self._allowed_chunk(
                cid, allowed
            ):
                continue

            rows[cid] = {
                "chunk": self.by_id[cid],
                "rank_bm25": rank,
                "bm25": round(score, 3),
                "rank_dense": None,
                "dense": None,
            }

        mode = "bm25"

        dense_started = perf_counter()
        dense_results = self._dense_search(
            query,
            allowed,
            top=POOL,
        )

        dense_elapsed = perf_counter() - dense_started
        if self.dense_ready:
            timings["dense"] = dense_elapsed * 1000
        if dense_results is not None:
            mode = "hybrid"

            seen: set[str] = set()

            for rank, (cid, score) in enumerate(
                dense_results, 1
            ):
                if cid in seen:
                    continue

                seen.add(cid)

                row = rows.get(cid)

                if row is None:
                    row = {
                        "chunk": self.by_id[cid],
                        "rank_bm25": None,
                        "bm25": None,
                        "rank_dense": None,
                        "dense": None,
                    }

                    rows[cid] = row

                row["rank_dense"] = rank
                row["dense"] = round(score, 4)

        # 기존 RRF 공식 및 가중치 유지.
        for row in rows.values():
            rank_bm25 = row["rank_bm25"]
            rank_dense = row["rank_dense"]

            bm25_score = (
                self.w_bm25 / (self.k + rank_bm25)
                if rank_bm25 is not None
                else 0.0
            )

            dense_score = (
                self.w_dense / (self.k + rank_dense)
                if rank_dense is not None
                else 0.0
            )

            row["score"] = (
                bm25_score + dense_score
            )

        # 기존 안정 정렬 방식 유지.
        hits = sorted(
            rows.values(),
            key=lambda row: -row["score"],
        )
        timings["fusion"] = (perf_counter() - fusion_started - dense_elapsed) * 1000
        graph_error = None

        if self.graph_boost is not None:  # 그래프 신호를 셋째 순위로 더한다(기본 끔)
            graph_started = perf_counter()
            try:
                hits = self.graph_boost.apply(query, hits)
            except Exception as e:  # noqa: BLE001 - 그래프 신호 장애는 기본 순위로 돌아간다
                graph_error = type(e).__name__
                log.warning("graph boost failed (%s)", graph_error)
            timings["graph_rerank"] = (perf_counter() - graph_started) * 1000

        graph_applied = any("graph" in row for row in hits)
        hits = hits[:top]

        return {
            "mode": mode,
            "hits": hits,
            "dense_contributed": bool(dense_results),
            "graph_applied": graph_applied,
            "graph_source": self.graph_boost.index.source if graph_applied else None,
            "graph_error": graph_error,
            "timings_ms": timings,
        }

    def match_signals(
        self,
        query: str,
        allowed_notices: set[str] | None = None,
    ) -> dict:
        """공고 검색 적합성 판단에 사용하는 검색 신호."""

        from tools.graphrag.no_match import coverage, decide

        allowed = (
            set(allowed_notices)
            if allowed_notices is not None
            else None
        )

        cov = coverage(
            self.bm25,
            query,
            allowed,
        )

        top1 = None

        result = self._dense_search(
            query,
            allowed,
            top=1,
        )

        if result is not None:
            top1 = (
                float(result[0][1])
                if result
                else 0.0
            )

        return {
            "coverage": (
                None
                if cov is None
                else round(cov, 4)
            ),
            "dense_top1": (
                None
                if top1 is None
                else round(top1, 4)
            ),
            "no_match": decide(cov, top1),
        }

    def search(
        self,
        query: str,
        allowed_notices: set[str] | None = None,
        top: int = 20,
    ) -> list[tuple[float, dict]]:
        result = self.search_detailed(
            query,
            allowed_notices,
            top,
        )

        return [
            (hit["score"], hit["chunk"])
            for hit in result["hits"]
        ]


def _compatible_index(
    dense: DenseIndex,
    cfg: EmbedConfig,
) -> bool:
    """현재 임베딩 설정과 로딩된 인덱스를 비교한다."""

    if dense.meta.get("model") != cfg.model:
        return False

    if dense.meta.get("max_chars") != MAX_CHARS:
        return False

    # 문서를 임베딩할 때 쓴 접두어가 지금 설정과 같아야 한다
    if dense.meta.get("doc_prefix", "") != cfg.doc_prefix:
        return False

    if dense.vectors.ndim != 2:
        return False

    actual_dim = dense.vectors.shape[1]

    if actual_dim <= 0:
        return False

    meta_dim = dense.meta.get("dim")

    if (
        meta_dim is not None
        and meta_dim != actual_dim
    ):
        return False

    return (
        cfg.dim is None
        or cfg.dim == actual_dim
    )


def _matching_dense_ids(
    chunks: list[dict],
    dense: DenseIndex,
    cfg: EmbedConfig,
) -> set[str] | None:
    """현재 청크 원문과 내용 해시가 일치하는 ID를 찾는다.

    None은 인덱스 해시 정보를 신뢰할 수 없음을 의미한다.
    """

    path = cfg.index_path

    try:
        marker = path / ".writing"

        if marker.exists():
            return None

        sha_bytes = (
            path / "sha.json"
        ).read_bytes()

        ids_bytes = (
            path / "ids.json"
        ).read_bytes()

        hashes = dense.meta.get("file_hashes")

        # 신규 인덱스는 파일 무결성 해시도 검증한다.
        if hashes is not None:
            if not isinstance(hashes, dict):
                return None

            if (
                hashlib.sha256(
                    sha_bytes
                ).hexdigest()
                != hashes.get("sha.json")
            ):
                return None

            if (
                hashlib.sha256(
                    ids_bytes
                ).hexdigest()
                != hashes.get("ids.json")
            ):
                return None

        saved_ids = json.loads(ids_bytes)
        saved_shas = json.loads(sha_bytes)

        if saved_ids != dense.ids:
            return None

        if (
            not isinstance(saved_shas, list)
            or len(saved_shas) != len(dense.ids)
            or not all(
                isinstance(value, str) and value
                for value in saved_shas
            )
        ):
            return None

        if marker.exists():
            return None

    except (OSError, ValueError, TypeError):
        return None

    indexed_shas = dict(
        zip(
            dense.ids,
            saved_shas,
            strict=True,
        )
    )

    return {
        chunk["chunk_id"]
        for chunk in chunks
        if (
            indexed_shas.get(chunk["chunk_id"])
            == sha(chunk["text"])
        )
    }


def _bm25_only(
    chunks: list[dict],
    bm25,
    error: str | None = None,
    *,
    env: dict[str, str] | None = None,
) -> HybridRetriever:
    env = env or os.environ
    try:
        k = int(env.get("RAG_RRF_K", str(K_RRF)))
    except ValueError:
        k = K_RRF
    try:
        w_bm25 = float(env.get("RAG_RRF_W_BM25", "1"))
    except ValueError:
        w_bm25 = 1.0
    retriever = HybridRetriever(chunks, bm25, k=k, w_bm25=w_bm25)
    retriever.last_error = error

    return retriever


def _attach_graph_boost(
    retriever: HybridRetriever,
    cfg: EmbedConfig | None,
    graph_repo,
    env: dict[str, str] | None = None,
) -> HybridRetriever:
    """Keep the graph reranker available when Dense configuration is missing."""
    env = env or os.environ
    weight = float(env.get("RAG_GRAPH_BOOST", "0") or 0)
    if not weight:
        return retriever

    from .graph_boost import load as load_graph_boost

    try:
        rrf_k = cfg.rrf_k if cfg is not None else int(env.get("RAG_RRF_K", str(K_RRF)))
    except ValueError:
        rrf_k = K_RRF
    source = env.get("RAG_GRAPH_SOURCE") or ("auto" if graph_repo is not None else "file")
    retriever.graph_boost = load_graph_boost(weight, rrf_k, repo=graph_repo, source=source)
    log.info("graph boost %s (w=%s, index=%s)", "on" if retriever.graph_boost else "off", weight,
             retriever.graph_boost.index.source if retriever.graph_boost else None)
    return retriever


def from_env(
    chunks: list[dict],
    bm25,
    cfg: EmbedConfig | None = None,
    graph_repo=None,
) -> HybridRetriever:
    """호환되는 인덱스와 임베딩 설정이 있을 때 Dense를 활성화한다.

    graph_repo: Neo4j 읽기 전용 저장소(boost_rows). RAG_GRAPH_BOOST가 켜져 있으면 그래프 신호 색인을 여기서 만든다
    (없거나 실패하면 data/graph 파일, RAG_GRAPH_SOURCE로 고른다)."""

    from agent.llm.router import _env_map

    from .embedder import REPO, config_from_env

    env = _env_map(REPO / ".env")

    cfg = (
        cfg
        if cfg is not None
        else config_from_env(env)
    )

    if cfg is None:
        return _attach_graph_boost(_bm25_only(chunks, bm25, "DENSE_CONFIG_MISSING", env=env), None, graph_repo, env)

    # 벡터 원본을 Supabase에 둔 경우(VECTOR_STORE=supabase): 시작할 때 내려받아 캐시 폴더의 색인을 쓴다.
    # 내려받기에 실패하면 서버 파일 색인(cfg.index_path)을 그대로 쓴다.
    source = "file"
    if (env.get("VECTOR_STORE") or "").strip().lower() == "supabase":
        from .vector_store import pull_to_cache

        pulled = pull_to_cache(cfg, env=env)
        if pulled is not None:
            cfg, source = pulled, "supabase"

    dense = DenseIndex.load(
        cfg.index_path
    )

    if dense is None:
        log.warning(
            "dense index unavailable; BM25 only"
        )

        return _attach_graph_boost(_bm25_only(chunks, bm25, "DENSE_INDEX_UNAVAILABLE", env=env), cfg, graph_repo, env)

    if not _compatible_index(
        dense, cfg
    ):
        log.warning(
            "dense index incompatible; BM25 only"
        )

        return _attach_graph_boost(_bm25_only(chunks, bm25, "DENSE_INDEX_INCOMPATIBLE", env=env), cfg, graph_repo, env)

    valid_ids = _matching_dense_ids(
        chunks,
        dense,
        cfg,
    )

    if valid_ids is None:
        log.warning(
            "dense index hashes unavailable; BM25 only"
        )

        return _attach_graph_boost(_bm25_only(chunks, bm25, "DENSE_INDEX_HASH_UNAVAILABLE", env=env), cfg, graph_repo, env)

    if not valid_ids:
        log.warning(
            "no matching dense chunks; BM25 only"
        )

        return _attach_graph_boost(_bm25_only(chunks, bm25, "DENSE_INDEX_NO_MATCHING_CHUNKS", env=env), cfg, graph_repo, env)

    if len(valid_ids) < len(dense):
        log.warning(
            "dense index coverage: %d/%d valid indexed chunks",
            len(valid_ids),
            len(dense),
        )

    try:
        embedder = Embedder(cfg)

    except Exception as e:  # noqa: BLE001
        log.warning(
            "embedder unavailable (%s); BM25 only",
            type(e).__name__,
        )

        return _attach_graph_boost(_bm25_only(chunks, bm25, "EMBEDDER_UNAVAILABLE", env=env), cfg, graph_repo, env)

    retriever = HybridRetriever(
        chunks,
        bm25,
        dense,
        embedder,
        k=cfg.rrf_k,
        w_bm25=cfg.rrf_w_bm25,
        w_dense=cfg.rrf_w_dense,
        valid_dense_ids=valid_ids,
    )
    retriever.source = source
    return _attach_graph_boost(retriever, cfg, graph_repo, env)
