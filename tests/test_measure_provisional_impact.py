"""임시 통과 영향 측정(tools/measure_provisional_impact.py)의 켬/끔 셈."""
from __future__ import annotations

import unittest

from tools import measure_provisional_impact as M


class ImpactTests(unittest.TestCase):
    def test_off_moves_provisional_to_needs_check(self):
        rows = [{"notice_id": "a", "verdict": "ELIGIBLE", "provisional": True},
                {"notice_id": "b", "verdict": "ELIGIBLE"},
                {"notice_id": "c", "verdict": "NOT_ELIGIBLE"}]
        out = M.impact(rows)
        self.assertEqual(out["on"], {"ELIGIBLE": 2, "NOT_ELIGIBLE": 1})
        self.assertEqual(out["off"], {"ELIGIBLE": 1, "NEEDS_CHECK": 1, "NOT_ELIGIBLE": 1})
        self.assertEqual(out["eligible_share_provisional"], 0.5)
        self.assertEqual(out["provisional_ids"], ["a"])


if __name__ == "__main__":
    unittest.main()
