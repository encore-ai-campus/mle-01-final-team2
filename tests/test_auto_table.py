"""정해진 표로 읽은 신청 대상(tools/auto_table.py)을 신청자마다 판정하는 시험. 모델과 DB를 부르지 않는다."""
from datetime import date

import pytest

from tools import auto_table as at
from tools.graphrag.evaluator import Profile
from tools.graphrag.label_eval import resolve_region
from tools.requirement_review_queue import source_hash


def c(kind, quote, values=(), low=None, high=None, when="now"):
    return {"kind": kind, "quote": quote, "values": list(values), "min": low, "max": high, "min_include": True, "max_include": True, "when": when}


def table(common=(), tracks=(), complete=True):
    return {"common": list(common), "tracks": [{"conditions": list(t)} for t in tracks], "exclusions": [], "complete": complete}


def verdict(*a, **kw):
    return judge(*a, **kw)[0]


def judge(text, tables, where="부산광역시", title="2026년 지원사업", **kw):
    row = {"notice_id": "T1", "source_text": text, "source_hash": source_hash(text), "source_field": "target", "notice_meta": {"title": title}}
    p = Profile(**{"region": resolve_region(where)[0], "business_age_years": 3, "employees": 5, "sme_status": "certified", "business_types": [], **kw})
    return at.Judge(row, tables if isinstance(tables, list) else [tables] * 3, date(2026, 12, 24)).verdict(p)


BUSAN = c("region", "부산광역시 소재", ["부산광역시"])


def test_region_decides():
    t = table([BUSAN])
    assert verdict("부산광역시 소재 기업", t) == "충족"
    assert verdict("부산광역시 소재 기업", t, "대구광역시") == "미충족"


@pytest.mark.parametrize("when", ["future_or_wish", "after_selection", "formality"])
def test_only_present_conditions_count(when):
    text = "부산광역시 소재 기업으로 수출을 희망하는 기업"
    assert verdict(text, table([BUSAN, c("other", "수출을 희망하는", when=when)])) == "충족"
    assert verdict(text, table([BUSAN, c("other", "수출을 희망하는")])) == "기본충족"


def test_planned_move_never_rejects():
    text = "부산광역시 소재 또는 이전 예정인 기업"
    assert verdict(text, table([c("region", "부산광역시 소재 또는 이전 예정", ["부산광역시"], when="future_or_wish")]), "대구광역시") != "미충족"


def test_reject_and_full_pass_need_three_equal_reads():
    text = "부산광역시 소재 기업"
    good, empty = table([BUSAN]), table()
    assert verdict(text, [good, good, empty], "대구광역시") == "확인필요"
    assert verdict(text, [good, good, empty]) == "기본충족"
    assert verdict(text, [good, empty, None]) == "확인필요"


def test_quote_missing_from_source_is_not_trusted():
    assert verdict("전국 기업", table([BUSAN]), "대구광역시") == "확인필요"


def test_any_track_is_enough():
    text = "부산광역시 소재 기업 또는 대구광역시 소재 기업"
    t = table(tracks=[[BUSAN], [c("region", "대구광역시 소재", ["대구광역시"])]])
    assert verdict(text, t, "대구광역시") == "충족"
    assert verdict(text, t, "인천광역시") == "미충족"


def test_unchecked_exception_track_does_not_pass_a_mismatch():
    text = "업력 7년 이하 기업 또는 졸업기업"
    t = table(tracks=[[c("business_age_years", "업력 7년 이하", high=7)], [c("other", "또는 졸업기업")]])
    assert verdict(text, t) == "충족"
    assert verdict(text, t, business_age_years=12) == "확인필요"


def test_unfinished_reading_never_gives_full_pass_or_age_reject():
    text = "업력 7년 이하 기업 등"
    t = table([c("business_age_years", "업력 7년 이하", high=7)], complete=False)
    assert verdict(text, t) == "기본충족"
    assert verdict(text, t, business_age_years=12) == "확인필요"


def test_region_only_in_title_asks_when_it_differs():
    t = table([c("region", "[부산]", ["부산광역시"])])
    assert verdict("중소기업이면 신청 가능", t, title="[부산] 2026년 지원사업") == "충족"
    assert verdict("중소기업이면 신청 가능", t, "대구광역시", "[부산] 2026년 지원사업") == "확인필요"
    assert verdict("제조기업", table([c("other", "제조기업")]), "대구광역시", "[부산] 2026년 지원사업") == "확인필요"
    assert verdict("제조기업", table([c("other", "제조기업")]), title="[부산] 2026년 지원사업") == "기본충족"


def test_planned_move_is_open_to_other_regions_even_with_title():
    text = "부산광역시 소재 또는 이전 예정인 제조기업"
    t = table([c("region", "부산광역시 소재 또는 이전 예정", ["부산광역시"], when="future_or_wish"), c("other", "제조기업")])
    assert verdict(text, t, "대구광역시", "[부산] 2026년 지원사업") == "기본충족"


def test_owner_address_elsewhere_asks():
    text = "사업주의 주민등록상 주소지가 태백시 소재의 사업장"
    assert verdict(text, table([c("other", text)]), "대구광역시") == "확인필요"


def test_basic_pass_always_says_what_to_check():
    good = table([BUSAN])
    assert judge("부산광역시 소재 기업", [good, good, table()]) == ("기본충족", ["세 번 읽은 결과가 서로 달라 신청 대상을 공고에서 확인"])


def test_batch_judges_say_the_same_as_one_by_one():
    """서비스는 여러 공고를 한꺼번에 준비한다. 하나씩 준비한 것과 판정이 같고, 깨진 표 하나가 나머지를 막지 않는다."""
    text = "부산광역시에 있는 기업, 창업 7년 이내"
    base = {"when": "now", "min": None, "min_include": False, "max": None, "max_include": False, "values": []}
    busan = {**base, "quote": "부산광역시에 있는 기업", "kind": "region", "values": ["부산광역시"]}
    years = {**base, "quote": "창업 7년 이내", "kind": "business_age_years", "max": 7, "max_include": True}
    table = lambda *c: {"common": list(c), "tracks": [], "exclusions": [], "complete": True}  # noqa: E731
    rows = [{"notice_id": f"N{n}", "source_text": text, "notice_meta": {"title": "지원"}, "tables": t} for n, t in enumerate(
        ([table(busan, years)] * 3, [table(busan), table(busan, years), table(busan, years)], [table(), table(years), None]))]
    got, failed = at.judges([*rows, {**rows[0], "notice_id": "깨짐", "tables": [{"common": 1, "tracks": []}] * 3}], date(2026, 12, 24))
    assert failed == 1 and list(got) == ["N0", "N1", "N2"]
    for r in rows:
        alone = at.Judge(r, r["tables"], date(2026, 12, 24))
        for p in (Profile(region=resolve_region("부산광역시")[0], business_age_years=3), Profile(region=resolve_region("대구광역시")[0], business_age_years=9), Profile()):
            assert got[r["notice_id"]].decide(p) == alone.decide(p)


def test_company_size_called_a_formality_still_counts():
    text = "부산광역시 소재 「소상공인기본법」에 따른 소상공인"
    t = table([BUSAN, c("company_type", "「소상공인기본법」에 따른 소상공인", ["소상공인"], when="formality")])
    assert verdict(text, t, business_types=["소상공인"]) == "충족"
    assert verdict(text, t, business_types=[], sme_status=None) == "확인필요"


def test_age_and_address_on_the_agreement_date_are_requirements():
    text = "주민등록상 주소지가 경주시 (협약일 기준) / 19세 이상 39세 이하 (협약일 기준)"
    home = c("region", "주민등록상 주소지가 경주시 (협약일 기준)", ["경상북도 경주시"], when="after_selection")
    age = c("representative_age", "19세 이상 39세 이하 (협약일 기준)", low=19, high=39, when="after_selection")
    assert verdict(text, table([age]), founder_age=45) == "확인필요"
    assert verdict(text, table([age]), founder_age=30) == "충족"
    assert verdict(text, table([home])) == "확인필요"  # 사업장이 부산이라고 탈락시키지 않는다


def test_moving_after_selection_is_still_not_a_requirement():
    text = "선정 후 협약일 기준 3개월 안에 부산광역시로 이전"
    assert verdict(text, table([c("region", text, ["부산광역시"], when="after_selection")]), "대구광역시") != "미충족"


def test_nothing_checked_is_not_a_full_pass():
    """'~ 관련 수요기업', '~ 수출(예정)업체'를 앞으로의 일로 읽으면 확인한 조건이 하나도 없다. 업종을 모르는 회사에 '조건 충족'이라고 하지 않는다."""
    text = "다이캐스팅 부품 관련 수요기업"
    t = table([c("other", text, when="future_or_wish")])
    assert judge(text, t) == ("기본충족", [text])
    assert judge(text, table(tracks=[[c("other", text, when="future_or_wish")]])) == ("기본충족", [text])


def test_checked_condition_or_no_condition_keeps_full_pass():
    text = "부산광역시 소재 기업 또는 다이캐스팅 부품 관련 수요기업"
    wish = c("other", "다이캐스팅 부품 관련 수요기업", when="future_or_wish")
    assert verdict(text, table([BUSAN, wish])) == "충족"
    assert verdict(text, table(tracks=[[wish], [BUSAN]])) == "충족"  # 확인한 갈래가 있으면 그 갈래로 통과
    assert verdict(text, table(tracks=[[wish], [BUSAN]]), "대구광역시") == "기본충족"
    assert verdict("사업자등록을 한 기업", table([c("other", "사업자등록을 한 기업", when="formality")])) == "충족"


# ---------- 본사가 다른 지역이어도 공장·지점이 있으면 되는 공고(128401, 2026-12-27) ----------
BRANCH = ["강원특별자치도에 본사를 두거나, 본사가 미 운용중인 지역(서울, 세종)에 있으면서 강원특별자치도에 연구소 또는 공장이 있는 기업",
          "강원특별자치도 소재 기업 ※ 본점이 강원특별자치도 외 지역이라도 분점, 지점이 강원특별자치도 소재이면 인정",
          "강원특별자치도 소재 기업 (단, 본사가 타 지역에 위치한 강원 관내 '종된 사업장' 포함)"]


@pytest.mark.parametrize("text", BRANCH)
def test_head_office_elsewhere_with_a_local_site_asks(text):
    t = table([c("region", "강원특별자치도", ["강원특별자치도"])])
    v, why = judge(text, t, "서울특별시")
    assert v == "확인필요" and "공장" in why[0]
    assert verdict(text, t, "강원특별자치도") == "충족"


def test_local_site_exception_does_not_excuse_business_age():
    text = BRANCH[0] + ". 업력 7년 이하"
    t = table([c("region", "강원특별자치도", ["강원특별자치도"]), c("business_age_years", "업력 7년 이하", high=7)])
    assert verdict(text, t, "서울특별시", business_age_years=12) == "미충족"


@pytest.mark.parametrize("text", ["부산광역시 소재 기업. 본사가 타 지역인 경우 지점이 있어도 제외", "부산광역시에 본사 또는 공장이 있는 기업",
                                  "부산광역시 소재 기업. 선정 뒤 본사를 다른 지역으로 옮기면 지원금 환수"])
def test_other_region_still_rejected_without_the_exception(text):
    assert verdict(text, table([c("region", "부산광역시", ["부산광역시"])]), "서울특별시") == "미충족"
