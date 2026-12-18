import json
from datetime import date
from pathlib import Path

from api.schemas.eligibility import ApplicantProfile
from api.services.eligibility import EngineEligibilityService


ROOT = Path(__file__).resolve().parents[1]
NOTICE_ID = "BIZINFO:PBLN_000000000126184"
CONDITION_ID = "GOLD:3NMR4N3NQ4FYSWQKWSWJYGU7"


def _fixed_case(case_id):
    path = ROOT / "data/evaluations/core_goldset_baseline_20261215/frozen_profile_labels_47_fixed.jsonl"
    return next(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if json.loads(line)["case_id"] == case_id)


def _evaluate(case_id):
    case = _fixed_case(case_id)
    service = EngineEligibilityService(
        use_cleaned=True,
        live=False,
        as_of=date.fromisoformat(case["as_of"]),
        include_development_gold=False,
    )
    response = service.judge_notice(NOTICE_ID, ApplicantProfile(**case["profile_input"])).model_dump(mode="json")
    result = next(row for row in response["results"] if row.get("notice_id") == NOTICE_ID)
    condition = next(row for row in result["conditions"] if row.get("cond_id") == CONDITION_ID)
    return result, condition


def test_suseonggu_site_does_not_satisfy_donggu_scope():
    result, condition = _evaluate("N03-P03B")

    assert condition["status"] == "UNSATISFIED"
    assert result["verdict"] == "NOT_ELIGIBLE"


def test_three_month_requirement_remains_in_source_and_notice_gate_stays_closed():
    service_record = ROOT / "data/reviews/requirements/service/reviewed_condition_gold.jsonl"
    row = next(json.loads(line) for line in service_record.read_text(encoding="utf-8").splitlines()
               if json.loads(line)["notice_id"] == NOTICE_ID)

    assert "3개월 이상 영업" in row["source_text"]
    assert row["whole_notice_conditions_complete"] is False
