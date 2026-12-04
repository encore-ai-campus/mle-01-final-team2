"""평가 도구 자체의 경계·음성 대조·검증 범위 검사를 고정한다."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import verdict_oracle_check as check
from graphrag.regions import RegionGraph


def leaf(cid):
    return {'node_type': 'CONDITION_REF', 'condition_id': cid}


def fixture(nid='SYN:1', nationwide=False, with_age=False):
    region = {'cond_id': 'r', 'attribute': 'region', 'gold': True, 'negate': False,
              'value': {'concept_ids': ['REGION:NATIONWIDE' if nationwide else 'REGION:1100000000'],
                        'labels': ['전국' if nationwide else '서울'], 'unresolved': []}}
    conditions = [region]
    tree = leaf('r')
    if with_age:
        conditions.append({'cond_id': 'a', 'attribute': 'business_age', 'gold': True,
                           'value': {'op': 'LT', 'value': 3, 'unit': 'YEAR'}})
        tree = {'node_type': 'LOGICAL_GROUP', 'operator': 'OR', 'children': [leaf('r'), leaf('a')]}
    return {nid: {'requirements': [{'req_id': 'R', 'logic_basis': 'explicit', 'logic_tree': tree,
                                    'conditions': conditions}]}}


def engine(nids=('SYN:1',)):
    return SimpleNamespace(notices=[], rg=RegionGraph(), by_id={nid: {
        'notice_id': nid, 'conditions': [], 'source': 'KSTARTUP', 'text_requirements': 'unparsed'
    } for nid in nids})


class OracleToolTest(unittest.TestCase):
    def test_nationwide_candidates_and_normal_comparison(self):
        eng = engine()
        data = fixture(nationwide=True)
        self.assertIn('REGION:NATIONWIDE', check.candidate_values(data['SYN:1']['requirements'], eng.rg)[0])
        report = check.run_check(data, eng)
        self.assertTrue(report['validation_passed'])
        self.assertEqual(report['condition_mismatch'], 0)

    def test_missing_notice_is_reported_without_discarding_other_results(self):
        data = {**fixture(), **fixture('SYN:MISSING')}
        report = check.run_check(data, engine())
        self.assertEqual((report['requested_notices'], report['evaluated_notices'], report['skipped_notice_count']), (2, 1, 1))
        self.assertFalse(report['validation_passed'])
        self.assertGreater(report['pairs'], 0)

    def test_empty_inputs_and_no_requirements_not_a_pass(self):
        for data in [{}, {'SYN:1': {'requirements': []}}]:
            report = check.run_check(data, engine())
            self.assertFalse(report['coverage_complete'])
            self.assertFalse(report['validation_passed'])

    def test_empty_and_unsupported_logic_unknown(self):
        self.assertEqual(check.k3_and([]), check.UNK)
        self.assertEqual(check.k3_or([]), check.UNK)
        self.assertEqual(check.tree({'node_type': 'LOGICAL_GROUP', 'operator': 'UNRESOLVED', 'children': [leaf('r')]}, {'r': check.SAT}), check.UNK)
        self.assertEqual(check.tree(leaf('missing'), {}), check.UNK)

    def test_reference_path_limit_matches_documented_three_hops(self):
        g = SimpleNamespace(parents={str(i): [(str(i+1), 'WITHIN')] for i in range(5)})
        self.assertEqual(check.ancestors(g, '0'), {'0', '1', '2', '3'})

    def test_mutants_detected_and_runtime_globals_restored(self):
        before = (check.judge.BOUNDARY_YEARS, check.judge.region_match, check.judge.combine)
        report = check.run_check(fixture(with_age=True), engine(), mutants=True)
        self.assertTrue(report['validation_passed'])
        self.assertTrue(all(x['detected'] for x in report['mutations'].values()))
        self.assertEqual(before, (check.judge.BOUNDARY_YEARS, check.judge.region_match, check.judge.combine))

    def test_weak_cases_do_not_claim_mutation_detection(self):
        report = check.run_check(fixture(nationwide=True), engine(), mutants=True)
        self.assertFalse(report['validation_passed'])
        self.assertTrue(all(not x['detected'] for x in report['mutations'].values()))

    def test_final_eligibility_is_checked_against_oracle_not_sut_itself(self):
        wrong = {'verdict': 'ELIGIBLE', 'conditions': [SimpleNamespace(cond_id='r', status=check.SAT)],
                 'requirements': [{'req_id': 'R', 'status': check.SAT}]}
        with patch.object(check, 'evaluate_notice', return_value=wrong):
            report = check.run_check(fixture(), engine())
        self.assertGreater(report['invariant_violations'], 0)
        self.assertFalse(report['validation_passed'])

    def test_missing_source_files_write_report_and_exit_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'nested/result.json'
            with patch.object(check, 'Engine', return_value=engine()):
                code = check.main(['--gold-root', directory, '--gold-split', 'absent', '--out', str(path)])
            self.assertEqual(code, 2)
            report = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(len(report['missing_source_files']), 2)
            self.assertFalse(report['validation_passed'])

    def test_incomplete_data_and_disagreement_have_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ['reviewed_condition_gold.jsonl', 'reviewed_logic_gold.jsonl']:
                (root/name).write_text('', encoding='utf-8')
            with patch.object(check.gold_bridge, 'load', return_value=fixture('MISSING')), patch.object(check, 'Engine', return_value=engine()):
                self.assertEqual(check.main(['--gold-root', directory, '--gold-split', '.']), 2)
            wrong = {'verdict': 'ELIGIBLE', 'conditions': [SimpleNamespace(cond_id='r', status=check.SAT)],
                     'requirements': [{'req_id': 'R', 'status': check.SAT}]}
            with patch.object(check.gold_bridge, 'load', return_value=fixture()), patch.object(check, 'Engine', return_value=engine()), patch.object(check, 'evaluate_notice', return_value=wrong):
                self.assertEqual(check.main(['--gold-root', directory, '--gold-split', '.']), 1)

    def test_invalid_profile_limit_rejected(self):
        with self.assertRaises(ValueError):
            check.run_check(fixture(), engine(), per_notice=0)
        with self.assertRaises(SystemExit) as raised:
            check.main(['--per-notice', '-1'])
        self.assertEqual(raised.exception.code, 2)
