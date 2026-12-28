"""업종 칸(2026-12-28): 화면의 업종 이름, 판정, 비어 있는 조건 안내, 계정 저장과 알림이 서로 맞는지."""
import re
from datetime import date
from pathlib import Path

import pytest

from api.routers.alerts import _clean_form
from api.services import auto_table_verdict
from tools import auto_table as at
from tools.graphrag import industries
from tools.graphrag.evaluator import Profile, basic_conditions_met, missing_inputs
from tools.graphrag.label_eval import resolve_region
from tools.requirement_review_queue import source_hash
from tools.send_alerts import profile_from_form

BASE = {"notice_id": "N", "verdict": "NEEDS_CHECK", "structured": "UNKNOWN", "reasons": [], "conditions": [], "requirements": []}


def judged(quote, **kw):
    text = f"부산광역시 소재 기업. {quote}"
    cond = {"kind": "other", "quote": quote, "values": [], "min": None, "max": None, "min_include": True, "max_include": True, "when": "now"}
    here = {**cond, "kind": "region", "quote": "부산광역시 소재", "values": ["부산광역시"]}
    row = {"notice_id": "N", "source_text": text, "source_hash": source_hash(text), "source_field": "target", "notice_meta": {"title": "지원사업"}}
    judge = at.Judge(row, [{"common": [here, cond], "tracks": [], "exclusions": [], "complete": True}] * 3, date(2026, 12, 28))
    return auto_table_verdict.result(BASE, judge, Profile(region=resolve_region("부산광역시")[0], business_age_years=3, employees=5, sme_status="certified", business_types=[], **kw))


def test_screen_names_are_the_judge_names():
    src = Path("web/lib/profile.ts").read_text(encoding="utf8")
    names = re.findall(r'"([^"]+)"', re.search(r"INDUSTRY_SECTORS = \[(.*?)\]", src, re.S)[1])
    assert names == [label for label, _ in industries.INDUSTRIES.values()]
    assert [industries.named(n) for n in names] == [{k} for k in industries.INDUSTRIES]  # 이름 하나가 업종 하나만 가리킨다


def test_blank_industry_points_to_the_field():
    r = judged("국내 식품 제조기업")
    assert not basic_conditions_met(r)
    assert missing_inputs(r) == {"industry"}
    c = next(c for c in r["conditions"] if c.attribute == "industry")
    assert c.reason.startswith("업종 미입력") and c.evidence == "국내 식품 제조기업"


def test_quote_words_do_not_point_to_other_fields():
    assert missing_inputs(judged("제조업 매출 비중이 있는 중소기업")) == {"industry"}


@pytest.mark.parametrize("quote,picked,met", [
    ("국내 식품 제조기업", ["농림수산·식품"], True),
    ("국내 식품 제조기업", ["제조업"], False),  # 기계 제조사도 제조업이다
    ("국내 식품 제조기업", ["제조업", "농림수산·식품"], True),
    ("제조업, 건설업을 영위하는 기업", ["제조업"], True),
    ("건설업 또는 제조업을 영위하는 기업", ["제조업"], True),
    ("국내 제조기업", ["제조업"], True),
    ("국내 제조기업", ["관광·숙박"], False),
])
def test_picked_industry(quote, picked, met):
    r = judged(quote, industry_sectors=picked)
    assert basic_conditions_met(r) is met
    assert missing_inputs(r) == set()  # 이미 넣었으니 또 넣으라고 하지 않는다
    assert r["verdict"] == "NEEDS_CHECK"  # 업종만으로 충족이나 미충족으로 단정하지 않는다


def test_saved_condition_keeps_industry_for_alerts():
    form = {"region": "REGION:2600000000", "industry_sectors": ["제조업"]}
    assert _clean_form(form) == form
    assert profile_from_form(form)["industry_sectors"] == ["제조업"]
    assert profile_from_form({"region": "REGION:2600000000", "industry_sectors": []})["industry_sectors"] is None
