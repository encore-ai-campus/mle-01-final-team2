"""확인 필요 세분: 기본 조건 충족 · 개별 조건 확인 / 기본 조건 확인 필요(판정은 그대로)."""
import unittest

from tools.graphrag.evaluator import (H3_REASON, NEEDS_CHECK, SAT, UNK, UNSAT, CondResult, basic_conditions_met,
                                      individual_conditions, missing_inputs)


def cond(cid, status, reason="", evidence=""):
    return CondResult(cond_id=cid, attribute="x", status=status, strength="soft", reason=reason, evidence=evidence)


def result(conds, req_status="UNKNOWN", reasons=("UNKNOWN_CONDITION",), verdict=NEEDS_CHECK):
    return {"verdict": verdict, "reasons": list(reasons), "conditions": conds,
            "requirements": [{"req_id": "R", "status": req_status, "cond_ids": [c.cond_id for c in conds]}]}


IND = "평가 규칙 없는 속성 other"


class BasicConditionsMet(unittest.TestCase):
    def test_only_individual_unknowns_left(self):
        r = result([cond("a", SAT), cond("b", UNK, IND, "GAP 인증을 받은 농가")], reasons=("UNKNOWN_CONDITION",))
        self.assertTrue(basic_conditions_met(r))
        self.assertEqual(individual_conditions(r), ["GAP 인증을 받은 농가"])

    def test_missing_profile_or_unsatisfied_is_not_basic_met(self):
        self.assertFalse(basic_conditions_met(result([cond("a", SAT), cond("b", UNK, "업력 미입력")])))
        self.assertFalse(basic_conditions_met(result([cond("a", UNSAT), cond("b", UNK, IND)], reasons=("SOFT_CONDITION_UNSATISFIED", "UNKNOWN_CONDITION"))))

    def test_unreviewed_body_is_not_basic_met_but_only_individual_is(self):
        self.assertFalse(basic_conditions_met(result([cond("a", SAT), cond("b", UNK, IND)], reasons=("REQ_UNPARSED", "UNKNOWN_CONDITION"))))
        self.assertTrue(basic_conditions_met(result([cond("b", UNK, IND)])))  # 기본 조건 없이 개별 조건만: 기본 조건 충족
        self.assertFalse(basic_conditions_met(result([], reasons=("UNKNOWN_CONDITION",))))  # 아무 조건도 없으면 아님

    def test_other_verdicts_are_not_split(self):
        self.assertFalse(basic_conditions_met(result([cond("a", SAT)], req_status=SAT, reasons=(), verdict="ELIGIBLE")))

    def test_checklist_drops_headers_and_cost_rules(self):
        r = result([cond("a", SAT), cond("b", UNK, IND, "| 참여기업 모집 | 접수 |"), cond("c", UNK, IND, "지원금 교부, 환수 등은 조례에 따름"),
                    cond("d", UNK, IND, "○ 다음 각 호의 어느 하나에 해당하는 경우 제외"), cond("e", UNK, IND, "- 공장 등록을 필한 제조업체")])
        self.assertEqual(individual_conditions(r), ["공장 등록을 필한 제조업체"])

    def test_checklist_merges_same_condition_from_body_and_attachment(self):
        r = result([cond("a", UNK, IND, "「농업경영체육성법」제4조제1항제1호에 따라 농업경영정보를 등록한 농업인 및 농업법인"),
                    cond("b", UNK, IND, "❍ 지원대상 : ｢농업경영체육성법｣ 제4조제1항제1호에 따라 농업경영정보를 등록한 농업인 및 농업법인"),
                    cond("c", UNK, IND, "☞ 공장 등록을 필한 제조업체")])
        self.assertEqual(individual_conditions(r), ["「농업경영체육성법」제4조제1항제1호에 따라 농업경영정보를 등록한 농업인 및 농업법인",
                                                    "공장 등록을 필한 제조업체"])

    def test_missing_inputs_name_profile_fields(self):
        r = result([cond("a", UNK, "업력 미입력"), cond("b", UNK, H3_REASON), cond("c", UNK, "보유 인증(벤처기업) 미입력"), cond("d", UNK, IND)])
        self.assertEqual(missing_inputs(r), {"business_age", "region_detail", "certification"})
        self.assertEqual(missing_inputs(result([cond("a", UNK, "업력 미입력")], verdict="NOT_ELIGIBLE")), set())


if __name__ == "__main__":
    unittest.main()
