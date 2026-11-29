"""질문 주제에 맞는 공고가 없을 때 '맞는 공고 없음'으로 답하기(부정 질의 거르기).

- 신호: BM25 덮음(`BM25.coverage`, 가장 좋은 청크가 질의 낱말을 얼마나 맞히나)과 벡터 유사도 1위(코사인)
- 규칙(하이브리드): 덮음 < 0.40 이고 벡터 1위 < 0.65면 맞는 공고 없음. BM25만 쓸 때: 덮음 < 0.36
- 문턱은 검색 평가셋 v1의 개발 질의 48개(일반 40·부정 8)만 보고 골랐고, 새로 만든 보류 질의 24개(일반 12·부정 12)로 한 번 쟀다
  (`python tools/retrieval_eval.py nomatch`). 질의 수가 적어 문턱 근처 질의는 바뀔 수 있다
- `SEARCH_NO_MATCH=off`면 끈다. 사용자 결정(2026-11-29, 팀 검토 전)
"""
from __future__ import annotations

import os

COV_MIN_HYBRID = 0.40
DENSE_MIN = 0.65
COV_MIN_BM25 = 0.36


def enabled() -> bool:
    return os.environ.get("SEARCH_NO_MATCH", "on").lower() not in ("off", "0", "false")


def decide(coverage: float, dense_top1: float | None) -> bool:
    """True면 맞는 공고 없음."""
    if dense_top1 is None:
        return coverage < COV_MIN_BM25
    return coverage < COV_MIN_HYBRID and dense_top1 < DENSE_MIN


def bm25_signals(bm25):
    """BM25만 있을 때의 신호 함수: (질문, 허용 공고) -> {coverage, dense_top1, no_match}."""
    def check(question: str, allowed: set[str] | None = None) -> dict:
        cov = bm25.coverage(question, allowed)
        return {"coverage": round(cov, 4), "dense_top1": None, "no_match": decide(cov, None)}
    return check
