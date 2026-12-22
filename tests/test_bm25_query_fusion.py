from tools.graphrag.search import BM25


def _chunk(chunk_id: str, notice_id: str, text: str) -> dict:
    return {"chunk_id": chunk_id, "notice_id": notice_id, "text": text}


def test_compact_korean_query_recovers_spacing_variant() -> None:
    docs = [
        _chunk("n1#0", "n1", "창업지원"),
        _chunk("n2#0", "n2", "지역 자금 사업"),
    ]
    bm25 = BM25(docs)

    assert bm25._search_one("창 업 지 원", top=2) == []
    hits = bm25.search("창 업 지 원", top=2)

    assert [doc["notice_id"] for _, doc in hits] == ["n1"]


def test_query_fusion_keeps_scope_and_unique_chunks() -> None:
    docs = [
        _chunk("n1#0", "n1", "창업지원 사업 공고"),
        _chunk("n2#0", "n2", "창업 지원 사업"),
    ]
    bm25 = BM25(docs)

    hits = bm25.search("창업 지원 사업", {"n2"}, top=10)

    assert [doc["notice_id"] for _, doc in hits] == ["n2"]
    assert len({doc["chunk_id"] for _, doc in hits}) == len(hits)


def test_single_variant_keeps_existing_bm25_score_and_coverage() -> None:
    docs = [_chunk("n1#0", "n1", "창업 지원 사업")]
    bm25 = BM25(docs)
    expected = bm25._search_one("창업지원", top=1)

    assert bm25.search("창업지원", top=1) == expected
    assert 0.0 <= bm25.coverage("창업지원") <= 1.0
