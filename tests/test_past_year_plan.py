"""해가 지난 통합 공고는 모집 중으로 보지 않는다."""
from datetime import date
from unittest.mock import patch

import pytest

from tools.graphrag.clock import past_year_plan
from tools.graphrag.engine import Engine
from tools.send_alerts import _is_open

NOW = date(2027, 1, 2)
TBD = "VARIES_OR_TBD"


@pytest.mark.parametrize("title", [
    "2026년 중앙부처 및 지자체 창업지원사업 통합 공고",
    "제조 DX멘토단 활용지원(2026년 스마트 제조혁신 지원사업 통합 공고)",
    "2026년 중소기업 수출지원사업 통합공고",
])
def test_past_year_plan_is_closed(title):
    assert past_year_plan(title, TBD, None, NOW)
    assert not past_year_plan(title, TBD, None, date(2026, 12, 31))  # 그해에는 그대로 둔다


@pytest.mark.parametrize("title,kind,deadline", [
    ("2027년 중앙부처 및 지방정부 창업지원사업 통합 공고", TBD, None),
    ("2026~2027년 수출지원사업 통합 공고", TBD, None),
    ("창업지원사업 통합 공고", TBD, None),  # 해를 모른다
    ("2026년 여성기업 육성사업 공고", TBD, None),  # 통합 공고가 아니다
    ("[경기] 용인시 2026년 IP 컨설팅 통합 공고", "ALWAYS_OPEN", None),
    ("2026년 실증지원 통합 공고", "UNTIL_BUDGET_EXHAUSTED", None),
    ("2026년 연구개발사업 통합 공고", "DATE_RANGE", "2027-01-29"),
    (None, TBD, None),
])
def test_others_are_untouched(title, kind, deadline):
    assert not past_year_plan(title, kind, deadline, NOW)


def test_list_and_mail_use_the_same_rule():
    row = {"notice_id": "T:1", "title": "2026년 소상공인 지원사업 통합 공고", "is_open": True, "apply_status_kind": TBD}
    e = Engine.__new__(Engine)
    e._live, e._as_of = True, None
    with patch("tools.graphrag.engine.today_kst", return_value=NOW):
        assert not e.is_open({**row, "deadline": None})
        assert e.is_open({**row, "title": "2027년 소상공인 지원사업 통합 공고", "deadline": None})
    assert not _is_open({**row, "application_end": None}, NOW)
    assert _is_open({**row, "title": "2027년 소상공인 지원사업 통합 공고", "application_end": None}, NOW)
