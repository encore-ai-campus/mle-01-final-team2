"""청크 임베딩 색인(로컬 파일).

- float16 벡터 저장, float32 검색.
- 청크 ID 및 내용 해시 기반 임베딩 재사용.
- 모델·차원·파일 무결성 검증.
- 저장 중단 및 손상된 인덱스 감지.
- Top-K 부분 정렬을 통한 검색 비용 절감.

기존 vectors.npy, ids.json, sha.json, meta.json 구조를 유지한다.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np

from .embedder import MAX_CHARS, Embedder, EmbeddingError, embed_with_prefix

INDEX_FILES = (
    "vectors.npy",
    "ids.json",
    "sha.json",
)

WRITE_MARKER = ".writing"
HASH_BLOCK_SIZE = 1024 * 1024
VALIDATION_BATCH = 4096


def sha(text: str) -> str:
    """기존 청크 해시 형식을 유지한다."""
    return hashlib.sha256(
        text[:MAX_CHARS].encode("utf-8")
    ).hexdigest()[:16]


def _file_hash(path: Path) -> str:
    """파일 전체의 SHA-256을 계산한다."""
    with path.open("rb") as f:
        return hashlib.file_digest(
            f, "sha256"
        ).hexdigest()


def _read_json(path: Path):
    return json.loads(
        path.read_text(encoding="utf-8")
    )


def _write_json(
    path: Path,
    data,
    *,
    indent: int | None = None,
) -> None:
    path.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=indent,
        ),
        encoding="utf-8",
    )


def _valid_ids(ids) -> bool:
    """청크 ID의 형식과 중복 여부를 검증한다."""
    return (
        isinstance(ids, list)
        and all(
            isinstance(cid, str) and cid
            for cid in ids
        )
        and len(set(ids)) == len(ids)
    )


def _valid_vectors(
    vectors: np.ndarray,
    expected_count: int,
) -> bool:
    """저장된 벡터 배열의 형태와 유효성을 검증한다."""
    if (
        not isinstance(vectors, np.ndarray)
        or vectors.ndim != 2
        or vectors.shape[0] != expected_count
        or vectors.shape[1] <= 0
        or vectors.dtype.kind != "f"
    ):
        return False

    # 전체 배열 크기의 임시 boolean 행렬 생성을 피한다.
    for start in range(
        0, expected_count, VALIDATION_BATCH
    ):
        part = vectors[
            start:start + VALIDATION_BATCH
        ]

        if not np.isfinite(part).all():
            return False

        if not np.any(part != 0, axis=1).all():
            return False

    return True


def _load_snapshot(
    path: Path,
    *,
    require_sha: bool = False,
) -> tuple[list[str], np.ndarray, dict, list[str]] | None:
    """인덱스 파일을 읽고 무결성을 확인한다.

    기존 해시 manifest가 없는 인덱스도
    구조 검증을 통과하면 읽을 수 있다.
    """
    marker = path / WRITE_MARKER
    meta_path = path / "meta.json"

    if marker.exists():
        return None

    try:
        initial_meta = (
            meta_path.read_bytes()
            if meta_path.exists()
            else None
        )

        meta = (
            json.loads(initial_meta)
            if initial_meta is not None
            else {}
        )

        if not isinstance(meta, dict):
            return None

        hashes = meta.get("file_hashes")

        if hashes is not None:
            if not isinstance(hashes, dict):
                return None

            for name in INDEX_FILES:
                expected = hashes.get(name)

                if (
                    not isinstance(expected, str)
                    or _file_hash(path / name) != expected
                ):
                    return None

        ids = _read_json(path / "ids.json")

        if not _valid_ids(ids):
            return None

        vectors = np.load(
            path / "vectors.npy",
            allow_pickle=False,
        )

        if not _valid_vectors(vectors, len(ids)):
            return None

        if (
            "chunks" in meta
            and meta["chunks"] != len(ids)
        ):
            return None

        if (
            meta.get("dim") is not None
            and meta["dim"] != vectors.shape[1]
        ):
            return None

        shas: list[str] = []
        sha_path = path / "sha.json"

        if require_sha or hashes is not None:
            shas = _read_json(sha_path)

            if (
                not isinstance(shas, list)
                or len(shas) != len(ids)
                or not all(
                    isinstance(value, str) and value
                    for value in shas
                )
            ):
                return None

        # 읽는 도중 인덱스가 교체되었는지 확인한다.
        final_meta = (
            meta_path.read_bytes()
            if meta_path.exists()
            else None
        )

        if (
            marker.exists()
            or initial_meta != final_meta
        ):
            return None

        # 신규 인덱스는 읽은 뒤에도 파일 해시를 확인한다.
        if hashes is not None:
            for name in INDEX_FILES:
                if (
                    _file_hash(path / name)
                    != hashes[name]
                ):
                    return None

        return ids, vectors, meta, shas

    except (OSError, ValueError, TypeError, EOFError):
        # 파일 누락, JSON 손상, NPY 손상 등
        return None


def _normalize_vector(
    vector: Iterable[float],
    expected_dim: int | None = None,
) -> np.ndarray:
    """벡터를 검증하고 L2 정규화한다."""
    v = np.asarray(vector, dtype=np.float32)

    if v.ndim != 1 or v.size == 0:
        raise EmbeddingError("INVALID_VECTOR_SHAPE")

    if (
        expected_dim is not None
        and v.size != expected_dim
    ):
        raise EmbeddingError(
            "EMBEDDING_DIMENSION_MISMATCH"
        )

    if not np.isfinite(v).all():
        raise EmbeddingError(
            "INVALID_EMBEDDING_VALUE"
        )

    norm = float(np.linalg.norm(v))

    if not np.isfinite(norm) or norm <= 0:
        raise EmbeddingError(
            "INVALID_EMBEDDING_NORM"
        )

    return v / norm


def _top_order(
    scores: np.ndarray,
    top: int,
) -> np.ndarray:
    """상위 K개를 선별한 뒤 정렬한다.

    동점으로 기존 정렬 결과와 달라질 수 있는 경우에는
    기존 전체 정렬 방식으로 복귀한다.
    """
    count = scores.size

    if top <= 0 or count == 0:
        return np.empty(0, dtype=np.intp)

    if top >= count:
        return np.argsort(-scores)

    candidates = np.argpartition(
        -scores,
        top - 1,
    )[:top]

    candidate_scores = scores[candidates]
    boundary = candidate_scores.min()

    # 선택된 후보 내부에 동점이 있으면
    # 기존 전체 정렬의 순서를 유지한다.
    if np.unique(candidate_scores).size != top:
        return np.argsort(-scores)[:top]

    # Top-K 경계 점수에 동점이 있는 경우도 동일하게 처리한다.
    if np.count_nonzero(scores == boundary) > 1:
        return np.argsort(-scores)[:top]

    return candidates[
        np.argsort(-candidate_scores)
    ]


class DenseIndex:
    def __init__(
        self,
        ids: list[str],
        vectors: np.ndarray,
        meta: dict | None = None,
    ):
        self.ids = ids
        self.pos = {
            cid: i
            for i, cid in enumerate(ids)
        }

        # 이미 float32라면 불필요한 복사를 방지한다.
        self.vectors = vectors.astype(
            np.float32,
            copy=False,
        )

        self.meta = meta or {}

    def __len__(self) -> int:
        return len(self.ids)

    @classmethod
    def load(cls, path: Path) -> DenseIndex | None:
        snapshot = _load_snapshot(path)

        if snapshot is None:
            return None

        ids, vectors, meta, _ = snapshot

        return cls(ids, vectors, meta)

    def search(
        self,
        qvec: Iterable[float],
        allowed: Callable[[str], bool] | None = None,
        top: int = 50,
    ) -> list[tuple[str, float]]:
        """코사인 유사도를 기준으로 청크를 검색한다."""
        if top <= 0 or not self.ids:
            return []

        # ndarray 입력을 불필요하게 리스트로 복사하지 않는다.
        q = (
            qvec
            if isinstance(qvec, np.ndarray)
            else list(qvec)
        )

        q = _normalize_vector(
            q,
            expected_dim=self.vectors.shape[1],
        )

        scores = self.vectors @ q

        if not np.isfinite(scores).all():
            raise EmbeddingError(
                "INVALID_SIMILARITY_SCORE"
            )

        if allowed is None:
            order = _top_order(scores, top)

            return [
                (
                    self.ids[int(i)],
                    float(scores[int(i)]),
                )
                for i in order
            ]

        # 필터가 있는 경우 기존 검색 순서와
        # allowed 호출 동작을 보존한다.
        order = np.argsort(-scores)

        out: list[tuple[str, float]] = []

        for i in order:
            index = int(i)
            cid = self.ids[index]

            if not allowed(cid):
                continue

            out.append(
                (cid, float(scores[index]))
            )

            if len(out) >= top:
                break

        return out


def _load_reusable(
    path: Path,
    embedder: Embedder,
) -> tuple[dict[tuple[str, str], int], np.ndarray | None]:
    """현재 모델과 호환되는 기존 임베딩만 반환한다."""
    snapshot = _load_snapshot(
        path,
        require_sha=True,
    )

    if snapshot is None:
        return {}, None

    ids, vectors, meta, shas = snapshot
    cfg = embedder.cfg

    if meta.get("model") != cfg.model:
        return {}, None

    if meta.get("max_chars") != MAX_CHARS:
        return {}, None

    # 문서 접두어가 다르면 같은 본문이라도 벡터가 다르다
    if meta.get("doc_prefix", "") != getattr(cfg, "doc_prefix", ""):
        return {}, None

    if (
        cfg.dim is not None
        and vectors.shape[1] != cfg.dim
    ):
        return {}, None

    if not ids:
        return {}, None

    positions = {
        (cid, content_hash): i
        for i, (cid, content_hash) in enumerate(
            zip(ids, shas, strict=True)
        )
    }

    return positions, vectors


def _save_index(
    path: Path,
    mat: np.ndarray,
    ids: list[str],
    shas: list[str],
    meta: dict,
) -> dict:
    """임시 폴더에서 파일을 만든 뒤 인덱스를 교체한다.

    교체가 중단되면 marker가 남아
    불완전한 인덱스의 로딩을 막는다.
    """
    path.mkdir(
        parents=True,
        exist_ok=True,
    )

    marker = path / WRITE_MARKER

    with tempfile.TemporaryDirectory(
        prefix=f".{path.name}-",
        dir=path.parent,
    ) as tmp_dir:
        tmp = Path(tmp_dir)

        np.save(
            tmp / "vectors.npy",
            mat,
            allow_pickle=False,
        )

        _write_json(tmp / "ids.json", ids)
        _write_json(tmp / "sha.json", shas)

        meta = {
            **meta,
            "file_hashes": {
                name: _file_hash(tmp / name)
                for name in INDEX_FILES
            },
        }

        _write_json(
            tmp / "meta.json",
            meta,
            indent=1,
        )

        # 다른 저장 작업이나 미완료 저장이 있으면
        # 기존 파일을 변경하지 않고 중단한다.
        try:
            with marker.open(
                "x",
                encoding="utf-8",
            ) as f:
                f.write(str(os.getpid()))

        except FileExistsError as e:
            raise EmbeddingError(
                "INDEX_WRITE_IN_PROGRESS_OR_INTERRUPTED"
            ) from e

        # 실패하면 marker를 의도적으로 남긴다.
        # 정상 완료된 경우에만 제거한다.
        for name in (*INDEX_FILES, "meta.json"):
            os.replace(
                tmp / name,
                path / name,
            )

        marker.unlink()

    return meta


def build(
    chunks: list[dict],
    embedder: Embedder,
    path: Path,
    batch: int = 256,
    log: Callable[[str], None] = print,
) -> dict:
    """청크 임베딩을 구축하고 기존의 유효한 벡터를 재사용한다."""
    if batch <= 0:
        raise ValueError(
            "batch must be positive"
        )

    if (path / WRITE_MARKER).exists():
        raise EmbeddingError(
            "INDEX_WRITE_IN_PROGRESS_OR_INTERRUPTED"
        )

    ids = [
        c["chunk_id"]
        for c in chunks
    ]

    if not _valid_ids(ids):
        raise EmbeddingError(
            "INVALID_OR_DUPLICATE_CHUNK_IDS"
        )

    shas = [
        sha(c["text"])
        for c in chunks
    ]

    old_positions, old_vectors = _load_reusable(
        path,
        embedder,
    )

    reused: list[tuple[int, int]] = []
    todo: list[int] = []

    for i, key in enumerate(
        zip(ids, shas, strict=True)
    ):
        old_index = old_positions.get(key)

        if old_index is None:
            todo.append(i)
        else:
            reused.append((i, old_index))

    log(
        f"청크 {len(ids)}개, "
        f"재사용 {len(reused)}개, "
        f"새로 임베딩 {len(todo)}개"
    )

    dim = embedder.cfg.dim

    if reused and old_vectors is not None:
        dim = old_vectors.shape[1]

    mat: np.ndarray | None = None

    if dim is not None:
        mat = np.empty(
            (len(ids), dim),
            dtype=np.float16,
        )

    # 재사용 벡터를 최종 배열에 직접 복사한다.
    if reused and old_vectors is not None:
        if mat is None:
            raise EmbeddingError(
                "INDEX_DIMENSION_UNKNOWN"
            )

        for new_index, old_index in reused:
            mat[new_index] = old_vectors[old_index]

    del old_vectors
    del old_positions

    doc_prefix = getattr(embedder.cfg, "doc_prefix", "")
    t0 = time.monotonic()

    for k in range(0, len(todo), batch):
        part = todo[k:k + batch]

        embs = embed_with_prefix(
            embedder,
            [chunks[i]["text"] for i in part],
            doc_prefix,
        )

        if len(embs) != len(part):
            raise EmbeddingError(
                "EMBEDDING_COUNT_MISMATCH"
            )

        for i, embedding in zip(
            part,
            embs,
            strict=True,
        ):
            vector = _normalize_vector(
                embedding,
                expected_dim=dim,
            )

            # native 차원의 최초 응답에서
            # 최종 행렬 크기를 확정한다.
            if mat is None:
                dim = vector.size

                mat = np.empty(
                    (len(ids), dim),
                    dtype=np.float16,
                )

            mat[i] = vector

        if (k // batch) % 10 == 0:
            log(
                f"  {min(k + batch, len(todo))}/"
                f"{len(todo)} "
                f"({time.monotonic() - t0:.0f}s)"
            )

    if mat is None:
        if ids:
            raise EmbeddingError(
                "INDEX_BUILD_INCOMPLETE"
            )

        mat = np.zeros(
            (0, embedder.cfg.dim or 1),
            dtype=np.float16,
        )

    if not _valid_vectors(mat, len(ids)):
        raise EmbeddingError(
            "INVALID_INDEX_VECTORS"
        )

    meta = {
        "model": embedder.cfg.model,
        "dim": (
            int(mat.shape[1])
            if mat.size
            else embedder.cfg.dim
        ),
        "chunks": len(ids),
        "embedded_now": len(todo),
        "truncated": sum(
            len(c["text"]) > MAX_CHARS
            for c in chunks
        ),
        "max_chars": MAX_CHARS,
        "built_at": time.strftime(
            "%Y-%m-%dT%H:%M:%S%z"
        ),
    }

    if doc_prefix or getattr(embedder.cfg, "query_prefix", ""):
        meta["doc_prefix"] = doc_prefix
        meta["query_prefix"] = getattr(embedder.cfg, "query_prefix", "")

    return _save_index(
        path,
        mat,
        ids,
        shas,
        meta,
    )