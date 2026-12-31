"""조건이나 기관을 분명히 말한 질문은 그래프로, 자기 자격·추천 질문은 전과 같이(2026-12-29, 팀 검토 전)."""
import pytest

from agent.orchestrator import rule_plan
from agent.rag.text2cypher import authorize_public_cypher, fix_category_path, fix_city_condition, fix_org_relation

PATH = "-[:HAS_REQUIREMENT]->(:Requirement)-[:HAS_CONDITION]->(:Condition)-[:ABOUT]->"


def plan(q, notice=None):
    return rule_plan(q, None, notice, lambda _: False)[0]


@pytest.mark.parametrize("q", [
    "함양군에 있는 기업만 신청할 수 있는 지원사업 뭐 있어?",
    "강원특별자치도 원주시 업체로 한정한 금융 지원사업 알려줘",
    "신청 지역 조건이 화성시로 적힌 공고 찾아줘",
    "창업진흥원에서 지금 신청할 수 있는 사업 있어?",
    "(주)한국법률데이터에서 지금 신청할 수 있는 지원사업 뭐 있어?",
    "와이앤아처 주식회사에서 지금 모집하는 지원사업 뭐 있어?",
    "한라대학교 창업보육센터에서 지금 신청받는 지원사업이 뭐가 있지?",
    "국세청에서 지금 신청할 수 있는 지원사업이 있을까요?",
    "한국전기연구원에서 현재 신청을 받고 있는 지원사업이 있을까요?",
])
def test_explicit_condition_goes_to_graph(q):
    assert plan(q) == ["graph_query"]


@pytest.mark.parametrize("q", [
    "진주시 기업이 신청할 수 있는 지원사업 찾아줘",
    "우리 회사는 함양군에 있는데 신청할 수 있는 사업 있어?",
    "원주시에서 받을 만한 지원금 뭐 있어?",
    "원청사에서 ESG 경영을 요구받는 기업만 신청할 수 있나요?",
    "창업보육센터에서 신청할 수 있는 사업",
    "서울 소재 기업만 신청할 수 있는 지원사업 중 직원 10명 규모인 저희가 신청할 수 있는 사업이 있나요?",
    "저희는 직원 10명 규모의 소프트웨어 개발 회사인데, 창업진흥원에서 신청할 수 있는 지원사업이 있을까요?",
    "우리 중소 제조업체가 신청할 수 있는 한국산업진흥협회 지원사업 있어?",
    "고용노동부에서 신청받는 [충북] 2026년 청년일자리도약장려금 참여기업 모집 공고는 어떤 절차로 선정하는 거지?",
    "강원특별자치도 기업만 신청할 수 있는 ‘2026년 인센티브 지원계획 공고’ 지원금은 얼마지?",
])
def test_eligibility_and_recommendation_stay(q):
    assert "graph_query" not in (plan(q) or [])


@pytest.mark.parametrize("q", [
    "기보에서 해주는 지원 뭐가 있어?", "코트라 거 뭐 떠 있는지 봐줘", "창업진흥원에는 지금 어떤 프로그램이 있나요?", "콘진원 쪽으로 넣어볼 만한 사업 있을까요",
    "KIAT가 띄운 공고문들 보여주세요", "농진원에서 지원받을 수 있는 거 있으면 다 알려줘",
])
def test_only_an_agency_and_common_words_list_its_notices(q):
    """2027-01-01, 팀 검토 전."""
    assert plan(q) == ["graph_query"]


@pytest.mark.parametrize("q", [
    "코트라가 뭐야", "소진공 알려줘", "코트라 뭐 하는 곳이야?", "소진공은 어디 있어?", "기보 보증 지원 뭐 있어?", "중진공 해외 지원 있어?", "코트라 전화번호 알려줘",
    "창진원 예비창업패키지 알려줘", "소진공 신청 서류 알려줘", "기보에서 내가 받을 수 있는 거",
])
def test_other_words_about_an_agency_are_left_to_the_other_rules(q):
    assert "graph_query" not in (plan(q) or [])


def test_agency_words_on_a_named_notice_stay():
    assert "graph_query" not in (plan("코트라 거 뭐 떠 있는지 봐줘", "BIZINFO:1") or [])


def test_limited_words_on_a_named_notice_stay():
    assert "graph_query" not in (plan("함양군에 있는 기업만 신청할 수 있어?", "BIZINFO:1") or [])


def test_city_and_province_become_one_condition():
    q = f"MATCH (n:Notice){PATH}(r:Region {{name: '경기도'}}) MATCH (n){PATH}(k:Concept {{name: '화성시'}}) RETURN n.notice_id"
    got = fix_city_condition(q, "경기도 화성시 기업만 신청할 수 있는 사업")
    assert got.count("(r:Region {full_name: '경기도 화성시'})") == 1 and got.count("(k:Region {full_name: '경기도 화성시'})") == 1
    assert "전남광주통합특별시 북구" in fix_city_condition(q.replace("경기도", "광주광역시").replace("화성시", "북구"), "광주 북구 기업만")
    for other in ("화성시 기업만", "경기도 화성시와 서울 중구", "경기도 전체나 경기도 화성시", "경기도 수원시 장안구 기업만"):
        assert fix_city_condition(q, other) == q


def test_category_and_any_company_are_not_conditions():
    q = f"MATCH (n:Notice){PATH}(r:Region {{name: '함안군'}}) MATCH (n){PATH}(c:Concept {{name: '기업'}}) MATCH (n){PATH}(k:Concept {{name: '경영'}}) RETURN n.notice_id"
    got = fix_category_path(q)
    assert "Concept" not in got and "(n)-[:IN_SUPPORT_CATEGORY]->(k:SupportCategory {name: '경영'})" in got
    used = f"MATCH (n:Notice){PATH}(r:Region {{name: '함안군'}}) MATCH (n){PATH}(c:Concept {{name: '기업'}}) RETURN c.name"
    assert fix_category_path(used) == used


def test_org_that_takes_applications_is_announcer_or_operator():
    asks, both = "주식회사 다임에서 지금 신청할 수 있는 지원사업이 뭐가 있나요?", "-[:ANNOUNCED_BY|EXECUTED_BY]->"
    concept = f"MATCH (n:Notice){PATH}(k:Concept {{name: '주식회사 다임'}}) RETURN n.notice_id AS notice_id LIMIT 50"
    operator = "MATCH (n:Notice)-[:EXECUTED_BY]->(o:Organization {name: '창업진흥원'}) RETURN n.notice_id AS notice_id LIMIT 50"
    assert f"(n:Notice){both}(k:Organization {{name: '주식회사 다임'}})" in fix_org_relation(concept, asks)
    where = concept.replace(" {name: '주식회사 다임'})", ") WHERE (k.name = '주식회사 다임')")
    assert f"(n:Notice){both}(k:Organization) WHERE (k.name = '주식회사 다임')" in fix_org_relation(where, asks)
    got = fix_org_relation(operator, "창업진흥원에서 신청받는 사업 뭐 있어?")
    assert both in got
    assert authorize_public_cypher(got)[0]
    assert fix_org_relation(operator, "창업진흥원이 맡은 사업 중에 지금 신청받는 거") == operator
    assert fix_org_relation(concept, "함양군 기업만 신청할 수 있는 사업") == concept
