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

    def test_span_hint_and_backfill(self):
        text = "대상: 대구 소재 기업\n제외: 대구 소재 기업 중 휴업"
        segs = [{"condition_type": "ELIGIBILITY", "start": 0, "end": 12}, {"condition_type": "EXCLUSION", "start": 12, "end": len(text)}]
        spans = x.piece_spans(text, segs)
        self.assertEqual([at for _, _, at in spans], [0, 12])
        rows = x.to_rows("N1", spans[1][1], "EXCLUSION", [{"field": "X", "raw_text": "대구 소재 기업"}], 0, spans[1][2])
        self.assertEqual(rows[0]["source"]["span"], [12, len(text)])
        from tools import requirement_review_queue as Q
        out, unanchored = Q.proposal_prefill("N1", text, rows)
        self.assertEqual((unanchored, out[0]["evidence_reference"]["start_char"]), (0, text.index("대구", 12)))
        with tempfile.TemporaryDirectory() as d:  # 위치 없이 뽑힌 앞선 후보는 조각 순서로 채운다
            pred = Path(d) / "p.jsonl"
            old = [{"notice_id": "N1", "condition_type": c, "raw_text": "대구 소재 기업", "source": {"evidence_text": "대구 소재 기업"}}
                   for c in ("ELIGIBILITY", "EXCLUSION")]
            pred.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in old), encoding="utf-8")
            self.assertEqual(x.backfill_spans([("N1", text, segs)], pred)["filled"], 2)
            got = [json.loads(line)["source"]["span"] for line in pred.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(got, [[0, 12], [12, len(text)]])

    def test_order_rule_for_repeated_quote(self):
        from tools import requirement_review_queue as Q
        text = "청년농업인: 50세 미만 / 청년농업인 법인: 대표 50세 미만"
        piece = [0, len(text)]
        rows = [{"condition_id": f"C{i}", "raw_text": q, "source": {"evidence_text": q, "span": piece}}
                for i, q in enumerate(["청년농업인", "50세 미만", "청년농업인", "50세 미만"])]
        out, unanchored = Q.proposal_prefill("N1", text, rows)
        self.assertEqual(unanchored, 0)
        starts = [c["evidence_reference"]["start_char"] for c in out]
        self.assertEqual(starts, [0, 7, text.index("청년농업인", 1), text.rindex("50세 미만")])
        self.assertEqual({c["anchor_method"] for c in out}, {"order"})
        out, unanchored = Q.proposal_prefill("N1", text, [{"raw_text": "청년농업인"}])  # 조각 범위가 없으면 고르지 않는다
        self.assertEqual((unanchored, out[0]["evidence_reference"]), (1, None))

    def test_bad_output_counted(self):
        text = "창업 7년 미만 기업"
        items = [("N1", text, [{"condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}])]
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(x.run(FakeClient("모르겠다"), items, out_dir=Path(d))["bad_output"], 1)


if __name__ == "__main__":
    unittest.main()


class ParseSalvageTest(unittest.TestCase):
    def test_truncated_output_keeps_complete_conditions(self):
        out = ('{"conditions": [{"condition_type": "EXCLUSION", "value": "무도장 운영업", "raw_text": "무도장 운영업"}, '
               '{"condition_type": "EXCLUSION", "value": "도박장", "raw_text": "도박장"}, {"condition_type": "EXCLU')
        got = x.parse_output(out)
        self.assertEqual([c["raw_text"] for c in got], ["무도장 운영업", "도박장"])

    def test_one_broken_object_is_skipped(self):
        out = ('{"conditions": [{"raw_text": "가"}, {"raw_text": "안에 "따옴표" 있음"}, {"raw_text": "다"}]}')
        self.assertEqual([c["raw_text"] for c in x.parse_output(out)], ["가", "다"])

    def test_runaway_list_value_dropped(self):
        codes = [str(47000 + i) for i in range(200)]
        out = json.dumps({"conditions": [{"raw_text": "도소매업", "value": codes}, {"raw_text": "서울", "value": "서울"}]})
        self.assertEqual([c["raw_text"] for c in x.parse_output(out)], ["서울"])

    def test_no_conditions_still_none(self):
        self.assertIsNone(x.parse_output("모르겠다"))
        self.assertIsNone(x.parse_output('{"answer": 1}'))
