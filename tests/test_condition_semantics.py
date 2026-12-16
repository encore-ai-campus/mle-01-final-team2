import pytest

from tools.graphrag.condition_semantics import explicit_relation


@pytest.mark.parametrize("text", [
    "제품 또는 서비스 출시를 준비 중인 예비창업자",
    "용인시 본사 또는 용인시 사업장",
    "제조·판매·유통 중 하나를 충족하는 기업",
])
def test_explicit_alternatives_are_or_candidates(text):
    assert explicit_relation(text) == "OR"


@pytest.mark.parametrize("text", [
    "아래 요건을 모두 충족해야 함",
    "각각 충족하는 기업",
])
def test_explicit_cumulative_requirements_are_and_candidates(text):
    assert explicit_relation(text) == "AND"


@pytest.mark.parametrize("text", [
    "제조 및 판매 기업",
    "제품 또는 서비스를 준비하고, 모두 충족해야 함",
    "지원 대상 기업",
    "",
])
def test_ambiguous_or_mixed_relations_stay_unresolved(text):
    assert explicit_relation(text) is None
