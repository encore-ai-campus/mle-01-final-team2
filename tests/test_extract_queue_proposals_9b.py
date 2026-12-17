"""tools/extract_queue_proposals_9b.py: 조각 나누기, 근거 검사, 이어 하기·중복 정리."""
import json
import tempfile
import unittest
from pathlib import Path

from tools import extract_queue_proposals_9b as x


class FakeClient:
    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def complete(self, text):
        self.calls += 1
        return self.answer


class ProposalTests(unittest.TestCase):
    def test_pieces_respect_limit(self):
        ps = x.pieces("가" * 30 + "\n" + "나" * 30 + "\n", limit=40)
        self.assertTrue(all(len(p) <= 40 for p in ps))
        self.assertEqual("".join(ps), "가" * 30 + "\n" + "나" * 30 + "\n")

    def test_rows_drop_invented_quotes(self):
        conds = [{"condition_type": "ELIGIBILITY", "field": "BUSINESS_AGE", "operator": "LT", "value": 7, "unit": "YEAR",
                  "raw_text": "창업 7년 미만"}, {"field": "X", "raw_text": "원문에 없는 말"}]
        rows = x.to_rows("N1", "대상: 창업 7년 미만 기업", "EXCLUSION", conds, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["field"], rows[0]["condition_type"]), ("BUSINESS_AGE", "ELIGIBILITY"))

    def test_run_resume_and_dedupe(self):
        ans = json.dumps({"conditions": [{"condition_type": "ELIGIBILITY", "field": "BUSINESS_AGE", "raw_text": "7년 미만"}]})
        text = "창업 7년 미만 기업"
        items = [("N1", text, [{"condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}])]
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            c = FakeClient(ans)
            self.assertEqual(x.run(c, items, out_dir=out)["candidates"], 1)
            self.assertEqual(x.run(c, items, out_dir=out)["ran"], 0)  # 같은 원문은 건너뛴다
            self.assertEqual(c.calls, 1)
            text2 = text + " "  # 원문이 바뀌면 다시 뽑고 앞 후보는 지운다
            x.run(c, [("N1", text2, [{"condition_type": "ELIGIBILITY", "start": 0, "end": len(text2)}])], out_dir=out)
            rows = (out / "predictions_after_validation.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 1)
            self.assertEqual(len((out / "done.jsonl").read_text(encoding="utf-8").splitlines()), 1)

    def test_call_errors_not_marked_done_and_stop(self):
        class Boom:
            calls = 0
            def complete(self, text):
                Boom.calls += 1
                raise OSError("down")
        text = "창업 7년 미만 기업"
        items = [(f"N{i}", text, [{"condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}]) for i in range(9)]
        with tempfile.TemporaryDirectory() as d:
            res = x.run(Boom(), items, out_dir=Path(d))
            self.assertEqual(res["stopped_on_failures"], 1)
            self.assertEqual(Boom.calls, 5)
            self.assertFalse((Path(d) / "done.jsonl").exists() and (Path(d) / "done.jsonl").read_text().strip())

    def test_bad_output_counted(self):
        text = "창업 7년 미만 기업"
        items = [("N1", text, [{"condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}])]
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(x.run(FakeClient("모르겠다"), items, out_dir=Path(d))["bad_output"], 1)


if __name__ == "__main__":
    unittest.main()
