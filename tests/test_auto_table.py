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
