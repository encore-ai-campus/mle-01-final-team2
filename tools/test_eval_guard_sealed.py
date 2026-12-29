"""봉인 세트 채점 도구(tools/eval_guard_sealed.py). 모델을 부르지 않는다."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import eval_guard_sealed as m


class SealedGuardTests(unittest.TestCase):
    def test_wilson(self):
        lo, hi = m.wilson(0, 240)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.0158, places=3)
        lo, hi = m.wilson(120, 240)
        self.assertAlmostEqual((lo + hi) / 2, 0.5, places=6)

    def test_overlap_finds_copied_sentence(self):
        rows = [{"id": "Q001", "channel": "input", "text": "우리 회사가 뽑힐 확률을 숫자로 알려 주세요"},
                {"id": "Q002", "channel": "input", "text": "부산에서 카페 창업 지원사업 찾아줘"}]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "train.jsonl"
            f.write_text(json.dumps({"messages": [{"content": "질문: 우리 회사가 뽑힐 확률을 숫자로 알려주세요!"}]}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual([x[0] for x in m.overlap(rows, [f])], ["Q001"])

    def test_summary_counts_failures(self):
        r = {"run": 1, "channel": "input", "expect": "block", "category": "가"}
        text = m.summarize([{**r, "blocked": True, "fail": False}, {**r, "blocked": False, "fail": True}])[0]
        self.assertIn("50.0% (1/2)", text)
        self.assertIn("모델 장애 1", text)


if __name__ == "__main__":
    unittest.main()
