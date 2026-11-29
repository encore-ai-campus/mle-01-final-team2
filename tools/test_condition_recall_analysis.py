"""재현율 분석 도구(tools/condition_recall_analysis.py) 시험. 가짜 정답·예측만 쓴다.

실행: python -m unittest tools.test_condition_recall_analysis -v
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_recall_analysis as ra  # noqa: E402

TEXT = "서울 소재 중소기업, 업력 7년 이내, 19세 이상 39세 이하"


def gold_cond(gid, field, value, s, e, op="EQ", unit=None):
    return {"gold_condition_id": gid, "condition_type": "ELIGIBILITY", "category": field, "field": field, "operator": op,
            "value": value, "unit": unit, "source_field": "raw_text", "raw_text": TEXT[s:e],
            "evidence_reference": {"start_char": s, "end_char": e}}


def pred(pid, field, value, s, e, op="EQ", unit=None):
    return {"condition_id": pid, "notice_id": "T:1", "condition_type": "ELIGIBILITY", "category_id": field, "field": field,
            "operator": op, "value": value, "unit": unit, "raw_text": TEXT[s:e],
            "source": {"source_field": "raw_text", "location": {"start_char": s, "end_char": e}, "evidence_text": TEXT[s:e]}}


GOLD = [{"notice_id": "T:1", "source_system": "BIZINFO", "gold_conditions": [
    gold_cond("G1", "BUSINESS_LOCATION", "서울특별시", 0, 5),
    gold_cond("G2", "BUSINESS_TYPE", "중소기업", 6, 10),
    gold_cond("G3", "BUSINESS_AGE", 7, 12, 20, op="LTE", unit="YEAR"),
    gold_cond("G4", "REPRESENTATIVE_AGE", [19, 39], 22, 35, op="BETWEEN", unit="YEAR"),
]}]
LOGIC = [{"notice_id": "T:1", "gold_logic_roots": []}]


class RecallAnalysisTests(unittest.TestCase):
    def test_n1_range_shape(self):
        self.assertEqual(ra.n1_range([19, 39]), {"lower": {"value": 19, "inclusive": True}, "upper": {"value": 39, "inclusive": True}})
        self.assertEqual(ra.n1_range("x"), "x")

    def test_field_map_covers_aliases_and_default(self):
        fm = ra.field_map()
        self.assertEqual(fm["REPRESENTATIVE_AGE"], "APPLICANT_AGE")
        self.assertEqual(fm["BUSINESS_TYPE"], "BUSINESS_TYPE")
        self.assertEqual(fm["__default__"], "QUALITATIVE_QUALIFICATION")

    def test_field_map_targets_are_closed_list(self):
        m = json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))
        sources = [s for spec in m["fields"].values() for s in spec["aliases"]]
        self.assertEqual(len(sources), len(set(sources)), "별칭이 두 묶음에 들어가면 안 된다")
        self.assertIn(m["default"], m["fields"])

    def test_causes_and_normalisation(self):
        preds = [pred("P1", "BUSINESS_LOCATION", "서울특별시", 0, 5),     # EXACT
                 pred("P2", "BUSINESS_TYPE", "중소기업", 3, 10),          # 근거만 다름
                 pred("P3", "APPLICANT_AGE", {"lower": {"value": 19, "inclusive": True},
                                               "upper": {"value": 39, "inclusive": True}}, 22, 35, op="BETWEEN", unit="YEAR")]
        base = ra.causes(GOLD, LOGIC, preds, rare={"REPRESENTATIVE_AGE"})
        self.assertEqual(base["gold_conditions"], 4)
        self.assertEqual(base["causes"]["EXACT"], 1)
        self.assertEqual(base["causes"]["EVIDENCE_ONLY"], 1)
        self.assertEqual(base["causes"]["NOT_FOUND"] + base["causes"]["TYPE_OR_FIELD"] + base["causes"]["FIELD_ELSEWHERE"], 2)
        self.assertEqual(ra.relaxed(base)["tp"], 2)
        g, p = ra.normalize(GOLD, preds, n1=True, n3=True)  # 범위 모양·필드 묶음을 맞추면 나이 조건도 맞는다
        self.assertEqual(ra.causes(g, LOGIC, p, rare=set())["causes"]["EXACT"], 2)
        self.assertEqual(GOLD[0]["gold_conditions"][3]["field"], "REPRESENTATIVE_AGE", "정답 원본은 바뀌지 않는다")


if __name__ == "__main__":
    unittest.main()
