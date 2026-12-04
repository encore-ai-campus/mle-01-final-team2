"""Synthetic DB evaluation rows must not overwrite existing or expired inputs."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import evaluation_profiles as target


def packet():
    return {'dataset_id': 'three_value_holdout_20261203_v1', 'as_of': '2026-12-03',
            'profiles': [{'profile_id': f'P{i:02}', 'label': f'Synthetic {i}',
                          'profile': {'business_age_years': i}, 'review_only_facts': {}} for i in range(1, 7)],
            'notices': [{'case_id': f'N{i:02}', 'notice_id': f'SYN:{i}', 'chunks': [],
                         'profile_ids': ['P01', 'P02', 'P03'] if i % 2 else ['P04', 'P05', 'P06']} for i in range(1, 21)]}


class FakeClient:
    def __init__(self):
        self.rows, self.writes = [], 0

    def select(self, table, columns, filters):
        assert table == target.TABLE
        assert filters == {'dataset_id': 'eq.three_value_holdout_20261203_v1'}
        return deepcopy(self.rows)

    def insert(self, table, rows):
        assert table == target.TABLE
        self.writes += 1
        for row in rows:
            self.rows.append({**deepcopy(row), 'expires_at': (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()})


class ProfileDbTests(unittest.TestCase):
    def test_existing_eval_runs_fixture_roundtrip_and_scope(self):
        class Rest:
            def __init__(self):
                self.rows = []
            def insert(self, table, rows):
                self.assert_table(table)
                self.rows.extend(deepcopy(rows))
            def assert_table(self, table):
                assert table == 'eval_runs'
            def select(self, table, columns, filters):
                self.assert_table(table)
                assert filters['system_variant'] == 'eq.evaluation_profile_fixture_v1'
                assert filters['dataset'] == 'eq.three_value_holdout_20261203_v1'
                return deepcopy(self.rows)
        rest = Rest()
        c = target.ExistingEvalRunsProfiles(rest)
        self.assertEqual(target.seed(c, packet())['inserted'], 6)
        self.assertEqual(target.seed(c, packet())['inserted'], 0)
        self.assertEqual(len(rest.rows), 6)
        self.assertTrue(all(r['verdict'] is None for r in rest.rows))

    def test_seed_is_idempotent(self):
        c = FakeClient()
        self.assertEqual(target.seed(c, packet())['inserted'], 6)
        self.assertEqual(target.seed(c, packet())['inserted'], 0)
        self.assertEqual(c.writes, 1)

    def test_changed_row_is_not_overwritten(self):
        c = FakeClient()
        target.seed(c, packet())
        c.rows[0]['profile']['business_age_years'] = 999
        with self.assertRaisesRegex(ValueError, 'not overwritten'):
            target.seed(c, packet())
        self.assertEqual(c.writes, 1)

    def test_expired_input_is_rejected(self):
        c = FakeClient()
        target.seed(c, packet())
        c.rows[0]['expires_at'] = '2000-01-01T00:00:00+00:00'
        with self.assertRaisesRegex(ValueError, 'expired'):
            target.verify(c.rows, packet())

    def test_evaluation_reads_six_db_rows_for_sixty_assigned_pairs(self):
        p, c = packet(), FakeClient()
        target.seed(c, p)
        engine = SimpleNamespace(by_id={n['notice_id']: {'notice_id': n['notice_id'], 'conditions': []} for n in p['notices']},
                                 chunks=[], rg=None)
        with patch('graphrag.engine.Engine', return_value=engine):
            result = target.evaluate(c, p)
        self.assertEqual(result['profile_rows_verified'], 6)
        self.assertEqual(result['judgment_count'], 60)
        self.assertFalse(result['human_gold'])
        self.assertEqual(len({r['judgment_id'] for r in result['predictions']}), 60)

    def test_non_temporary_rows_are_rejected(self):
        c = FakeClient()
        target.seed(c, packet())
        c.rows[0]['is_temporary'] = False
        with self.assertRaises(ValueError):
            target.verify(c.rows, packet())


if __name__ == '__main__':
    unittest.main()
