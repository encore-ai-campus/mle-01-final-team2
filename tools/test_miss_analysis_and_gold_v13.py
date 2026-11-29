"""규칙 v4 놓친 조건 분석과 정답 v1.3 초안 시험. 네트워크 없이 돈다.

실행: python -m unittest tools.test_miss_analysis_and_gold_v13 -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_gold_v13 as g13  # noqa: E402
import condition_miss_analysis_v4 as ma  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402


class BucketTests(unittest.TestCase):
    def test_buckets(self):
        q = {"field": "QUALITATIVE_QUALIFICATION", "operator": None, "value": None, "raw_text": "시장의 실제 수요를 증명하고"}
        s = {"field": "BUSINESS_AGE", "operator": "LT", "value": 2, "raw_text": "2년 미만"}
        loc = {"field": "BUSINESS_LOCATION", "operator": "EQ", "value": "경기도", "raw_text": "도내"}
        self.assertEqual(ma.bucket("NOT_FOUND", q, "X:1"), "QUALITATIVE")
        self.assertEqual(ma.bucket("NOT_FOUND", s, "X:1"), "STRUCTURED")
        self.assertEqual(ma.bucket("FIELD_ELSEWHERE", loc, "X:1"), "STRUCTURED")
        self.assertEqual(ma.bucket("evidence", s, "X:1"), "NEAR")
        d = {"field": "BUSINESS_LOCATION", "operator": "EQ", "value": "x", "raw_text": "보유한 기업"}
        self.assertEqual(ma.bucket("NOT_FOUND", d, "BIZINFO:PBLN_000000000126490"), "LABEL_DOUBT")

    def test_patterns_match_their_examples(self):
        import re
        cases = {"AGE_STAR": "창업 후 7년* 이내", "AGE_GAESI": "사업 개시일로부터 7년이 지나지 아니한", "SIDO_E": "서울에 소재(본사 기준)한",
                 "DUP_EXCL": "창업지원시설에 중복입주 불가", "APPLICANT_LIST": "대학생 및 대학원생", "LAB": "기업부설연구소 인정서"}
        for k, text in cases.items():
            self.assertRegex(text, re.compile(ma.PATTERNS[k][1]), k)
        self.assertIsNone(re.search(ma.PATTERNS["APPLICANT_LIST"][1], "대학생\n및 대학원생"))

    def test_pattern_counts_skip_spans_v4_already_covers(self):
        rows = [{"notice_id": "T:1", "source_system": "BIZINFO", "raw_text": "부산 소재 기업, 서울에 소재한 기업", "chunk_ids": []},  # v3가 '서울'을 낸다
                {"notice_id": "T:2", "source_system": "BIZINFO", "raw_text": "부산에 사업장을 둔 기업", "chunk_ids": []}]
        got = ma.pattern_counts(rows)
        self.assertEqual(got["SIDO_E"], {"pool_notices": 2, "uncovered_by_v4": 1})
        self.assertEqual(got["LAB"], {"pool_notices": 0, "uncovered_by_v4": 0})


class GoldV13Tests(unittest.TestCase):
    def test_v13_keeps_v12_conditions_and_adds_only_metadata(self):
        m = g13.build(write=False)
        self.assertEqual((m["notices"], m["conditions"], len(m["alternate_evidence"]), len(m["review_notes"])), (30, 116, 2, 6))
        old, _ = v12.load_gold()
        new = v12.ev.read_jsonl(g13.OUT / "reviewed_condition_gold.jsonl")
        keys = ("gold_condition_id", "condition_type", "field", "operator", "value", "unit", "raw_text", "evidence_reference")
        self.assertEqual([[{k: c[k] for k in keys} for c in r["gold_conditions"]] for r in old],
                         [[{k: c[k] for k in keys} for c in r["gold_conditions"]] for r in new])
        for r in new:
            for c in r["gold_conditions"]:
                for a in c.get("alternate_evidence", []):
                    ref = a["evidence_reference"]
                    self.assertEqual(r["source_text"][ref["start_char"]:ref["end_char"]], a["raw_text"])

    def test_use_alternates_moves_span_to_primary(self):
        new = v12.ev.read_jsonl(g13.OUT / "reviewed_condition_gold.jsonl")
        r = next(r for r in new if r["notice_id"] == "KSTARTUP:177447")
        c = next(c for c in r["gold_conditions"] if c.get("alternate_evidence") and c["field"] == "APPLICANT_ADDRESS")
        a = c["alternate_evidence"][0]["evidence_reference"]
        p = {"notice_id": r["notice_id"], "field": c["field"], "raw_text": "서울시 거주",
             "source": {"source_field": "raw_text", "location": dict(a), "evidence_text": "서울시 거주"}}
        moved = g13.use_alternates([p])[0]
        self.assertEqual((moved["source"]["location"]["start_char"], moved["source"]["location"]["end_char"]),
                         (c["evidence_reference"]["start_char"], c["evidence_reference"]["end_char"]))
        other = dict(p, field="APPLICANT_AGE")
        self.assertEqual(g13.use_alternates([other])[0]["source"]["location"], a)  # 필드가 다르면 그대로


if __name__ == "__main__":
    unittest.main()
