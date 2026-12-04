"""임베딩 어댑터(기초 설계서 §3 "Embedder").

- OpenAI 호환 /v1/embeddings API 사용.
- 환경변수와 설정 파일로 모델 서버 교체.
- 배치 내부 중복 임베딩 제거.
- 임베딩 응답 개수·순서·차원·유효성 검증.
- 재시도하지 않으며 실패 시 상위 호출부에서 BM25로 전환.
"""
from __future__ import annotations

import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

MAX_CHARS = 2000


class EmbeddingError(Exception):
    """임베딩 호출 또는 응답 검증 실패."""


@dataclass
class EmbedConfig:
    base_url: str = field(repr=False)
    model: str
    api_key: str | None = field(repr=False)
    dim: int | None
    index_dir: Path

    @property
    def index_name(self) -> str:
        safe = "".join(
            ch if ch.isalnum() or ch in "-_." else "_"
            for ch in self.model
        )

        return f"dense_{safe}_{self.dim or 'native'}"

    @property
    def index_path(self) -> Path:
        return self.index_dir / self.index_name


def config_from_env(
    env: Mapping[str, str] | None = None,
    config_path: Path | None = None,
) -> EmbedConfig | None:
    import yaml

    from agent.llm.router import DEFAULT_CONFIG, _env_map

    env = (
        dict(env)
        if env is not None
        else _env_map(REPO / ".env")
    )

    path = Path(
        config_path
        or os.environ.get("MODELS_CONFIG")
        or DEFAULT_CONFIG
    )

    cfg = yaml.safe_load(
        path.read_text(encoding="utf-8")
    ) or {}

    e = cfg.get("embedding") or {}

    model = (
        env.get(e.get("model_env", "EMBED_MODEL"))
        or e.get("model")
    )

    base = (
        env.get(e.get("base_url_env", "EMBED_BASE_URL"))
        or e.get("base_url")
        or env.get("VLLM_BASE_URL")
    )

    if not model or not base:
        return None

    dim = (
        env.get(e.get("dim_env", "EMBED_DIM"))
        or e.get("dim")
    )

    idx = env.get(
        e.get("index_dir_env", "RAG_INDEX_DIR")
    )

    key = (
        env.get(e.get("api_key_env", "EMBED_API_KEY"))
        or env.get(e.get("api_key_fallback_env", ""))
        or env.get("VLLM_API_KEY")
        or None
    )

    return EmbedConfig(
        base_url=base,
        model=model,
        api_key=key,
        dim=int(dim) if dim else None,
        index_dir=(
            Path(idx)
            if idx
            else REPO / "data" / "index"
        ),
    )


def _validate_embeddings(
    data: Sequence,
    expected_count: int,
    expected_dim: int | None,
) -> list[list[float]]:
    """서버 응답의 개수·순서·차원·유효성을 검증한다."""

    if len(data) != expected_count:
        raise EmbeddingError(
            "EMBEDDING_COUNT_MISMATCH"
        )

    ordered = sorted(
        data,
        key=lambda item: item.index,
    )

    vectors: list[list[float]] = []

    dim = expected_dim

    for index, item in enumerate(ordered):
        # 중복되거나 누락된 응답 인덱스를 차단한다.
        if item.index != index:
            raise EmbeddingError(
                "EMBEDDING_INDEX_MISMATCH"
            )

        vector = item.embedding

        if not vector:
            raise EmbeddingError(
                "EMPTY_EMBEDDING"
            )

        # native 차원은 첫 번째 벡터를 기준으로 검증한다.
        if dim is None:
            dim = len(vector)

        if len(vector) != dim:
            raise EmbeddingError(
                "EMBEDDING_DIMENSION_MISMATCH"
            )

        nonzero = False

        for value in vector:
            if not math.isfinite(value):
                raise EmbeddingError(
                    "INVALID_EMBEDDING_VALUE"
                )

            if value != 0.0:
                nonzero = True

        if not nonzero:
            raise EmbeddingError(
                "ZERO_EMBEDDING"
            )

        vectors.append(vector)

    return vectors


class Embedder:
    """동기 임베딩 클라이언트.

    검색은 스레드에서 실행하고,
    인덱스 생성은 배치 단위로 호출한다.
    """

    def __init__(
        self,
        cfg: EmbedConfig,
        timeout_s: float = 30.0,
        http_client=None,
    ):
        from openai import OpenAI

        self.cfg = cfg

        if cfg.dim is not None and cfg.dim <= 0:
            raise ValueError(
                "Embedding dimension must be positive"
            )

        self._client = OpenAI(
            base_url=cfg.base_url,
            api_key=cfg.api_key or "EMPTY",
            timeout=timeout_s,
            max_retries=0,
            http_client=http_client,
        )

    def __repr__(self) -> str:
        """주소와 API 키를 로그에 남기지 않는다."""

        return (
            f"Embedder(model={self.cfg.model!r}, "
            f"dim={self.cfg.dim})"
        )

    def embed(
        self,
        texts: Sequence[str],
    ) -> list[list[float]]:
        """텍스트를 임베딩하고 원래 입력 순서대로 반환한다."""

        import openai

        # 빈 입력은 외부 서버에 요청하지 않는다.
        if not texts:
            return []

        # 기존 입력 길이 제한 및 빈 문자열 처리 유지.
        prepared = [
            text[:MAX_CHARS] or " "
            for text in texts
        ]

        # 실제 서버에 전달하는 텍스트를 기준으로 중복 제거.
        unique_texts = list(
            dict.fromkeys(prepared)
        )

        positions = {
            text: index
            for index, text in enumerate(unique_texts)
        }

        kw = (
            {"dimensions": self.cfg.dim}
            if self.cfg.dim is not None
            else {}
        )

        try:
            response = self._client.embeddings.create(
                model=self.cfg.model,
                input=unique_texts,
                **kw,
            )

        except openai.OpenAIError as e:
            raise EmbeddingError(
                type(e).__name__
            ) from e

        vectors = _validate_embeddings(
            response.data,
            expected_count=len(unique_texts),
            expected_dim=self.cfg.dim,
        )

        # 중복 제거 이전의 입력 개수와 순서를 복원한다.
        # 복사본을 반환하여 중복 입력 간 참조 공유를 방지한다.
        return [
            vectors[positions[text]].copy()
            for text in prepared
        ]