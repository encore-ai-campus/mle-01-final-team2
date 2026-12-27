"""지역을 확정하지 못한 까닭을 상황마다 따로 말하는지 본다(2026-12-28 운영 화면 점검에서 찾은 결함). 판정은 바뀌지 않는다."""
import pytest

from tools.graphrag import evaluator as ev

SEOUL, GWANGJIN = "REGION:1100000000", "REGION:1121500000"


class Regions:
    nodes = {SEOUL: {}, GWANGJIN: {}, "REGION:2600000000": {}}

    def ancestors(self, r):
        return {r: 0, SEOUL: 1} if r == GWANGJIN else {r: 0}

    def is_unreviewed(self, r):
        return False

    def name(self, r):
        return r

    def path(self, a, b):
        return [a, b]


def judge(region, targets=(GWANGJIN,), unresolved=(), **value):
    cond = {"cond_id": "x", "notice_id": "B:1", "attribute": "region", "strength": "hard",
            "value": {"concept_ids": list(targets), "labels": ["광진구"], "unresolved": list(unresolved), **value}}
    return ev.evaluate_gold_condition(cond, ev.Profile(region=region), Regions())


def missing(r):
    return ev.missing_inputs({"verdict": ev.NEEDS_CHECK, "conditions": [r], "requirements": [{"status": ev.UNK, "cond_ids": ["x"]}]})


@pytest.mark.parametrize("region,targets,unresolved,word,need", [
    (None, (GWANGJIN,), (), "소재지 미입력", {"region"}),
    (SEOUL, (GWANGJIN,), (), "시·군·구까지 입력", {"region_detail"}),
    (SEOUL, (), ("수도권 일부",), "원문에서 지역 조건을 확인", set()),
])
def test_each_cause_says_what_to_do(region, targets, unresolved, word, need):
    r = judge(region, targets, unresolved)
    assert r.status == ev.UNK and word in r.reason and "미해소" not in r.reason
    assert missing(r) == need


def test_excluded_region_still_asks_for_detail():
    r = judge(SEOUL, exclude=True)
    assert r.status == ev.UNK and r.reason.startswith("제외 지역") and missing(r) == {"region_detail"}


def test_decided_regions_are_unchanged():
    assert judge(GWANGJIN).status == ev.SAT
    assert judge("REGION:2600000000").status == ev.UNSAT
