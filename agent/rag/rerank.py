"""리랭커 훅(선택, 기본 꺼짐).

- 하이브리드 검색 후보를 Cross-Encoder 점수로 재정렬한다.
- 로컬 모델만 사용하며 자동 다운로드하지 않는다.
- 배치 내부 중복 원문에 대한 추론을 제거한다.
- 비정상 점수 및 추론 장애 발생 시 기존 RRF 순서를 유지한다.
- 실제 모델의 검색 품질 및 추론 성능은 별도 평가한다.
"""

from __future__ import annotations

import logging
import math
import os
from numbers import Real
from typing import Protocol

log = logging.getLogger("jiwongak.rag")

RERANK_POOL = 30
RERANK_CHARS = 1000


class Reranker(Protocol):
    name: str

    def score(
        self,
        query: str,
        texts: list[str],
    ) -> list[float]:
        """질의와 각 원문의 관련도 점수. texts와 같은 길이."""
        ...


def _validate_scores(
    scores,
    expected_count: int,
) -> list[float]:
    """재정렬 점수의 개수와 유효성을 검증한다."""

    if len(scores) != expected_count:
        raise TypeError(
            "RERANK_SCORE_COUNT_MISMATCH"
        )

    validated: list[float] = []

    for score in scores:
        if (
            isinstance(score, bool)
            or not isinstance(score, Real)
        ):
            raise TypeError(
                "INVALID_RERANK_SCORE_TYPE"
            )

        value = float(score)

        if not math.isfinite(value):
            raise ValueError(
                "INVALID_RERANK_SCORE_VALUE"
            )

        validated.append(value)

    return validated


class CrossEncoderReranker:
    def __init__(
        self,
        model: str,
        max_length: int = 512,
    ):
        from sentence_transformers import CrossEncoder

        self.name = model

        self._m = CrossEncoder(
            model,
            max_length=max_length,
            local_files_only=True,
        )

    def score(
        self,
        query: str,
        texts: list[str],
    ) -> list[float]:
        if not texts:
            return []

        # 기존 입력 길이 제한 유지.
        prepared = [
            text[:RERANK_CHARS]
            for text in texts
        ]

        # 실제 모델 입력을 기준으로 중복 제거.
        unique_texts = list(
            dict.fromkeys(prepared)
        )

        positions = {
            text: i
            for i, text in enumerate(unique_texts)
        }

        pairs = [
            (query, text)
            for text in unique_texts
        ]

        raw_scores = self._m.predict(pairs)

        scores = _validate_scores(
            raw_scores,
            expected_count=len(unique_texts),
        )

        # 원래 검색 후보 순서대로 점수 복원.
        return [
            scores[positions[text]]
            for text in prepared
        ]


def rerank_hits(
    reranker: Reranker,
    query: str,
    hits: list[dict],
    top: int,
    *,
    raise_errors: bool = False,
) -> list[dict]:
    """검색 후보를 재정렬하고 상위 top개를 반환한다.

    동일 점수는 기존 RRF 순서를 유지한다.
    모델 장애 또는 비정상 응답은 RRF 순서로 복귀한다.
    raise_errors=True면 복귀하지 않고 예외를 올린다(부르는 쪽이 RRF로 돌아가며 failures에 남긴다).
    원본 hits는 변경하지 않는다.
    """

    if top <= 0 or not hits:
        return []

    try:
        raw_scores = reranker.score(
            query,
            [
                hit["chunk"]["text"]
                for hit in hits
            ],
        )

        scores = _validate_scores(
            raw_scores,
            expected_count=len(hits),
        )

        # Python의 안정 정렬을 사용하여
        # 동일 점수에서 기존 RRF 순서를 유지한다.
        order = sorted(
            range(len(hits)),
            key=lambda i: -scores[i],
        )

        return [
            {
                **hits[i],
                "rerank": round(scores[i], 4),
            }
            for i in order[:top]
        ]

    except Exception as e:  # noqa: BLE001
        if raise_errors:
            raise
        # 예외 원문 대신 클래스명만 기록한다.
        log.warning(
            "rerank failed (%s); RRF order only",
            type(e).__name__,
        )

        return hits[:top]


def from_env() -> Reranker | None:
    name = (
        os.environ.get("RERANKER_MODEL") or ""
    ).strip()

    if not name:
        return None

    try:
        return CrossEncoderReranker(name)

    except Exception as e:  # noqa: BLE001
        log.warning(
            "reranker unavailable (%s); RRF order only",
            type(e).__name__,
        )

        return None