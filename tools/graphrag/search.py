"""순수 파이썬 BM25(문자 bigram). 형태소 분석기·임베딩 모델 없이 한국어 청크를 검색한다.

한계: 의미 검색(임베딩)이 아니다. 어휘가 겹치지 않는 질문은 찾지 못한다. 임베딩은 모델 선택 후 이 인터페이스 뒤에 붙인다.
"""
from __future__ import annotations

import heapq
import math
import re
import unicodedata
from collections import Counter, defaultdict

TOKEN = re.compile(r"[가-힣A-Za-z0-9]+")
COMPACT = re.compile(r"[^가-힣A-Za-z0-9]+")
QUERY_NORMALIZED_WEIGHT = 0.05  # 원 질의 : 공백·문장부호 정규화 질의


def _word_tokens(w: str) -> list[str]:
    if len(w) == 1:
        return [w]
    out = [w[i:i + 2] for i in range(len(w) - 1)]
    if w.isascii():
        out.append(w)
    return out


def tokenize(text: str) -> list[str]:
    out = []
    for w in TOKEN.findall(text.lower()):
        out += _word_tokens(w)
    return out


class BM25:
    def __init__(self, docs: list[dict], k1: float = 1.5, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.doc_positions = {id(doc): i for i, doc in enumerate(docs)}
        self.index: dict[str, list[tuple[int, int]]] = defaultdict(list)
        self.len = []
        index, words = self.index, {}  # words: 낱말 → 토막. 공고 글은 같은 낱말이 되풀이돼 한 번만 쪼갠다(색인을 다 만들면 버린다)
        for i, d in enumerate(docs):
            tokens: list[str] = []
            for w in TOKEN.findall(d["text"].lower()):
                parts = words.get(w)
                if parts is None:
                    parts = words[w] = _word_tokens(w)
                tokens += parts
            self.len.append(len(tokens))
            for t, c in Counter(tokens).items():
                index[t].append((i, c))
        self.avg = (sum(self.len) / len(self.len)) if self.len else 0
        self.n = len(docs)
        self._notice_of = [d.get("notice_id") for d in docs]
        self._length_norm = [k1 * (1 - b + b * n / (self.avg or 1)) for n in self.len]

    def _search_one(self, query: str, allowed_notices: set[str] | None = None,
                    top: int = 20) -> list[tuple[float, dict]]:
        scores: dict[int, float] = {}
        notice_of, norm, gain = self._notice_of, self._length_norm, self.k1 + 1
        for t in dict.fromkeys(tokenize(query)):  # set은 실행마다 순서가 달라 동점 순서가 바뀐다
            post = self.index.get(t)
            if not post:
                continue
            idf = math.log(1 + (self.n - len(post) + 0.5) / (len(post) + 0.5))
            for i, tf in post:
                if allowed_notices is not None and notice_of[i] not in allowed_notices:
                    continue
                scores[i] = scores.get(i, 0.0) + idf * tf * gain / (tf + norm[i])
        best = heapq.nsmallest(top, scores.items(), key=lambda x: -x[1])  # sorted(...)[:top]과 같은 순서(동점은 먼저 나온 것)
        return [(s, self.docs[i]) for i, s in best]

    @staticmethod
    def query_variants(query: str) -> list[str]:
        """Keep the original wording and add a punctuation/spacing-free Korean form."""
        normalized = unicodedata.normalize("NFKC", " ".join((query or "").split())).casefold()
        compact = COMPACT.sub("", normalized)
        return list(dict.fromkeys(value for value in (normalized, compact) if value))

    def search(self, query: str, allowed_notices: set[str] | None = None, top: int = 20) -> list[tuple[float, dict]]:
        variants = self.query_variants(query)
        if len(variants) < 2:
            return self._search_one(variants[0] if variants else "", allowed_notices, top)

        # Keep BM25 score scale for downstream region and eligibility boosts.
        # Add a small normalized contribution from the compact form so it can
        # break close ties and add spacing-variant candidates without
        # overwhelming the original query.
        primary = self._search_one(variants[0], allowed_notices, top)
        secondary = self._search_one(variants[1], allowed_notices, top)
        if not primary:
            return secondary
        primary_scores = {self.doc_positions[id(doc)]: score for score, doc in primary}
        secondary_scores = {self.doc_positions[id(doc)]: score for score, doc in secondary}
        primary_max = max(primary_scores.values(), default=0.0)
        secondary_max = max(secondary_scores.values(), default=0.0)
        fused = {index: score + QUERY_NORMALIZED_WEIGHT * primary_max *
                 (secondary_scores.get(index, 0.0) / secondary_max if secondary_max else 0.0)
                 for index, score in primary_scores.items()}
        for index, score in secondary_scores.items():
            if index not in fused:
                fused[index] = QUERY_NORMALIZED_WEIGHT * primary_max * score / secondary_max if secondary_max else 0.0
        best = sorted(fused.items(), key=lambda item: (-item[1], item[0]))[:top]
        return [(score, self.docs[i]) for i, score in best]

    def coverage(self, query: str, allowed_notices: set[str] | None = None) -> float:
        """가장 좋은 청크 점수 ÷ 질의 낱말이 모두 한 번씩 맞을 때의 점수 상한(0~1에 가깝다). 질의 길이에 덜 휘둘리는 '얼마나 맞나' 값."""
        cap = 0.0
        for t in dict.fromkeys(tokenize(query)):
            post = self.index.get(t)
            if post:
                cap += math.log(1 + (self.n - len(post) + 0.5) / (len(post) + 0.5)) * (self.k1 + 1)
        # Coverage drives the existing no-match safety gate. Keep its raw BM25
        # semantics independent of the expanded ranking path.
        top = self._search_one(query, allowed_notices, top=1)
        return (top[0][0] / cap) if top and cap else 0.0
