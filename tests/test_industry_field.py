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


@pytest.mark.parametrize("quote,limited", [
    # 이름 목록에 없는 업종
    ("국내 주얼리 기업", True),
    ("국내 중소형조선소(수리조선), 조선기자재 업체 등", True),
    ("당진시 소재 철강산업 및 전·후방 기업", True),
    ("국내외 관광객을 유치한 여행업체", True),
    ("여객운송업", True),
    ("제조업 또는 지식기반서비스업", True),
    ("소재․부품․장비 관련 기업", True),
    ("반려동물 용품을 판매하는 업체", True),
    ("융ㆍ복합 가전 및 전후방 연관 기업", True),
    ("로봇 및 자동화 전문기업", True),
    ("전·후방 연관 기업", True),
    ("뿌리 업종 기업", True),
    ("초중등교육법 제2조의 규정에 의한 학교", True),  # 기업은 이 갈래로 신청할 수 없다
    # 업종이 아닌 꾸밈말, 기관 이름
    ("중소기업 및 중견기업", False),
    ("수출 및 내수 기업", False),
    ("국내 중소·중견기업", False),
    ("우수 협력업체 및 참여기업", False),
    ("수출 유망 스타트업", False),
    ("공고일 현재 휴·폐업 중이 아닌 사업자", False),
    ("재하도급 업체", False),
    ("한국탄소산업진흥원 협력 기업", False),
    ("산업단지 입주기업", False),
    ("산업재해보상보험에 가입한 사업주", False),
    ("1인 창조기업", False),
    ("춘천시 소재 기업", False),
])
def test_unlisted_industry(quote, limited):
    assert industries.required(quote) is limited


def test_home_and_farmland_are_not_the_business_region():
    """'관내 소재 농지', '관내 주민등록'을 사업장 지역으로 읽어 다른 지역 기업을 미충족으로 내지 않는다."""
    c = {"kind": "region", "when": "now", "values": ["경상남도 산청군"]}
    assert at._now({**c, "quote": "관내 소재 농지"})["kind"] == "other"
    assert at._now({**c, "quote": "신청일 기준 관내 주민등록이 되어 있으며"})["kind"] == "other"
    assert at._now({**c, "quote": "주민등록 또는 사업장이 관내에 있는 자"})["kind"] == "region"
    assert at._now({**c, "quote": "산청군 소재 기업"})["kind"] == "region"


def test_backslash_in_the_source_does_not_hide_the_quote():
    text = r"가. 지원대상 : 도내\* 중소기업"
    a, b = at._anchor(text, "도내* 중소기업")
    assert text[a:b] == r"도내\* 중소기업"
    assert at._anchor(text, "시내* 중소기업") is None
