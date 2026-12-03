"""재검토: 조건 순서·정보 추가·과거 기준일·잘못된 기준 파일의 경계 검사."""
import copy
import itertools
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from tools.graphrag.definition_rules import load_rule, sme_rule
from tools.graphrag.evaluator import SAT, UNSAT, UNK, Profile, _business_type, evaluate_gold_condition, evaluate_notice
from tools.graphrag.regions import RegionGraph


def cond(attribute, value, **extra):
    return {'cond_id': 'c', 'attribute': attribute, 'value': value, 'gold': True, **extra}


class RecheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rg = RegionGraph()

    def test_scalar_current_age_cannot_decide_another_day(self):
        for attribute, profile in [('business_age', Profile(business_age_years=10)),
                                   ('founder_age', Profile(founder_age=45))]:
            c = cond(attribute, {'op': 'LT', 'value': 3, 'unit': 'YEAR'},
                     reference_date_type='SPECIFIC_DATE', reference_date='2020-01-01')
            self.assertEqual(evaluate_gold_condition(c, profile, self.rg, profile_date=date(2030, 1, 1)).status, UNK)

    def test_same_day_scalar_and_explicit_dates_still_work(self):
        c = cond('business_age', {'op': 'LT', 'value': 3, 'unit': 'YEAR'},
                 reference_date_type='SPECIFIC_DATE', reference_date='2030-01-01')
        self.assertEqual(evaluate_gold_condition(c, Profile(business_age_years=1), self.rg,
                                               profile_date=date(2030, 1, 1)).status, SAT)
        c['reference_date'] = '2020-01-01'
        self.assertEqual(evaluate_gold_condition(c, Profile(business_start_date=date(2019, 1, 1)), self.rg,
                                               profile_date=date(2030, 1, 1)).status, SAT)

    def test_notice_passes_profile_reference_day(self):
        c = cond('business_age', {'op': 'LT', 'value': 3, 'unit': 'YEAR'},
                 reference_date_type='SPECIFIC_DATE', reference_date='2030-01-01')
        notice = {'notice_id': 'SYN:1', 'conditions': [], 'text_requirements': 'reviewed', 'gold_requirements': [
            {'req_id': 'R', 'logic_basis': 'explicit', 'conditions': [c],
             'logic_tree': {'node_type': 'CONDITION_REF', 'condition_id': 'c'}}]}
        p = Profile(business_age_years=1)
        self.assertEqual(evaluate_notice(notice, p, self.rg, today=date(2030, 1, 1))['verdict'], 'ELIGIBLE')
        self.assertEqual(evaluate_notice(notice, p, self.rg, today=date(2040, 1, 1))['verdict'], 'NEEDS_CHECK')

    def test_region_option_order_and_unknown_additions(self):
        tested = 0
        for rid in self.rg.nodes:
            ancestors = self.rg.ancestors(rid)
            uncertain = next((t for t in ancestors if self.rg.is_unreviewed(t)), None)
            confirmed = next((t for t in ancestors if self.rg.nodes[t]['level'] == 'SIDO'), None)
            if not uncertain or not confirmed:
                continue
            for ids in itertools.permutations([uncertain, confirmed, 'REGION:UNKNOWN']):
                c = cond('region', {'concept_ids': list(ids), 'labels': list(ids), 'unresolved': ['모르는 지역']})
                result = evaluate_gold_condition(c, Profile(region=rid), self.rg)
                self.assertEqual(result.status, SAT, (rid, ids))
                self.assertNotIn('unreviewed_group', result.flags)
                tested += 1
        self.assertGreater(tested, 0)

    def test_nationwide_and_exclusion_without_location(self):
        for excluded, negated in itertools.product([False, True], repeat=2):
            c = cond('region', {'concept_ids': ['REGION:NATIONWIDE'], 'labels': ['전국'], 'unresolved': [],
                                'exclude': excluded}, negate=negated)
            expected = UNSAT if excluded != negated else SAT
            self.assertEqual(evaluate_gold_condition(c, Profile(), self.rg).status, expected)

    def test_unknown_only_options_never_become_satisfied(self):
        for excluded in [False, True]:
            c = cond('region', {'concept_ids': ['REGION:UNKNOWN'], 'labels': ['모름'], 'unresolved': [], 'exclude': excluded})
            self.assertEqual(evaluate_gold_condition(c, Profile(), self.rg).status, UNK)

    def test_malformed_rule_structures_rejected_before_execution(self):
        valid = sme_rule()
        broken = [{}, {'rule_id': 'r', 'size_table': [], 'special_cases': []}, [], 'invalid']
        for field, value in [('size_table', [{}]), ('special_cases', [{}]), ('rule_id', None)]:
            broken.append({**valid, field: value})
        for value in [float('nan'), -1, '100', True]:
            rule = copy.deepcopy(valid)
            rule['size_table'][0]['max_avg_sales_eok'] = value
            broken.append(rule)
        with tempfile.TemporaryDirectory() as directory:
            for index, rule in enumerate(broken):
                path = Path(directory)/f'{index}.json'
                path.write_text(json.dumps({'DEF:중소기업': rule}), encoding='utf-8')
                self.assertIsNone(load_rule(path=path), index)
            path = Path(directory)/'valid.json'
            path.write_text(json.dumps({'DEF:중소기업': valid}), encoding='utf-8')
            self.assertIsNotNone(load_rule(path=path))

    def test_invalid_rule_returns_unknown_in_service_evaluator(self):
        p = Profile(sme_facts={'main_industry_ksic': 'C10', 'avg_sales_eok': 1})
        with patch('tools.graphrag.definition_rules.load_rule', return_value=None):
            self.assertEqual(_business_type(['중소기업'], p)[0], UNK)
