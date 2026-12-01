"""리랭커 훅(선택, 기본 꺼짐): 하이브리드 검색 후보를 Cross-Encoder 점수로 다시 정렬한다(수업 day48, 검토 문서 #3).

- 켜는 법: 환경변수 RERANKER_MODEL에 로컬에 받아 둔 Cross-Encoder 모델 이름·경로(예: BAAI/bge-reranker-v2-m3)를 둔다.
  비우면 None을 돌려주고 호출한 쪽은 리랭킹 없이 RRF 순서를 그대로 쓴다(지금 서비스 동작).
- 모델을 내려받지 않는다: sentence-transformers의 CrossEncoder를 local_files_only로 연다. 로컬에 없거나 라이브러리가 없으면
  경고만 남기고 None(검색은 리랭킹 없이 계속).
- 2026-12-01 기준 저장소 가상환경에는 sentence-transformers·torch가 없고, 로컬 HF 캐시의 bge-reranker-v2-m3는 config만 있어
  실제 모델로는 재지 못했다(미측정). 인터페이스와 시험용 가짜 리랭커만 있다.
"""
from __future__ import annotations

import logging
import os
from typing import Protocol

log = logging.getLogger("jiwongak.rag")
RERANK_POOL = 30   # 리랭커에 넘기는 RRF 상위 후보 수
RERANK_CHARS = 1000  # 후보 원문을 이만큼만 넘긴다(청크 최대 900자)


class Reranker(Protocol):
    name: str

    def score(self, query: str, texts: list[str]) -> list[float]:
        """질의와 각 원문의 관련도 점수(클수록 관련). texts와 같은 길이."""
        ...


class CrossEncoderReranker:
    def __init__(self, model: str, max_length: int = 512):
        from sentence_transformers import CrossEncoder  # 선택 의존성

        self.name = model
        self._m = CrossEncoder(model, max_length=max_length, local_files_only=True)

    def score(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        return [float(x) for x in self._m.predict([(query, t[:RERANK_CHARS]) for t in texts])]


def rerank_hits(reranker: Reranker, query: str, hits: list[dict], top: int) -> list[dict]:
    """하이브리드 검색 결과(search_detailed의 hits)를 리랭커 점수로 다시 정렬해 상위 top개. 점수는 hit["rerank"]에 남긴다.
    리랭커가 실패하면 원래 순서를 자른다(검색을 멈추지 않는다)."""
    try:
        scores = reranker.score(query, [h["chunk"]["text"] for h in hits])
    except Exception as e:  # noqa: BLE001 - 리랭커 장애는 RRF 순서로 내려간다
        log.warning("rerank failed (%s): %s", getattr(reranker, "name", "?"), e)
        return hits[:top]
    order = sorted(range(len(hits)), key=lambda i: -scores[i])  # 같은 점수는 RRF 순서 유지(안정 정렬)
    return [{**hits[i], "rerank": round(scores[i], 4)} for i in order[:top]]


def from_env() -> Reranker | None:
    name = (os.environ.get("RERANKER_MODEL") or "").strip()
    if not name:
        return None
    try:
        return CrossEncoderReranker(name)
    except Exception as e:  # noqa: BLE001 - 라이브러리·로컬 모델이 없으면 끈다(내려받지 않는다)
        log.warning("reranker %s unavailable (%s); RRF order only", name, type(e).__name__)
        return None
