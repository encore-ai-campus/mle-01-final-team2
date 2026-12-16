"""AND·OR·예외 조건 판정 회귀 시험(2026-12-16, 강사 12-16 가이드 ③).

12-16 47건 평가에서 나온 업력 OR 묶음(N18 'SVC Seoul Membership', biz_enyy=예비창업자,7년미만,10년미만) 사례를 고정한다.
- 예비창업자 조건이 '불충족'이어도 같은 OR 묶음의 업력 조건이 충족되면 요건은 충족이다.
- 업력이 한도를 넘으면 OR 묶음 전체가 불충족 → 불가.
판정 규칙은 바꾸지 않는다. 지금 동작을 고정해 규칙이 바뀌면 알아채게 하는 시험이다.
"""
import unittest
from datetime import date

from tools.graphrag.evaluator import Profile, evaluate_notice, parse_business_age_options

TODAY = date(2026, 12, 16)


def age_cond(cid: str, options: str, strength: str = "hard") -> dict:
    return {"cond_id": cid, "attribute": "business_age", "strength": strength, "value": parse_business_age_options(options)}


def judge(conds: list[dict], *, reviewed: bool = True, **profile) -> dict:
    notice = {"notice_id": "N", "text_requirements": "reviewed" if reviewed else "unparsed", "conditions": conds}
    return evaluate_notice(notice, Profile(**profile), None, today=TODAY)


def statuses(result: dict) -> list[str]:
    return [c.status for c in result["conditions"]]


class OrGroupTest(unittest.TestCase):
    N18 = "예비창업자,7년미만,10년미만"

    def test_n18_age_within_limit_satisfies_or_despite_pre_founder_unsat(self):
        r = judge([age_cond("biz", self.N18)], business_age_years=8, pre_founder=False)
        self.assertEqual(r["requirements"][0]["logic"], "OR")
        self.assertEqual(r["requirements"][0]["status"], "SATISFIED")
        self.assertIn("UNSATISFIED", statuses(r))  # 예비창업자 조건은 불충족으로 남지만 사유가 되지 않는다
        self.assertEqual(r["verdict"], "ELIGIBLE")

    def test_n18_unreviewed_body_stays_needs_check(self):
        r = judge([age_cond("biz", self.N18)], reviewed=False, business_age_years=8, pre_founder=False)
        self.assertEqual(r["requirements"][0]["status"], "SATISFIED")
        self.assertEqual(r["verdict"], "NEEDS_CHECK")
        self.assertIn("REQ_UNPARSED", r["reasons"])

    def test_n18_age_over_limit_is_not_eligible(self):  # P18B(업력 12년)
        r = judge([age_cond("biz", self.N18)], business_age_years=12, pre_founder=False)
        self.assertEqual(r["requirements"][0]["status"], "UNSATISFIED")
        self.assertEqual(r["verdict"], "NOT_ELIGIBLE")

    def test_pre_founder_satisfies_or(self):
        r = judge([age_cond("biz", "예비창업자,3년미만")], pre_founder=True)
        self.assertEqual(r["requirements"][0]["status"], "SATISFIED")
        self.assertEqual(r["verdict"], "ELIGIBLE")

    def test_or_with_nothing_entered_is_unknown(self):
        r = judge([age_cond("biz", "예비창업자,3년미만")])
        self.assertEqual(r["requirements"][0]["status"], "UNKNOWN")
        self.assertEqual(r["verdict"], "NEEDS_CHECK")


class AndRequirementTest(unittest.TestCase):
    def test_single_hard_fail_is_not_eligible(self):
        r = judge([age_cond("a", "3년미만")], business_age_years=5)
        self.assertEqual(r["verdict"], "NOT_ELIGIBLE")

    def test_all_satisfied_is_eligible_only_when_reviewed(self):
        self.assertEqual(judge([age_cond("a", "3년미만")], business_age_years=1)["verdict"], "ELIGIBLE")
        self.assertEqual(judge([age_cond("a", "3년미만")], reviewed=False, business_age_years=1)["verdict"], "NEEDS_CHECK")

    def test_missing_input_is_needs_check(self):
        self.assertEqual(judge([age_cond("a", "3년미만")])["verdict"], "NEEDS_CHECK")


class ExceptionTest(unittest.TestCase):
    def test_soft_fail_is_needs_check_not_rejection(self):
        r = judge([age_cond("a", "3년미만", strength="soft")], business_age_years=5)
        self.assertEqual(r["verdict"], "NEEDS_CHECK")

    def test_scope_varies_turns_hard_fail_into_needs_check(self):
        notice = {"notice_id": "N", "text_requirements": "reviewed", "scope_varies": True,
                  "conditions": [age_cond("a", "3년미만")]}
        r = evaluate_notice(notice, Profile(business_age_years=5), None, today=TODAY)
        self.assertEqual(r["verdict"], "NEEDS_CHECK")
        self.assertIn("SCOPE_VARIES", r["reasons"])

    def test_review_stale_never_eligible(self):
        notice = {"notice_id": "N", "text_requirements": "reviewed", "review_stale": True,
                  "conditions": [age_cond("a", "3년미만")]}
        r = evaluate_notice(notice, Profile(business_age_years=1), None, today=TODAY)
        self.assertIn("REVIEW_STALE", r["reasons"])
        self.assertNotEqual(r["verdict"], "ELIGIBLE")


if __name__ == "__main__":
    unittest.main()
