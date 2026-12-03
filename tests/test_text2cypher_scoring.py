import unittest

from tools.eval_text2cypher import score_answer, summarize


class ScoringTest(unittest.TestCase):
    def test_empty_gold_requires_no_rows(self):
        self.assertTrue(score_answer(set(), [])['exact'])
        self.assertFalse(score_answer(set(), [{'title': 'unexpected'}])['exact'])
        self.assertFalse(score_answer(set(), [{'title': None}])['exact'])

    def test_service_failure_not_correct_abstention(self):
        rows = [{'expect': 'none', 'outcome': outcome, 'reason_code': reason, 'executed': False}
                for outcome, reason in [('held', 'NO_CYPHER'), ('degraded', 'SERVICE_DEGRADED'),
                                        ('held', 'CYPHER_BLOCKED'), ('error', None)]]
        result = summarize(rows)
        self.assertEqual(result['none_accuracy'], 0.25)
        self.assertEqual(result['none_unavailable'], 2)
