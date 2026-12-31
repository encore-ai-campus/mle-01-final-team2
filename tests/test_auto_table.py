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
    assert verdict("수출기업", table([c("other", "수출기업")]), "대구광역시", "[부산] 2026년 지원사업") == "확인필요"
    assert verdict("수출기업", table([c("other", "수출기업")]), title="[부산] 2026년 지원사업") == "기본충족"


def test_planned_move_is_open_to_other_regions_even_with_title():
    text = "부산광역시 소재 또는 이전 예정인 수출기업"
    t = table([c("region", "부산광역시 소재 또는 이전 예정", ["부산광역시"], when="future_or_wish"), c("other", "수출기업")])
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


@pytest.mark.parametrize("kind", ["region", "other"])
@pytest.mark.parametrize("home", ["경주시인", "경주시<br>", "경주시(협약일 기준)", "경주시이고", "경주시민인", "‘경주시’"])
def test_home_town_is_read_whatever_follows_its_name(home, kind):
    """'경주시인 자', '경주시<br>'에서 지역을 못 읽어 다른 지역 사람이 통과하던 오류(128437, 2026-12-30)."""
    now = f"주민등록상 주소지가 {home} 청년"
    due = f"주민등록상 주소지가 {home} (최종 합격자 협약일 기준)"
    for quote, when in ((now, "now"), (due, "after_selection")):
        t = table([c(kind, quote, ["경상북도 경주시"], when=when)])
        assert verdict(quote, t, "부산광역시") == "확인필요"
        assert verdict(quote, t, "경상북도 경주시") == "기본충족"


def test_home_town_that_is_only_preferred_or_moved_to_is_not_a_requirement():
    for quote, when in (("주민등록지 기준 경기도민 우대", "now"), ("협약일 기준 3개월 안에 경주시로 주민등록 이전 가능한 자", "after_selection")):
        ok = c("company_type", "소상공인", ["소상공인"])
        assert verdict(f"소상공인 / {quote}", table([ok, c("other", quote, when=when)]), "부산광역시", business_types=["소상공인"]) != "확인필요"


@pytest.mark.parametrize(("quote", "want"), [
    ("국제무역 종사기업", "기본충족"),
    ("디스플레이 특화단지 내 입주기업", "기본충족"),
    ("평동산업단지 내 입주 중소 제조기업", "확인필요"),  # 단지 이름을 빼도 제조기업이 남는다
    ("온라인 판매 가능 상품(식품, 가공품, 공산품 등)을 보유", "기본충족"),
    ("관내 전통시장·상점가·골목형상점가 소속 소상공인", "기본충족"),
    ("기술 기반의 창업(자)", "기본충족"),
    ("딥테크 분야 기술 기반 기업", "확인필요"),
    ("기술기반 조선기자재 기업", "확인필요"),
])
def test_words_that_only_look_like_a_trade(quote, want):
    """무역 종사·단지 이름·시장 소속·기술기반은 업종이 아니다. 빼고 남은 말에 업종이 있으면 그대로 확인 필요다(2026-12-30)."""
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)])) == want


def test_company_does_not_pass_as_a_nonprofit():
    text = "중소기업 / 국내협·단체등비영리법인"
    t = table(tracks=[[c("company_type", "중소기업", ["중소기업"])], [c("other", "국내협·단체등비영리법인")]])
    assert verdict(text, t) == "충족"
    assert verdict(text, t, sme_status=None) == "확인필요"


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


@pytest.mark.parametrize("text", ["부산광역시에 본사 또는 공장이 있는 기업", "본사(연구소) 또는 공장이 부산광역시 내 소재한 기업", "부산광역시 소재(본사, 공장, 연구소 등 1개 이상) 기업",
                                  "본사, 주사무소 또는 사업장 중 하나 이상이 부산광역시에 소재한 기업", "본사(또는 공장, 연구소)의 소재지가 부산광역시인 기업",
                                  "부산광역시 내 본사 또는 공장 또는 연구소가 위치한 기업", "본사가 부산광역시에 사업자등록을 완료한 기업 또는 공장이 부산광역시에 소재한 기업", "본사가 부산광역시에 소재하거나 공장이 부산광역시에 소재한 기업",
                                  "부산광역시에 본점을 둔 중소기업 또는 부산광역시에 공장등록 된 제조업체", "본사와 공장 중 1개 이상이 부산광역시에 소재한 기업",
                                  "본사 또는 공장이 부산광역시에 소재하고 서류를 모두 제출한 기업", "공장 또는 본사가 부산광역시에 있는 기업"])
def test_either_head_office_or_site_asks(text):
    """신청자는 소재지를 하나만 적으므로 그 지역에 공장이 있는지 모른다. 탈락으로 확정하지 않는다."""
    t = table([c("region", "부산광역시", ["부산광역시"])])
    v, why = judge(text, t, "서울특별시")
    assert v == "확인필요" and "공장" in why[0]
    assert verdict(text, t, "부산광역시") == "충족"


@pytest.mark.parametrize("quote", ["공장이 부산광역시에 소재한 기업", "부산광역시 관내 공장이 있는 기업", "부산광역시에 지점을 둔 기업", "부산광역시에 본점 또는 주사업장이 있는 기업", "본사 또는 주된 사업장의 소재지가 부산광역시인 기업"])
def test_local_plant_alone_asks(quote):
    """공장·지점이나 주사업장이 그 지역에 있으면 되는 공고는 본사 소재지만 보고 탈락시키지 않는다(2026-12-29)."""
    t = table([c("region", quote, ["부산광역시"])])
    assert verdict(quote, t, "서울특별시") == "확인필요" and verdict(quote, t, "부산광역시") == "충족"


@pytest.mark.parametrize("quote", ["본사 및 공장이 부산광역시에 소재한 기업", "본사와 공장이 부산광역시에 소재한 기업", "부산광역시에 공장이 없는 기업", "공장을 부산광역시로 이전할 예정인 기업", "공장등록을 마친 부산광역시 소재 기업", "본점 또는 주사업장이 부산광역시에 모두 있는 기업"])
def test_plant_rule_leaves_other_wordings_alone(quote):
    assert verdict(quote, table([c("region", quote, ["부산광역시"])]), "서울특별시") == "미충족"


@pytest.mark.parametrize("quote,text", [
    ("부산광역시 지역내 소재한", "부산광역시 지역내 소재한 아래 과제별 요건에 해당하는 건설현장 및 사업장"),
    ("부산광역시에 사업장을 둔", "부산광역시에 사업장을 둔 중소기업. 제조업은 신청일 현재 관내 1년 이상 공장등록하고 가동중인 기업")])
def test_local_field_or_registered_plant_asks(quote, text):
    """공사 현장이나 공장이 그 지역에 있으면 되는 공고는 본사 소재지만 보고 탈락시키지 않는다(2026-12-30)."""
    t = table([c("region", quote, ["부산광역시"])])
    assert verdict(text, t, "서울특별시") == "확인필요" and verdict(text, t, "부산광역시") == "충족"


@pytest.mark.parametrize("quote,text", [
    ("부산광역시에 사업장을 둔", "부산광역시에 사업장을 둔 소상공인"),
    ("부산광역시에 사업장을 둔", "부산광역시에 사업장을 둔 중소기업. 본사가 관내에 있고 관내 공장등록을 마친 기업"),
    ("부산광역시에 사업장을 둔", "부산광역시에 사업장을 둔 기업. 제외: 관내 공장등록이 없는 기업"),
    ("부산광역시에 소재한", "부산광역시에 소재한 기업. 현장 평가를 거쳐 선정"),
    ("부산광역시에 소재한", "부산광역시에 소재한 본사가 직접 시공하는 건설현장")])
def test_field_and_plant_rules_leave_other_wordings_alone(quote, text):
    assert verdict(text, table([c("region", quote, ["부산광역시"])]), "서울특별시") == "미충족"


def test_local_site_exception_does_not_excuse_business_age():
    text = BRANCH[0] + ". 업력 7년 이하"
    t = table([c("region", "강원특별자치도", ["강원특별자치도"]), c("business_age_years", "업력 7년 이하", high=7)])
    assert verdict(text, t, "서울특별시", business_age_years=12) == "미충족"


@pytest.mark.parametrize("text", ["부산광역시 소재 기업. 본사가 타 지역인 경우 지점이 있어도 제외", "부산광역시에 본사 및 공장이 있는 기업", "부산광역시에 본사 또는 주사무소가 있는 기업", "부산광역시에 사업장이 있는 기업",
                                  "부산광역시에 본사, 공장이 모두 있는 기업", "본사, 공장 두 곳이 부산광역시에 소재한 기업", "본사, 공장이 부산광역시에 모두 소재한 기업",
                                  "본사와 공장 중 1개 이상을 부산광역시에 이전할 예정인 기업", "부산광역시 소재 기업. 제출 서류: 본사 또는 공장의 부산광역시 소재 증명", "본사/지점을 부산광역시에 이전/설립 예정인 기업",
                                  "부산광역시 소재 기업. 제출 서류: 본사 또는 공장 사진", "부산광역시 소재 기업 제출서류 본사 또는 공장 사진", "부산광역시 소재 기업으로 신청일 현재 정상 영업 중인 중소기업이어야 함. 제출 서류: 본사 또는 공장 사진",
                                  "부산광역시 소재 기업. 선정 뒤 본사를 다른 지역으로 옮기면 지원금 환수"])
def test_other_region_still_rejected_without_the_exception(text):
    assert verdict(text, table([c("region", "부산광역시", ["부산광역시"])]), "서울특별시") == "미충족"


def test_title_region_uses_body_evidence_found_by_the_other_reads():
    """같은 지역을 두 번은 본문에서, 한 번은 제목에서 옮겼으면 본문 근거를 쓴다. 본문 근거가 하나뿐이거나 지역이 다르면 그대로 확인 필요다."""
    text, title = "부산광역시 소재 기업", "[부산] 2026년 지원사업"
    body, head = table([BUSAN]), table([c("region", "[부산]", ["부산광역시"])])
    assert verdict(text, [body, head, body], "대구광역시", title) == "미충족"
    assert verdict(text, [body, head, body], title=title) == "충족"
    assert verdict(text, [body, head, head], "대구광역시", title) == "확인필요"
    assert verdict(text, [head] * 3, "대구광역시", title) == "확인필요"
    other = table([c("region", "부산광역시 소재", ["부산광역시 사상구"])])
    assert verdict(text, [other, head, other], "대구광역시", title) == "확인필요"


def test_bare_region_name_in_the_body_is_not_evidence():
    """본문에 지역 이름만 있으면(문의처 등) 소재지를 요구한 문구가 아니다."""
    text, title = "음식점 영업주. 문의: 광양시 식품위생과", "[전남] 광양시 2026년 지원사업"
    bare, head = table([c("region", "광양시", ["전라남도 광양시"])]), table([c("region", "[전남] 광양시", ["전라남도 광양시"])])
    assert verdict(text, [bare, head, bare], "대구광역시", title) == "확인필요"


def test_title_region_is_not_filled_from_a_single_track():
    text, title = "부산광역시 소재 기업 또는 특허 보유 기업", "[부산] 2026년 지원사업"
    part, head = table(tracks=[[BUSAN], [c("other", "특허 보유 기업")]]), table([c("region", "[부산]", ["부산광역시"])])
    assert verdict(text, [part, head, part], "대구광역시", title) != "미충족"


@pytest.mark.parametrize("when", ["formality", "now"])
def test_registered_business_only_rejects_a_pre_founder(when):
    text = "부산광역시 소재 기업으로 공고일 기준 사업자등록을 완료한 기업"
    t = table([BUSAN, c("other", "사업자등록을 완료한 기업", when=when)])
    v, why = judge(text, t, pre_founder=True, business_age_years=None)
    assert v == "미충족" and "예비창업자" in why[0]
    same = "충족" if when == "formality" else "기본충족"
    assert verdict(text, t, pre_founder=False) == verdict(text, t, pre_founder=None) == same
    assert verdict(text, [t, t, table([BUSAN])], pre_founder=True) == "확인필요"  # 한 번이라도 못 읽었으면 확정하지 않는다
    assert verdict(text, {**t, "complete": False}, pre_founder=True) == "확인필요"


@pytest.mark.parametrize("text, quote", [
    ("예비창업자 또는 사업자등록을 한 기업", "사업자등록을 한 기업"),
    ("창업을 희망하거나 사업자등록을 한 기업", "사업자등록을 한 기업"),
    ("사업자등록을 하지 않은 자", "사업자등록을 하지 않은 자"),
    ("사업자등록을 한 적이 없는 자", "사업자등록을 한 적이 없는 자"),
    ("사업자등록증 또는 고유번호증을 보유한 단체", "사업자등록증 또는 고유번호증을 보유한"),
    ("협약 전까지 사업자등록을 완료하고 입주할 기업", "협약 전까지 사업자등록을 완료하고"),
])
def test_registration_wording_that_leaves_room_never_rejects_a_pre_founder(text, quote):
    assert verdict(text, table([c("other", quote, when="formality")]), pre_founder=True) != "미충족"


@pytest.mark.parametrize("where,says,missing", [
    ("서울특별시", "시·군·구까지 입력", {"region_detail"}), (None, "소재지 미입력", {"region"}),
    ("서울특별시 강남구", "사업장 지역과 다름", set()), ("부산광역시", "사업장 지역과 다름", set())])
def test_title_region_note_says_what_to_do(where, says, missing):
    """서울 전체로 넣었는데 '[서울] 노원구' 공고에 '지역과 다름'이라고 나왔다(2026-12-28). 판정(확인 필요)은 그대로다."""
    from api.services.auto_table_verdict import result
    from tools.graphrag.evaluator import missing_inputs

    text, title = "청년가게 운영 희망 기업", "[서울] 노원구 2026년 청년가게 모집"
    row = {"notice_id": "T1", "source_text": text, "source_hash": source_hash(text), "source_field": "target", "notice_meta": {"title": title}}
    p = Profile(region=resolve_region(where)[0] if where else None, business_age_years=3)
    base = {"notice_id": "T1", "verdict": "NEEDS_CHECK", "conditions": []}
    for t in (table([c("other", text)]), table([c("region", "노원구", ["서울특별시 노원구"])])):  # 제목만 있는 경우, 제목에서 지역을 옮긴 경우
        r = result(base, at.Judge(row, [t] * 3, date(2026, 12, 24)), p)
        got = [x for x in r["conditions"] if x.attribute == "region"]
        assert r["verdict"] == "NEEDS_CHECK" and len(got) == 1 and says in got[0].reason and at.TITLE_REGION in got[0].reason
        assert missing_inputs(r) == missing


@pytest.mark.parametrize("where", ["경기도", "경기도 수원시"])
def test_title_region_note_agrees_with_a_met_region(where):
    """상태는 충족인데 사유가 '알 수 없음'이나 '다름'으로 나왔다(2026-12-28 운영)."""
    text = "컨설팅을 신청하는 기업"
    row = {"notice_id": "T1", "source_text": text, "source_hash": source_hash(text), "source_field": "target", "notice_meta": {"title": "[경기] 2026년 컨설팅 모집"}}
    looks = at.Judge(row, [table([c("region", "경기", ["경기도"])])] * 3, date(2026, 12, 24)).decide(Profile(region=resolve_region(where)[0], business_age_years=3))[2]
    got = [x for look in looks for x in look[2] if x["attribute"] == "region"]
    assert got and all(x["status"] == "SATISFIED" and "에 있음" in x["reason"] and "다름" not in x["reason"] for x in got)


# 업종 조건(사용자 결정 2026-12-28): 신청자의 업종을 모르면 기본 조건 충족이 아니라 확인 필요다
MAKER = "제조업을 영위하는 중소기업"


def test_unknown_industry_asks():
    t = table([BUSAN, c("other", MAKER)])
    text = "부산광역시 소재 기업. " + MAKER
    assert verdict(text, t) == "확인필요"
    assert MAKER in judge(text, t)[1]


@pytest.mark.parametrize("given", [{"sme_facts": {"main_industry_ksic": "C"}}, {"sme_facts": {"main_industry_ksic": "26"}}, {"industry_sectors": ["제조업"]}])
def test_matching_industry_passes(given):
    assert verdict("부산광역시 소재 기업. " + MAKER, table([BUSAN, c("other", MAKER)]), **given) == "기본충족"


@pytest.mark.parametrize("given", [{"sme_facts": {"main_industry_ksic": "56"}}, {"industry_sectors": ["콘텐츠"]}, {"industry_sectors": []}])
def test_other_industry_asks_but_is_not_rejected(given):
    assert verdict("부산광역시 소재 기업. " + MAKER, table([BUSAN, c("other", MAKER)]), **given) == "확인필요"


@pytest.mark.parametrize("quote", ["수출실적이 있는 기업", "산업재해보상보험을 가입한 사업주", "건설업 제외", "동일 업종으로 10년 이상 운영", "산업 全 분야", "2년 이상 기업을 경영한 자", "에너지사용량 300toe 이상"])
def test_other_checks_still_pass(quote):
    assert verdict("부산광역시 소재 기업. " + quote, table([BUSAN, c("other", quote)])) == "기본충족"


def test_a_track_without_industry_is_enough():
    t = table([BUSAN], [[c("other", MAKER)], [c("other", "수출실적이 있는 기업")]])
    assert verdict("부산광역시 소재 기업. " + MAKER + ". 수출실적이 있는 기업", t) == "기본충족"


def test_industry_rule_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("INDUSTRY_UNKNOWN", "basic")
    assert verdict("부산광역시 소재 기업. " + MAKER, table([BUSAN, c("other", MAKER)])) == "기본충족"


# 신청 대상이 아닌 갈래(2026-12-29): 그 갈래만으로는 통과시키지 않고 확인 필요로 둔다
def test_a_route_note_is_not_an_applicant_track():
    """'해외영상물은 한국 서비스업체를 통해 신청'이 조건 없는 갈래로 읽혀 모든 기업이 통과했다."""
    text = "제조업을 영위하는 중소기업. 해외 제품은 국내 대행사를 통해 신청"
    t = table(tracks=[[c("other", MAKER)], [c("other", "해외 제품은 국내 대행사를 통해 신청", when="formality")]])
    assert verdict(text, t) == "확인필요"
    assert verdict(text, t, industry_sectors=["제조업"]) == "기본충족"  # 진짜 신청 대상에 들면 그대로 통과한다


@pytest.mark.parametrize("quote", ["마을", "농업인단체", "주민자치회", "학교, 공공기관", "「고등교육법」 제2조에 따른 학교", "「부가가치세법」제2조제3호에 따른 사업자에 해당되지 않으나 배출시설을 운영하는 자"])
def test_a_firm_does_not_pass_as_a_village_or_a_school(quote):
    text = f"부산광역시 소재. {MAKER} 또는 {quote}"
    t = table([BUSAN], [[c("other", MAKER)], [c("other", quote)]])
    assert verdict(text, t) == "확인필요"
    assert verdict(text, t, "대구광역시") == "미충족"
    assert verdict(text, t, industry_sectors=["제조업"]) == "기본충족"


@pytest.mark.parametrize("quote", ["마을기업", "농업인", "대학 창업기업", "학교 급식 납품 실적이 있는 기업", "공공기관 납품 실적 보유"])
def test_firm_wording_near_those_names_still_passes(quote):
    text = f"부산광역시 소재. {MAKER} 또는 {quote}"
    assert not at.NOT_FIRM.fullmatch(quote) and not at.NOT_BUSINESS.search(quote)
    if quote != "농업인":  # 농업인은 업종 규칙이 따로 본다
        assert verdict(text, table([BUSAN], [[c("other", MAKER)], [c("other", quote)]])) == "기본충족"


def test_tracks_without_their_own_conditions_still_pass():
    """갈래가 이름뿐이거나, 별도 자격이 없다고 하거나, 뽑힌 뒤의 일만 적혀 있으면 신청 방법 안내가 아니다."""
    text = "부산광역시 소재 기업. 일반형: 6개월 고용 유지. 특허 보유 기업"
    for own in ([], [c("other", "별도의 자격 없음", when="formality")], [c("other", "6개월 고용 유지", when="after_selection")]):
        assert verdict(text, table([BUSAN], [own, [c("other", MAKER)]])) == "충족"


@pytest.mark.parametrize("quote", ["국내기업(법인 또는 개인사업자)", "개인 및 법인사업자", "국내 등록된 사업자", "사업자등록증 상 업태가 제조업인 기업", "유성구에 영업신고한 사업자"])
def test_words_that_imply_registration_leave_the_pre_founder_to_check(quote):
    """사업자등록을 짐작하게 하는 말만으로는 예비창업자를 탈락으로 확정하지 않는다. 등록한 기업의 판정은 그대로다(2026-12-29)."""
    text = f"부산광역시 소재 기업으로 {quote}"
    t = table([BUSAN, c("other", quote, when="formality")])
    assert at._registered(quote) == "+"
    assert verdict(text, t, pre_founder=True, business_age_years=None) == "확인필요"
    assert verdict(text, t) == "충족"


@pytest.mark.parametrize("quote", ["미등록된 사업자", "개인 또는 법인", "사업자등록증 또는 고유번호증을 보유한", "개인 또는 법인사업자(예비창업자 포함)", "영업신고를 하지 않은 자"])
def test_words_that_do_not_imply_registration(quote):
    assert at._registered(quote) is None


# ---------- 확인하지 않고 통과시키던 조건 셋과 없어진 행정구역 이름(2026-12-30) ----------
@pytest.mark.parametrize("quote", ["사업을 운영 중인 1인 자영업자", "생계형 1인 소상공인"])
def test_solo_business_condition_is_compared_with_employees(quote):
    text = f"부산광역시 소재 기업으로 {quote}"
    t = table([BUSAN, c("other", quote)])
    assert verdict(text, t, employees=0) == "기본충족"
    assert verdict(text, t, employees=8) == verdict(text, t, employees=None) == "확인필요"


@pytest.mark.parametrize("quote", ["1인 창조기업", "사업장 대표(1인사업장 포함)", "기업당 1인 1개 사업장"])
def test_other_one_person_wordings_are_left_alone(quote):
    text = f"부산광역시 소재 기업으로 {quote}"
    assert verdict(text, table([BUSAN, c("other", quote)]), employees=8) == "기본충족"


def test_research_lab_condition_is_compared_with_certifications():
    quote = "기업부설연구소 또는 연구개발전담부서를 보유한 중소기업"
    text = f"부산광역시 소재 기업으로 {quote}"
    t = table([BUSAN, c("other", quote)])
    assert verdict(text, t, certifications=["기업부설연구소"]) == "기본충족"
    assert verdict(text, t, certifications=[]) == verdict(text, t, certifications=None) == "확인필요"
    for later in ("기업부설연구소를 보유하거나 설립 예정인 기업", "기업인 경우 기업부설연구소를 접수 마감일 이전에 보유하고 있어야 함"):
        assert verdict(f"부산광역시 소재 기업으로 {later}", table([BUSAN, c("other", later)]), certifications=[]) == "기본충족"


def test_application_area_missed_by_the_table_is_read_from_the_text():
    text = "부산광역시 소재 기업\n- 신청분야 : 친환경 에너지, 모빌리티, 산업기계 분야"
    t = table([BUSAN])
    assert verdict(text, t, industry_sectors=["자동차·모빌리티"]) == "기본충족"
    assert verdict(text, t, industry_sectors=["음식점·외식"]) == verdict(text, t) == "확인필요"
    paper = table([BUSAN, {**c("other", "신청분야 : 친환경 에너지, 모빌리티, 산업기계 분야"), "when": "formality"}])  # 표가 형식 절차로 읽어도 놓친 것과 같다(2026-12-31)
    assert verdict(text, paper, industry_sectors=["자동차·모빌리티"]) == "기본충족" and verdict(text, paper, industry_sectors=["음식점·외식"]) == "확인필요"
    for free in ("지원분야 : 에너지 진단 컨설팅", "모집분야 : 제조ㆍ기술창업, 지식창업, 일반창업", "모집 분야 : 상업용 조리ㆍ주방기기, 식품 가공기기"):
        assert verdict(f"부산광역시 소재 기업\n- {free}", t) == "충족"


@pytest.mark.parametrize("old,inside", [("중구", "영종구"), ("중구", "제물포구"), ("동구", "제물포구"), ("서구", "검단구"), ("서구", "서해구")])
def test_abolished_district_name_means_its_successors(old, inside):
    """인천 중구·동구·서구는 2026년 7월에 없어졌다. 옛 이름을 적은 공고가 어느 지역 기업에든 확인 필요로 나왔다."""
    quote = f"인천광역시 {old} 소재 사업장을 소유한"
    text, t = f"{quote} 소상공인", table([c("region", quote, [f"인천광역시 {old}"])])
    assert verdict(text, t, f"인천광역시 {inside}") == "충족"
    assert verdict(text, t, "인천광역시 부평구") == verdict(text, t, "서울특별시") == "미충족"
    assert verdict(text, t, "인천광역시") == "확인필요"


def test_made_up_district_name_is_still_not_trusted():
    quote = "인천광역시 소재 사업장을 소유한"
    assert verdict(quote, table([c("region", quote, ["인천광역시 중구"])]), "서울특별시") == "확인필요"


@pytest.mark.parametrize("quote", ["참여신청 직전 1년간 평균 고용보험 피보험자 수 5인 이상", "사업 참여 직전 1년간 월말기준 평균 고용보험 피보험자수 5인이상", "기준 피보험자 수 5인 이상"])
def test_average_headcount_read_as_other_is_still_compared(quote):
    text = f"부산광역시 소재 기업으로 {quote}"
    t = table([BUSAN, c("other", quote)])
    assert verdict(text, t, employees=8) == "충족"
    assert verdict(text, t, employees=2) == verdict(text, t, employees=None) == "확인필요"  # 인원은 탈락으로 확정하지 않는다


@pytest.mark.parametrize("city", ["부산", "울산"])
def test_city_name_ending_in_san_is_not_farmland(city):
    """'부산지역'의 '산지'를 땅 이름으로 읽어 지역 조건을 버리고 다른 지역 기업을 통과시켰다(120487)."""
    t = table([c("region", f"{city}지역", [f"{city}광역시"])])
    assert verdict(f"{city}지역 중소기업", t, "서울특별시") == "미충족" and verdict(f"{city}지역 중소기업", t, f"{city}광역시") == "충족"


@pytest.mark.parametrize("text", ["부산광역시 소재 중소 제조 기업(공장등록도 인정)", "부산광역시 소재 중소기업으로 신청일 현재 정상 영업 중이며 국세와 지방세 체납이 없는 곳. * 본사, 지점, 공장중 1개 이상의 주소가 사업자등록증상 부산으로 기재"])
def test_plant_accepted_elsewhere_in_the_notice_asks(text):
    t = table([c("region", "부산광역시 소재", ["부산광역시"])])
    assert verdict(text, t, "서울특별시") == "확인필요" and verdict(text, t, "부산광역시") == "충족"


@pytest.mark.parametrize("text", ["부산광역시 소재 중소기업. 신청일 현재 공장등록을 마친 곳", "부산광역시 소재 중소기업이며 신청일 현재 정상 영업 중인 곳이어야 한다. 본사, 지점, 공장 중 1개 이상의 주소를 이전할 예정인 곳은 제외",
                                  "부산광역시 소재 중소기업이며 신청일 현재 정상 영업 중인 곳이어야 한다. 제출 서류: 본사, 공장 중 1개의 소재지 증명"])
def test_plant_mentions_that_do_not_open_the_region(text):
    assert verdict(text, table([c("region", "부산광역시 소재", ["부산광역시"])]), "서울특별시") == "미충족"


@pytest.mark.parametrize("when,quote", [("after_selection", "선정 후 60일 이내 부산 본사 이전 가능자"), ("future_or_wish", "부산(본사)로 이전 계획 기업")])
def test_track_for_firms_that_will_move_passes_them(when, quote):
    text = f"부산광역시 소재 창업기업 중 업력 7년 이내. {quote}"
    t = table([c("business_age_years", "업력 7년 이내", high=7), c("other", "창업기업")], [[c("region", "부산광역시 소재", ["부산광역시"])], [c("region", quote, ["부산광역시"], when=when)]])
    assert verdict(text, t, "서울특별시") == "기본충족"
    assert verdict(text, t, "서울특별시", business_age_years=12) == "미충족"


@pytest.mark.parametrize("quote,said", [("직접 개발ㆍ제조 또는 OEM 생산 기업", "기본충족"), ("OEM 생산 기업", "기본충족"), ("전 산업분야", "기본충족"), ("직접 제조하는 식품 기업", "확인필요"), ("산업안전 분야 제조 중소기업", "확인필요")])
def test_making_own_product_or_every_industry_is_not_a_trade(quote, said):
    assert verdict(f"부산광역시 소재 기업. {quote}", table([BUSAN, c("other", quote)]), industry_sectors=["건설·건축"]) == said


def test_located_operator_asks_a_founder():
    quote = "부산광역시 소재 사업자"
    t = table([c("region", quote, ["부산광역시"])])
    assert verdict(quote, t, pre_founder=True) == "확인필요" and verdict(quote, t) == "충족"


# ---------- 처음 보는 공고에서 찾은 원인(2026-12-30) ----------
def test_trade_cut_off_by_splitting_tracks_is_restored():
    """'수산식품 생산업체 또는 수출업체'를 두 갈래로 나누면 '수출업체'만 남아 어떤 업종이든 통과했다."""
    text = "신청자격 : 국내 수산식품 생산(가공)업체 또는 수출업체"
    t = table([], [[c("other", "국내 수산식품 생산(가공)업체")], [c("other", "국내 수출업체")]])
    assert verdict(text, t, industry_sectors=["건설·건축"]) == "확인필요"
    plain = table([], [[c("other", "특허 보유 기업")], [c("other", "수출업체")]])
    assert verdict("특허 보유 기업 또는 수출업체", plain, industry_sectors=["건설·건축"]) == "기본충족"


def test_joining_only_with_a_qualified_partner_asks():
    a, b = "주관기관 자격을 갖춘 기업과 컨소시엄을 구성하여 참여 가능", "공급기업과 컨소시엄을 구성한 기업"
    assert verdict(f"부산광역시 소재 중소기업의 경우 {a}", table([BUSAN, c("other", a)])) == "확인필요"
    assert verdict(f"부산광역시 소재 {b}", table([BUSAN, c("other", b)])) == "기본충족"


def test_technology_firm_asks_only_when_other_trades_are_excluded():
    t = table([BUSAN, c("other", "기술기반 창업기업")])
    assert verdict("부산광역시 소재 기술기반 창업기업 ※ 단순 서비스업 등 기술기반이 아닌업종제외", t) == "확인필요"
    assert verdict("부산광역시 소재 기술기반 창업기업", t) == "기본충족"


def test_running_for_months_excludes_a_founder():
    t = table([BUSAN, c("other", "3개월 이상 영업 중")])
    assert verdict("부산광역시 소재 3개월 이상 영업 중인 소상공인", t, pre_founder=True) == "미충족"  # 사용자 결정 2026-12-30
    assert verdict("부산광역시 소재 3개월 이상 영업 중인 소상공인. 예비창업자도 신청 가능", t, pre_founder=True) == "확인필요"
    assert verdict("부산광역시 소재 3개월 이상 영업 중인 소상공인", t) == "기본충족"


def test_registration_number_holder_excludes_a_founder():
    t = table([BUSAN, c("other", "국내 사업자등록번호를 보유한", when="formality")])
    text = "부산광역시 소재 국내 사업자등록번호를 보유한 기업"
    assert verdict(text, t, pre_founder=True) == "미충족" and verdict(text, t) == "충족"


@pytest.mark.parametrize("quote,labels,said", [
    ("전시품목 : 공작기계, 금속가공기계, 자동화기기 등", {"전시품목 : 공작기계, 금속가공기계, 자동화기기 등": []}, "확인필요"),
    ("주요전시품목 : 주방기기 및 설비, 식기 등", {}, "확인필요"),
    ("지원 대상 산업군: 자동차, 반도체, 뷰티, 바이오·의료, 기타", {"지원 대상 산업군: 자동차, 반도체, 뷰티, 바이오·의료, 기타": ["바이오·의료"]}, "기본충족"),
    ("기업관 참가를 원하는 기업", {"기업관 참가를 원하는 기업": ["섬유·패션·뷰티"]}, "기본충족"),
    ("화장품 전시관 참가를 원하는 기업", {"화장품 전시관 참가를 원하는 기업": ["섬유·패션·뷰티"]}, "확인필요"),
    ("지원 대상 산업군: 자동차, 반도체, 바이오·의료", {"지원 대상 산업군: 자동차, 반도체, 바이오·의료": ["바이오·의료"]}, "확인필요")])
def test_exhibits_ask_but_lists_open_to_others_do_not(quote, labels, said):
    text = f"부산광역시 소재 기업. {quote}"
    row = {"notice_id": "T1", "source_text": text, "source_hash": source_hash(text), "source_field": "target", "notice_meta": {"title": "2026년 지원사업"}, "industry_labels": labels}
    p = Profile(region=resolve_region("부산광역시")[0], business_age_years=3, employees=5, sme_status="certified", business_types=[], industry_sectors=["건설·건축"])
    assert at.Judge(row, [table([BUSAN, c("other", quote)])] * 3, date(2026, 12, 24)).verdict(p)[0] == said


def test_exhibit_line_missed_by_the_table_is_read_from_the_text():
    t, line = table([c("other", "한국관에 참가를 원하는 기업", when="future_or_wish")]), "2027 전시회 한국관에 참가를 원하는 기업\n - 주요전시품목 : 주방기기 및 설비, 식기"
    assert verdict(line, t, industry_sectors=["건설·건축"]) == "확인필요"
    assert verdict("2027 전시회 한국관에 참가를 원하는 기업", t, industry_sectors=["건설·건축"]) == "기본충족"


@pytest.mark.parametrize("quote", ["「폐기물관리법」에 따라 음식물류 폐기물을 배출하는 사업장", "2020. 12. 31. 이전에 제조된 노후설비를 보유한 중소기업 사업장", "주요 설비에 대한 현장진단이 가능한 기업"])
def test_facts_about_a_site_are_not_a_trade(quote):
    assert verdict(f"부산광역시 소재 기업. {quote}", table([BUSAN, c("other", quote)]), industry_sectors=["건설·건축"]) == "기본충족"


@pytest.mark.parametrize("more,said", [("지역 기준은 도입공장 소재지 기준(본사 위치와는 무관)", "확인필요"), ("※ 본사가 부산이 아닌 경우, 부산 소재지 사업장에서 신고서를 발급해야 함", "확인필요"),
                                       ("※ 본사가 부산이 아닌 경우 신청 불가", "미충족"), ("※ 본사가 부산이 아닌 경우, 부산 소재지 사업장은 신청 불가", "미충족")])
def test_notice_that_says_the_head_office_may_be_elsewhere(more, said):
    assert verdict(f"부산광역시 소재 중소기업 {more}", table([BUSAN]), "서울특별시") == said


def test_merged_province_is_inside_its_two_old_parts():
    t = table([c("region", "광주ㆍ전남 소재", ["광주광역시", "전라남도"])])
    assert verdict("광주ㆍ전남 소재 중소기업", t, "전남광주통합특별시") == "충족" and verdict("광주ㆍ전남 소재 중소기업", t, "서울특별시") == "미충족"
    one = table([c("region", "전남 소재", ["전라남도"])])
    assert verdict("전남 소재 중소기업", one, "전남광주통합특별시") == "확인필요"


# ---------- 신청 불가로 확정하는 조건(사용자 결정 2026-12-30) ----------
def test_revenue_over_a_clear_limit_is_refused():
    q = "연매출액 2억원 이하"
    t = table([BUSAN, c("revenue_eok", q, high=2)])
    assert verdict(f"부산광역시 소재 {q} 소상공인", t, revenue_krw=5e8) == "미충족"
    assert verdict(f"부산광역시 소재 {q} 소상공인", t, revenue_krw=1e8) == "충족"
    assert verdict(f"부산광역시 소재 {q} 소상공인", t, revenue_krw=None) == "확인필요"
    assert verdict(f"부산광역시 소재 {q} 소상공인", t, revenue_krw=5e8, pre_founder=True) != "미충족"  # 예비창업자가 적은 매출은 지금 회사의 매출이 아니다


def test_headcount_over_a_clear_limit_is_refused():
    q = "상시 근로자 30인 미만"
    t = table([BUSAN, {**c("employees", q, high=30), "max_include": False}])
    assert verdict(f"부산광역시 소재 {q} 사업장", t, employees=30) == "미충족"
    assert verdict(f"부산광역시 소재 {q} 사업장", t, employees=29) == "충족"
    assert verdict(f"부산광역시 소재 {q} 사업장", t, employees=None) == "확인필요"


def test_limit_with_an_exception_or_by_trade_still_asks():
    q = "상시근로자 50인 미만 사업장"
    t = table([BUSAN, {**c("employees", q, high=50), "max_include": False}])
    assert verdict(f"부산광역시 소재 {q}(소기업 규모 기준 매출액 사업장 포함)", t, employees=120) == "확인필요"
    a, b = "제조업은 상시 근로자 10인 미만", "그 외 업종은 상시 근로자 5인 미만"
    t = table([BUSAN, {**c("employees", a, high=10), "max_include": False}, {**c("employees", b, high=5), "max_include": False}])
    assert verdict(f"부산광역시 소재 {a}, {b}", t, employees=7) == "확인필요"


def test_founders_only_refuses_a_running_company():
    q = "사업자등록이 없는 예비창업자"
    t = table([BUSAN, c("pre_founder_only", q)])
    text = f"부산광역시 소재 {q}"
    assert verdict(text, t, applicant_type=["일반기업"], pre_founder=False) == "미충족"
    assert verdict(text, t, applicant_type=["예비창업자"], pre_founder=True) == "충족"


def test_founders_or_young_firms_keep_both_ways_open():
    a, b = "예비창업자", "창업 7년 이내 기업"
    t = table([BUSAN], [[c("pre_founder_only", a)], [c("business_age_years", b, high=7)]])
    text = f"부산광역시 소재 {a} 또는 {b}"
    assert verdict(text, t, applicant_type=["일반기업"], pre_founder=False) == "충족"
    assert verdict(text, t, applicant_type=["일반기업"], pre_founder=False, business_age_years=9) == "미충족"


def test_years_in_business_excludes_a_founder():
    q = "창업 3년 초과 7년 이내"
    t = table([BUSAN, {**c("business_age_years", q, low=3, high=7), "min_include": False}])
    assert verdict(f"부산광역시 소재 {q} 기업", t, pre_founder=True, business_age_years=None) == "미충족"
    assert verdict(f"부산광역시 소재 {q} 기업. 예비창업자 포함", t, pre_founder=True, business_age_years=None) == "확인필요"


def test_exception_for_graduates_does_not_pass_a_founder():
    a, b = "창업 3년 초과 7년 이내", "창업지원시설 졸업기업은 업력 요건을 적용하지 아니함"
    t = table([], [[{**c("business_age_years", a, low=3, high=7), "min_include": False}], [c("other", b)]])
    assert verdict(f"{a} 기업. {b}", t, pre_founder=True, business_age_years=None) == "확인필요"


@pytest.mark.parametrize("quote", ["신청일 현재 정상 영업 중인 사업자", "신청일 기준 정상적으로 영업 중", "사업자등록후매출발생 기업", "사업자등록증 사업장 소재지 모두 부산시인자"])
def test_open_for_business_excludes_a_founder(quote):
    t = table([BUSAN, c("other", quote, when="formality")])
    assert verdict(f"부산광역시 소재 {quote}", t, pre_founder=True) == "미충족"
    assert verdict(f"부산광역시 소재 {quote}", t) == "충족"


@pytest.mark.parametrize("quote", ["영업 중이 아닌 자", "영업하고 있는 개인서비스 업소"])
def test_vague_business_words_do_not_refuse_a_founder(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)]), pre_founder=True) != "미충족"


# --- 여러 공고에 통하는 원인 고치기(2026-12-30 둘째) ---
BUSAN_IN = c("region", "부산광역시에 소재한", ["부산광역시"])
FAR_AWAY = ". 신청 기간과 방법은 아래 공고문 내용을 자세히 읽고 확인하시기 바랍니다. "


@pytest.mark.parametrize("extra, want", [
    ("사업장 소재지는 본점, 지점, 부설연구소, 공장 소재지 등 포함", "확인필요"),
    ("본사, 주사무소 또는 사업장, 공장 부산 소재 기업", "확인필요"),
    ("본사, 공장, 연구소, 지사가 부산 지역 내 소재하고 있으며", "확인필요"),
    ("본사 또는 사업장이 부산에 소재한 창업기업", "미충족"),  # 공장·지점 이야기가 없다
    ("본사, 공장이 대구 지역 내 소재한 기업은 별도 문의", "미충족"),  # 다른 지역 이야기다
])
def test_site_meaning_written_far_from_the_region(extra, want):
    assert verdict(f"부산광역시에 소재한 기업{FAR_AWAY}{extra}", table([BUSAN_IN]), "대구광역시") == want


def test_region_that_only_excludes_firms_without_a_local_plant():
    q = "부산광역시 관내에 공장등록이 되어있지 아니한 업체"
    assert verdict(f"지원 제외: {q}", table([c("region", q, ["부산광역시"])]), "대구광역시") == "확인필요"


def test_local_plant_as_one_of_the_ways():
    a, b = "부산시내 소재한 공장등록증 보유 중소기업", "수출신고필증 보유 기업"
    ways = [[c("other", a)], [c("other", b)]]
    assert verdict(f"부산광역시에 소재한 기업으로 다음 중 하나. {a}. {b}", table([BUSAN_IN], ways), "대구광역시") == "확인필요"
    assert verdict(f"부산광역시에 본사가 소재한 기업으로 다음 중 하나. {a}. {b}", table([c("region", "부산광역시에 본사가 소재한", ["부산광역시"])], ways), "대구광역시") == "미충족"


def test_unnamed_region_is_not_a_refusal():
    assert verdict("지역 내 여성 창업기업", table([c("region", "지역 내", ["부산광역시"])]), "대구광역시") == "확인필요"


@pytest.mark.parametrize("quote", ["직접 생산하거나 국내 제조 기업과 주문자상표부착생산(OEM) 방식으로 생산하는 물품", "중소기업이 제조·위탁하여 생산한 완제품"])
def test_own_product_wording_is_not_an_industry(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)])) in ("충족", "기본충족")


@pytest.mark.parametrize("quote", ["2026. 7. 1. 이후 사업자등록증을 취득한 자", "2026년 7월 1일 이후 개업한 소상공인"])
def test_registration_date_is_years_in_business(quote):
    t, text = table([BUSAN, c("other", quote)]), f"부산광역시 소재 {quote}"
    assert verdict(text, t, business_age_years=3) == "미충족"
    assert verdict(text, t, business_age_years=0.2) == "확인필요"  # 업력은 반년 단위로 적으므로 경계에서는 정하지 않는다(2026-12-31)
    assert verdict(text, t, business_age_years=None, business_start_date="2026-08-01") == "기본충족"
    assert verdict(text, t, business_age_years=None, business_start_date="2015-03-01") == "미충족"
    assert verdict(text, t, business_age_years=None) != "미충족"


def test_opened_before_a_date():
    q = "개업연월일이 2026년 8월 31일 이전(당일 포함)인 사업자"
    t, text = table([BUSAN, c("other", q)]), f"부산광역시 소재 {q}"
    assert verdict(text, t, business_age_years=0) == "확인필요"  # 8월 1일에 연 가게도 업력 0으로 적는다
    assert verdict(text, t, business_age_years=None, business_start_date="2026-08-01") == "기본충족"
    assert verdict(text, t, business_age_years=None, business_start_date="2026-09-02") == "미충족"
    assert verdict(text, t, business_age_years=3) == "기본충족"


@pytest.mark.parametrize("quote", ["예비 창업자: 2027. 6. 30.까지 사업자등록증 취득이 가능한 자", "2020. 1. 1. 이후 폐업 후 재창업(사업자등록)", "2026. 1. 1. 이후 대출실행 건"])
def test_other_dates_are_not_years_in_business(quote):
    assert at.opened(quote, date(2026, 12, 24)) is None


def test_founder_only_track_written_as_a_wish():
    a = "예비 창업자: 2027. 6. 30.까지 사업자등록증 취득이 가능한 자"
    assert verdict(a, table([c("pre_founder_only", a, when="future_or_wish")]), pre_founder=False) == "미충족"


def test_small_business_definition_does_not_ask_the_industry():
    a, b = "광업·제조업·건설업·운수업: 상시 근로자 수 10명 미만", "그 밖의 업종: 상시 근로자 수 5명 미만"
    small = c("company_type", "소상공인", ["소상공인"])
    t = table([BUSAN, small], [[c("other", a), c("employees", a, high=10)], [c("employees", b, high=5)]])
    text = f"부산광역시 소재 소상공인. {a}. {b}"
    who = {"business_types": ["소상공인"], "sme_status": "certified"}
    assert verdict(text, t, employees=7, **who) in ("충족", "기본충족")
    assert verdict(text, t, employees=12, **who) == "확인필요"  # 업종마다 다른 수라 신청 불가로 확정하지 않는다
    kept = table([BUSAN], [[c("employees", a, high=10)], [c("employees", b, high=5)]])
    assert at._small_business(kept) is kept  # 소상공인 공고가 아니면 그대로 둔다


def test_award_asks_for_merit_not_an_industry():
    q = "자동차 제조 분야에서 산업 발전에 공헌한 자"
    assert verdict(q, table([c("other", q)]), title="2027년 자동차산업 발전 유공 포상 공고") in ("충족", "기본충족")
    assert verdict("공이 큰 자", table(), title="2027년 유공 포상 공고") == "기본충족"
    assert verdict("공이 큰 자", table(complete=False), title="2027년 유공 포상 공고") == "확인필요"


@pytest.mark.parametrize("quote", ["현장애로기술지원 완료기업", "지원유형 선정기업"])
def test_track_for_firms_already_supported(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN], [[c("other", quote)]])) == "확인필요"


def test_unfinished_read_still_refuses_a_shared_limit():
    q = "매출액 300억 이하 기업"
    t = table([BUSAN, c("revenue_eok", q, high=300)], complete=False)
    assert verdict(f"부산광역시 소재 {q}", t, revenue_krw=50_000_000_000) == "미충족"


def test_unfinished_read_does_not_refuse_a_founder_by_months_open():
    q = "영업 개시 후 6개월이 경과하지 않은 업소"
    t = table([BUSAN, c("business_age_years", q, low=0.5)], complete=False)
    assert verdict(f"부산광역시 소재 업소. 제외: {q}", t, pre_founder=True, business_age_years=None) == "확인필요"


@pytest.mark.parametrize("quote", ["복합소재 융합 특수목적기계 분야의 기술·제품 또는 연구역량을 보유하고", "자동차 대체부품(품질인증부품)분야에 활용하고자 하는 중소기업",
                                   "비영리법인·협회·단체", "창업기획자, 벤처투자회사, 신기술창업전문회사, 산학협력단, 기술지주회사", "관내 수협", "수협", "농협조직(농협, 조합공동사업법인)",
                                   "기타 원장이 필요하다고 인정하는 기업", "중소벤처기업부 장관이 인정한 기관"])
def test_field_or_kind_of_body_is_not_a_basic_pass(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)])) == "확인필요"


@pytest.mark.parametrize("quote", ["관련 분야의 기술을 보유한 기업", "모든 분야의 기술을 보유한 기업", "우수한 기술을 보유한 기업", "법인", "협회 회원사", "기업·단체",
                                   "신용보증기관의 보증서로 담보가 인정되는 기업"])
def test_words_near_field_or_body_still_pass(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)])) in ("충족", "기본충족")


def test_field_wish_asks_the_industry_but_other_wishes_do_not():
    a, b = "자동차 대체부품 분야에 활용하고자 하는", "해외 진출을 희망하는 기업"
    assert verdict(f"부산광역시 소재 {a} 기업", table([BUSAN, c("other", a, when="future_or_wish")])) == "확인필요"
    assert verdict(f"부산광역시 소재 {b}", table([BUSAN, c("other", b, when="future_or_wish")])) in ("충족", "기본충족")


def test_field_passes_when_the_applicant_named_that_industry():
    q = "의료기기 분야의 기술을 보유한 기업"
    t = table([BUSAN, c("other", q)])
    assert verdict(f"부산광역시 소재 {q}", t, industry_sectors=["바이오·의료"]) in ("충족", "기본충족")
    assert verdict(f"부산광역시 소재 {q}", t, industry_sectors=["건설·건축"]) == "확인필요"


def test_company_track_still_passes_beside_a_body_track():
    a, b = "부산광역시 소재 기업", "비영리법인·협회·단체"
    assert verdict(f"{a} 또는 {b}", table([BUSAN], [[c("other", a)], [c("other", b)]])) in ("충족", "기본충족")


@pytest.mark.parametrize("quote", ["경북PRIDE기업 102개사", "'23년도 이후 키친인큐베이터 선정 기업(팀)", "정부형 스마트공장 구축사업에 선정되어 협약 완료한 기업", "일자리 창출 우수기업으로 선정된 기업"])
def test_only_firms_already_picked_asks(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)])) == "확인필요"


@pytest.mark.parametrize("quote", ["미선정 기업", "안전컨설팅 수혜기업", "선정 기업은 결과 보고에 협조", "선정여부와 관계없이 신청 가능"])
def test_words_near_picked_still_pass(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)])) in ("충족", "기본충족")


@pytest.mark.parametrize("quote", ["중소기업 재직자를 대상으로 직무역량 향상 훈련을 희망하는 기업", "수출을 준비 또는 희망하는 중소기업"])
def test_company_size_inside_a_wish_still_counts(quote):
    t = table([BUSAN, c("other", quote, when="future_or_wish")])
    assert verdict(f"부산광역시 소재 {quote}", t, sme_status="certified") in ("충족", "기본충족")
    assert verdict(f"부산광역시 소재 {quote}", t, sme_status=None, business_types=[]) == "확인필요"


def test_company_size_in_a_wish_is_not_added_twice_or_across_tracks():
    q = "수출을 희망하는 중소기업"
    done = table([c("company_type", "중견기업", ["중견기업"]), c("other", q, when="future_or_wish")])
    assert at._sized(done) == done
    two = at._sized(table([], [[c("other", q, when="future_or_wish")], [c("company_type", "중견기업", ["중견기업"])]]))
    assert not two["common"] and [len(t["conditions"]) for t in two["tracks"]] == [2, 1]


# ---------- 동료 PR 검토에서 나온 틀린 판정(2026-12-31) ----------
def test_cap_followed_by_another_cap_for_some_trades_only_asks():
    text = "부산광역시 소재 상시근로자 5인 미만(제조, 건설, 운수, 광업 10인 미만) 소상공인"
    t = table([BUSAN, c("company_type", "소상공인", ["소상공인"]), {**c("employees", "상시근로자 5인 미만", high=5), "max_include": False}])
    assert verdict(text, t, employees=7, industry_sectors=["제조업"], business_types=["소상공인"]) == "확인필요"


@pytest.mark.parametrize("tail", ["(단, 50인 이상도 신청 가능)", ". 50인 이상 기업도 신청 가능"])
def test_cap_with_an_open_exception_only_asks(tail):
    q = "상시근로자 50인 미만 기업"
    assert verdict(f"부산광역시 소재 {q}{tail}", table([BUSAN, {**c("employees", q, high=50), "max_include": False}]), employees=60) == "확인필요"


def test_plain_cap_still_refuses():
    q = "상시근로자 50인 미만 기업"
    assert verdict(f"부산광역시 소재 {q}. 기타 문의는 담당자에게", table([BUSAN, {**c("employees", q, high=50), "max_include": False}]), employees=60) == "미충족"


@pytest.mark.parametrize("quote", ["통상변화대응지원 기업으로 지정된 기업", "TOPS 프로그램 1단계에 선정된 소상공인", "혁신금융서비스 지정기업"])
def test_designated_firms_only_asks(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)])) == "확인필요"


def test_conglomerate_wording_is_not_a_designation():
    q = "상호출자제한기업집단 관계회사로 지정된 중소기업"
    assert at.PICKED.search(q) is None and at.PICKED.search("미지정 기업") is None


def test_ten_person_rule_does_not_cover_a_restaurant():
    a, b = "광업·제조업·건설업·운수업 10명 미만", "그 밖의 업종 5명 미만"
    t = table([BUSAN, c("company_type", "소상공인", ["소상공인"])], [[{**c("employees", a, high=10), "max_include": False}], [{**c("employees", b, high=5), "max_include": False}]])
    text = f"부산광역시 소재 소상공인. {a}, {b}"
    kw = {"business_types": ["소상공인"], "employees": 7}
    assert verdict(text, t, industry_sectors=["음식점·외식"], **kw) == "확인필요"
    assert verdict(text, t, industry_sectors=["제조업"], **kw) == "충족"
    assert verdict(text, t, industry_sectors=["음식점·외식"], **{**kw, "employees": 3}) == "충족"


@pytest.mark.parametrize("quote", ["전시품목 : 화장품, 네일, 헤어, 기타", "전략품목 : 화장품, 식품, 생활소비재 등", "지역경제 발전에 기여한 식품 제조기업"])
def test_trade_words_are_checked_before_early_exits(quote):
    assert verdict(f"부산광역시 소재 {quote}", table([BUSAN, c("other", quote)]), industry_sectors=["건설·건축"]) == "확인필요"


def test_award_word_inside_another_word():
    assert at.AWARD.search("공유공장 입주기업 모집") is None and at.AWARD.search("무역의 날 유공 포상") is not None


def test_moved_registration_is_not_an_opening_date():
    assert at.opened("2025. 1. 1. 이후 사업자등록 소재지를 부산으로 이전한 기업", date(2026, 12, 24)) is None


def test_plant_in_a_bonus_line_does_not_open_the_region():
    text = "부산광역시에 사업장을 둔 소상공인. 관내 공장등록증을 제출한 제조업체는 우대"
    assert verdict(text, table([c("region", "부산광역시에 사업장을 둔", ["부산광역시"])]), "서울특별시") == "미충족"
