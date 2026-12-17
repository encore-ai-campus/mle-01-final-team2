from datetime import date

import pytest

from tools.graphrag.evaluator import DEFAULT_OPTIONS, Profile, SAT, UNK, UNSAT, evaluate_condition
from tools.graphrag.regions import RegionGraph


def evaluate_registration(pre_founder, start_date):
    condition = {
        "cond_id": "SYN:BUSINESS_REGISTRATION",
        "attribute": "business_registration",
        "strength": "hard",
        "value": {"registered": True},
        "evidence": "explicit registered-business requirement",
    }
    profile = Profile(pre_founder=pre_founder, business_start_date=start_date)
    return evaluate_condition(condition, profile, RegionGraph(), DEFAULT_OPTIONS,
                              [date(2026, 12, 17)]).status


@pytest.mark.parametrize(("pre_founder", "start_date", "expected"), [
    (True, None, UNSAT),
    (True, date(2024, 1, 1), UNSAT),
    (False, date(2024, 1, 1), SAT),
    (False, None, UNK),
    (None, date(2024, 1, 1), UNK),
    (None, None, UNK),
])
def test_business_registration_uses_existing_profile_facts(pre_founder, start_date, expected):
    assert evaluate_registration(pre_founder, start_date) == expected
