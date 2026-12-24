"""지역 고쳐 읽기(tools/auto_regions.py)와 신청자별 네 구분(tools/auto_basic.py) 시험. 모델과 DB를 부르지 않는다."""
from datetime import date

import pytest

from tests.test_auto_close import _cond, _pair
from tools import auto_basic as ab
from tools import auto_close_vote as av
from tools import auto_regions as rx
from tools import source_check
from tools.graphrag.evaluator import Profile
from tools.graphrag.label_eval import resolve_region

SME = _cond("c2", "BUSINESS_TYPE", ["중소기업"], "중소기업")


def _region(value, raw):
    return _cond("c1", "BUSINESS_LOCATION", [value], raw)


def _verdict(title, text, reads, where, **kw):
    """세 초안 reads=[(조건들, 논리)…]로 판정한다."""
    pairs = [_pair(text, conds, op=op) for conds, op in reads]
    row = {**pairs[0][0], "notice_meta": {"title": title}, "prefill_candidates": [c for r, _ in pairs for c in r["prefill_candidates"]]}
    p = Profile(**{"region": resolve_region(where)[0], "business_age_years": 3, "employees": 5, "sme_status": "certified", "business_types": [], **kw})
    nid = row["notice_id"]
    return ab.Judge([row], [{nid: d} for _, d in pairs], date(2026, 12, 24)).verdict(nid, p)[0]


@pytest.mark.parametrize("value, title, want", [
    ("도내 본사", "[경남] 2026년 지원사업", "경남"), ("관내", "[경기] 군포시 2026년 지원사업", "경기 군포시"), ("관내", "[경기] 2026년 지원사업", "관내"),
    ("서구", "[광주] 서구 2026년 지원사업", "광주 서구"), ("서구", "2026년 지원사업", "서구"), ("시흥시 대야동", "지원사업", "시흥시"),
    ("화성시 내 본사", "지원사업", "화성시"), ("충북 본사 또는 공장", "지원사업", "충북"), ("울산지역", "지원사업", "울산"),
    ("전남 또는 광주", "지원사업", "전남 또는 광주"), ("대구 관내(달성군, 군위군 제외)", "지원사업", "대구 관내(달성군, 군위군 제외)"), ("타 시군구 이전", "지원사업", "타 시군구 이전")])
def test_place_reads_only_what_is_certain(value, title, want):
    assert rx.place(value, {"notice_meta": {"title": title}}) == want


def test_region_decides_and_basic_needs_two_reads():
    text = "지원대상 : 울산지역 중소기업"
    read = ([_region("울산지역", "울산지역"), SME], "AND")
    assert _verdict("[울산] 지원사업", text, [read] * 3, "부산광역시") == ab.BAD  # '소재'라는 말이 없어도 필수다
    assert _verdict("[울산] 지원사업", text, [read] * 3, "울산광역시") == ab.OK
    assert _verdict("[울산] 지원사업", text, [read] * 3, "울산광역시", sme_status=None) == ab.ASK


def test_one_read_missing_the_region_is_filled_from_the_other_two():
    text, read = "지원대상 : 울산지역 중소기업", ([_region("울산지역", "울산지역"), SME], "AND")
    assert _verdict("[울산] 지원사업", text, [read, read, ([SME], "AND")], "부산광역시") == ab.BAD
    assert _verdict("지원사업", text, [read, read, ([SME], "AND")], "부산광역시") == ab.ASK  # 제목이 받쳐 주지 않으면 채우지 않는다
    assert _verdict("[울산] 지원사업", text, [read, read, (read[0], "OR")], "부산광역시") == ab.ASK  # '또는'으로 읽은 것은 빠뜨린 것이 아니다


def test_unknown_place_name_never_passes():
    text = "지원대상 : 동구에 영업 중인 중소기업"
    read = ([_region("동구", "동구에 영업 중인"), SME], "AND")
    assert _verdict("지원사업", text, [read] * 3, "서울특별시") == ab.ASK
    free = "지원대상 : 소재지 제한 없이 중소기업"
    assert _verdict("지원사업", free, [([_region("제한 없음", "소재지 제한 없이"), SME], "AND")] * 3, "서울특별시") == ab.BASIC


def test_region_only_in_exclusion_does_not_pass_outsiders():
    text, read = "지원대상 : 중소기업\n지원 제외 : 창녕군 관내에 공장등록이 되어있지 아니한 업체", ([SME], "AND")
    assert _verdict("[경남] 창녕군 지원사업", text, [read] * 3, "부산광역시") == ab.ASK
    assert _verdict("[경남] 창녕군 지원사업", text, [read] * 3, "창녕군") == ab.OK


def test_list_of_alternatives_is_not_used_for_ineligible():
    age = {**_cond("c3", "BUSINESS_AGE", 3, "신규 창업 3년 이내 기업", op="LTE"), "unit": "YEAR"}
    items = "- 최근 1년 이내 고용 기업\n- 신규 창업 3년 이내 기업\n- 우수기업으로 선정된 기업"
    assert _verdict("지원사업", "지원대상 : 중소기업\n" + items, [([SME, age], "AND")] * 3, "부산광역시", business_age_years=10) == ab.ASK
    assert _verdict("지원사업", "아래 조건을 모두 만족하는 중소기업\n" + items, [([SME, age], "AND")] * 3, "부산광역시", business_age_years=10) == ab.BAD


def test_conditions_we_do_not_ask_about_are_only_guidance():
    own = _cond("c4", "QUALITATIVE_QUALIFICATION", None, "특허를 보유한", op=None)
    assert _verdict("지원사업", "지원대상 : 특허를 보유한 중소기업", [([SME, own], "AND")] * 3, "부산광역시") == ab.BASIC
    named = _cond("c4", "QUALITATIVE_QUALIFICATION", None, "거제시 소상공인", op=None)  # 못 읽은 조건에 적힌 기업 규모가 다르면 넘기지 않는다
    assert _verdict("지원사업", "지원대상 : 거제시 소상공인, 중소기업", [([SME, named], "AND")] * 3, "부산광역시", sme_status="certified") == ab.ASK


def test_worker_count_is_not_a_home_address():
    text = "도내 소재 근로자 수가 10인 미만인 사업장"
    c = {"field": "BUSINESS_LOCATION", "condition_type": "ELIGIBILITY", "value": ["강원"], "evidence_reference": {"start_char": 0, "end_char": len(text)}}
    assert source_check.doubt(c, text) is None
    assert source_check.doubt({**c, "evidence_reference": {"start_char": 0, "end_char": 11}}, "도내 거주 근로자 채용") == "사람의 거주지·근무지"


def test_prepare_leaves_the_input_alone():
    row, d = _pair("지원대상 : 울산지역 중소기업", [_region("울산지역", "울산지역"), SME])
    row, recs = {**row, "notice_meta": {"title": "[울산] 지원사업"}}, [d, d, None]
    before = str((row, recs))
    new, out = rx.prepare(row, recs)
    assert str((row, recs)) == before and out[2] is None
    assert av.key(out[0]["row"]["gold_conditions"][0])[3] == ("REGION:3100000000",)
    assert new["prefill_candidates"][-1]["extraction_method"] == "title"


def _own(raw):
    return _cond("c4", "QUALITATIVE_QUALIFICATION", None, raw, op=None)


def test_met_only_when_no_read_leaves_a_condition_to_check():
    text = "지원대상 : 특허를 보유한 중소기업"
    plain, more = ([SME], "AND"), ([SME, _own("특허를 보유한")], "AND")
    assert _verdict("지원사업", text, [plain] * 3, "부산광역시") == ab.OK
    assert _verdict("지원사업", text, [plain, plain, more], "부산광역시") == ab.BASIC  # 하나라도 개별 조건을 찾았으면 직접 확인하게 한다
    assert _verdict("지원사업", text, [plain] * 3, "부산광역시", sme_status="expected") != ab.OK


def test_unstated_exclusion_does_not_lower_the_result():
    out = {**_own("휴업 중인 기업"), "condition_type": "EXCLUSION"}
    assert _verdict("지원사업", "지원대상 : 중소기업\n지원 제외 : 휴업 중인 기업", [([SME, out], "AND")] * 3, "부산광역시") == ab.OK


@pytest.mark.parametrize("raw, want", [("「중소기업기본법」 제2조에 따른 중소기업", ab.OK), ("「중소기업기본법」 제2조에 따른 중소기업으로 제조업체", ab.BASIC)])
def test_law_name_for_a_size_already_checked(raw, want):
    named = {**_own(raw), "field": "BUSINESS_TYPE"}
    assert _verdict("지원사업", f"지원대상 : 중소기업\n{raw}", [([SME, named], "AND")] * 3, "부산광역시") == want


def test_other_region_in_title_is_not_met():
    read = ([SME], "AND")
    assert _verdict("[울산] 지원사업", "지원대상 : 중소기업", [read] * 3, "부산광역시") == ab.BASIC
    assert _verdict("[울산] 지원사업", "지원대상 : 중소기업", [read] * 3, "울산광역시") == ab.OK


@pytest.mark.parametrize("field, raw, want", [
    ("DOCUMENT_SUBMISSION", "사업자등록증 사본 1부", True), ("DOCUMENT_SUBMISSION", "사업신청서 제출", True),
    ("DOCUMENT_SUBMISSION", "기업부설연구소 인정서 제출 필수", False), ("DOCUMENT_SUBMISSION", "공장등록증 사본", False),
    ("OTHER", "수혜기업으로 선정 시 추후 성과조사 협조 필요", True), ("OTHER", "사업참여 예비선정되어 채용한", False),
    ("OTHER", "1개 업체당 최대 3개 사업장까지 지원 가능", True), ("OTHER", "2026. 1. 1. 이후 대출 건에 한해 소급 신청 가능", True),
    ("OTHER", "코드를 모르는 경우에도 신청 가능", True), ("OTHER", "코드를 모르는 경우에도 신청 가능하나, 대상 제품을 생산해야 함", False),
    ("APPLICANT_TYPE", "근로자", True), ("APPLICANT_TYPE", "육아휴직 대체인력으로 채용된 근로자", False),
    ("BUSINESS_TYPE", "국내 중소·중견기업", True), ("BUSINESS_TYPE", "중소기업, 대학, 연구기관", True), ("BUSINESS_TYPE", "중소 제조기업", False),
    ("BUSINESS_TYPE", "소상공인", False), ("BUSINESS_TYPE", "여성기업", False), ("QUALITATIVE_QUALIFICATION", "특허를 보유한 중소기업", False)])
def test_only_wording_that_asks_nothing_new_is_dropped(field, raw, want):
    own = {**_own(raw), "field": field}
    got = _verdict("지원사업", f"지원대상 : 중소기업\n{raw}", [([SME, own], "AND")] * 3, "부산광역시")
    assert (got == ab.OK) is want, got


def test_repeated_region_and_headcount_need_the_condition_itself_met():
    raw = "부산 소재 근로자 수 10인 미만인 사업장"
    staff = {**_cond("c3", "EMPLOYEE_COUNT", 10, "근로자 수 10인 미만", op="LT"), "unit": "PERSON"}
    where, own = _region("부산광역시", "부산 소재"), {**_own(raw), "field": "APPLICANT_TYPE"}
    text = f"지원대상 : 중소기업\n{raw}"
    assert _verdict("지원사업", text, [([SME, where, staff, own], "AND")] * 3, "부산광역시") == ab.OK
    assert _verdict("지원사업", text, [([SME, where, own], "AND")] * 3, "부산광역시") == ab.BASIC  # 인원 조건을 읽지 못했으면 남긴다


def test_small_merchant_without_certificate_is_not_a_confirmed_sme():
    assert _verdict("지원사업", "지원대상 : 중소기업", [([SME], "AND")] * 3, "부산광역시", sme_status="expected", business_types=["소상공인"]) != ab.OK


@pytest.mark.parametrize("raw, want", [
    ("해외시장 진출을 희망하는 기업", True), ("중국시장 진출 희망", True), ("FTA를 활용하고자 하는 국내 중소·중견기업", True), ("AI 도입 수요가 있는", True),
    ("전문가의 컨설팅이 필요한 중소기업", True), ("당해연도 기술이전 예정 기업", True), ("인증을 준비하는", True), ("승계 진행(희망)중소기업", True),
    ("수출 실적이 있거나 수출 예정인 기업", True), ("수출 실적이 있거나 수출 예정인 소상공인", False),
    ("특허를 보유하고 수출을 희망하는 기업", False), ("해외시장 진출을 희망하는 수산식품 수출업체", False), ("신용평점 710점 이상 적용 예정", False),
    ("일정 수준 이상의 역량을 갖춘 기업 참여 필요", False), ("창업을 희망하는 자", False), ("창업예정자", False),
    ("센터에서 지원받은 기업 중 수출 실적이 있거나 수출 예정인 기업", False), ("근무했던 기업에서 이직 후 재취업하려는 자", False),
    ("대전에 본사 또는 공장을 둔 중국시장 진출 희망 기업", False)])
def test_plans_and_wishes_are_not_conditions(raw, want):
    got = _verdict("지원사업", f"지원대상 : 중소기업\n{raw}", [([SME, _own(raw)], "AND")] * 3, "부산광역시")
    assert (got == ab.OK) is want, got


def _types(text, *names):
    """names마다 규모 조건 하나. 모두 필요하다(AND)고 읽은 초안."""
    return [([_cond(f"t{i}", "BUSINESS_TYPE", [n], raw) for i, (n, raw) in enumerate(names)], "AND")] * 3


def test_sizes_listed_side_by_side_mean_any_of_them():
    text = "지원대상 : 중소기업 및 소상공인"
    reads = _types(text, ("중소기업", "중소기업"), ("소상공인", "소상공인"))
    assert _verdict("지원사업", text, reads, "부산광역시") == ab.OK
    assert _verdict("지원사업", text, reads, "부산광역시", sme_status=None, business_types=["중견기업"]) != ab.OK
    text = "지원대상 : 전국 중소·중견기업"
    assert _verdict("지원사업", text, _types(text, ("중소기업", "중소·중견기업"), ("중견기업", "중소·중견기업")), "부산광역시") == ab.OK


def test_sizes_that_are_not_a_list_stay_required_together():
    text = "지원대상 : 중소기업\n신청일 현재 소상공인으로 확인된 자"
    assert _verdict("지원사업", text, _types(text, ("중소기업", "중소기업"), ("소상공인", "소상공인")), "부산광역시") != ab.OK


def test_company_or_founder_means_anyone():
    own = {**_own("기업 및 예비창업자"), "field": "APPLICANT_TYPE"}
    reads = [([_region("부산광역시", "부산 소재"), own], "AND")] * 3
    text = "지원대상 : 부산 소재 기업 및 예비창업자"
    assert _verdict("지원사업", text, reads, "부산광역시") == ab.OK
    assert _verdict("지원사업", text, reads, "부산광역시", pre_founder=True, business_age_years=None) == ab.OK
