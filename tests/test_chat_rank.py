"""챗봇 추천 순서(2026-12-28): 제목에 주제가 적힌 공고를 먼저, 질문에 없는 업종만 받는 공고를 뒤로. 판정과 공고 찾기 화면 순서는 그대로다."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tools.graphrag import label_eval
from tools.graphrag.engine import Engine, title_match
from tools.graphrag.evaluator import Profile
from tools.graphrag.industries import limited_to


def ev(i, *quotes, verdict="NEEDS_CHECK"):
    conds = [SimpleNamespace(cond_id=f"{i}-{n}", attribute="자격 조건", status="UNKNOWN", strength="hard", evidence=q, reason="", flags=[], path=None) for n, q in enumerate(quotes)]
    return {"notice_id": f"N{i}", "verdict": verdict, "structured": "UNKNOWN", "reasons": [], "conditions": conds, "requirements": []}


def ids(titles, judged, hits, q, **kw):
    e = Engine.__new__(Engine)
    e.rg, e._live = label_eval.rg(), True
    e.by_id = {f"N{i}": {"notice_id": f"N{i}", "source": "BIZINFO", "title": t} for i, t in enumerate(titles)}
    words = [(s, {"notice_id": f"N{i}"}) for i, s in hits]
    with patch.object(Engine, "evaluate_all", return_value=judged):
        return [r["notice_id"] for r in e.query(Profile(), q, 5, search=lambda *a, **k: words, **{"fit_first": True, **kw})["results"]]


def test_title_match_counts_rare_words_and_ignores_spaces():
    m = title_match("온라인 판로 지원", {"A": "2026년 소상공인 온라인판로 지원사업", "B": "안전 현장개선 지원사업", "C": "수출 지원사업", "D": "창업 교육"})
    assert m["A"] == pytest.approx(1) and m["B"] < 0.2 and "D" not in m
    assert title_match("", {"A": "가"}) == {} == title_match("없는말", {"A": "가"})


def test_notice_with_topic_in_title_comes_first():
    """검색 점수가 비슷하면 첨부 한 구절만 맞은 공고보다 제목이 맞는 공고가 먼저다. 검색이 놓친 공고도 들어온다."""
    titles = ["안전 현장개선 지원사업", "기술코칭 참여기업 모집", "소상공인 온라인판로 지원사업", "창업 교육"]
    judged = [ev(i) for i in range(4)]
    hits = [(0, .031), (1, .030)]
    q = "온라인 판로 지원사업 추천해줘"
    assert ids(titles, judged, [*hits, (2, .020)], q)[0] == "N2"
    assert "N2" in ids(titles, judged, hits, q) and "N3" not in ids(titles, judged, hits, q)
    assert ids(titles, judged, hits, q, fit_first=False) == ["N0", "N1"]  # 공고 찾기 화면은 그대로


@pytest.mark.parametrize("q, first", [("내 조건에 맞는 수출 공고 알려줘", "N1"), ("내 조건에 맞는 수산물 수출 공고 알려줘", "N0")])
def test_other_industry_goes_behind_unless_asked(q, first):
    """제목에는 없고 조건에만 업종이 적힌 공고(운영에서 '무역상담회'가 앞에 나왔다). 빼지는 않는다."""
    got = ids(["2027년 수출 상담회", "2026년 수출 바우처"], [ev(0, "국내 수산식품 수출업체"), ev(1)], [(0, .032), (1, .031)], q)
    assert got[0] == first and set(got) == {"N0", "N1"}


def test_met_notice_is_not_pushed_back_by_industry():
    assert ids(["수출 식품 기업 지원", "수출 바우처"], [ev(0, verdict="ELIGIBLE"), ev(1)], [(0, .03), (1, .032)], "내 조건에 맞는 수출 공고 알려줘")[0] == "N0"


@pytest.mark.parametrize("quote, limited", [("국내 수산식품 수출업체", True), ("음식점업 제외", False), ("식품 기업 우대", False), ("제조업, 관광업, 건설업 등 중소기업", False), ("중소기업", False)])
def test_limited_to(quote, limited):
    assert bool(limited_to("참가기업 모집 공고", [quote])) is limited
