"""정답셋 빈틈 보고 도구 시험. 합성 정답·라벨 폴더로 세는 규칙을 고정하고, git에 있는 정답 v1.1이 있으면 지금 수치를 확인한다.

로컬 전용 라벨(data/goldset/labels)은 git에 없어 여기서 읽지 않는다. 도구는 읽기만 하고 라벨을 만들지 않는다.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools import goldset_gap_report as gap

ROOT = Path(__file__).resolve().parents[1]
FINAL30 = ROOT / "data" / "goldsets" / "conditions" / "v1.1" / "20261126" / "final30"


def cond(cid, field, op="EQ", value="x", ctype="ELIGIBILITY"):
    return {"gold_condition_id": cid, "review_status": "VERIFIED", "condition_type": ctype, "field": field, "category": field,
            "operator": op, "value": value, "unit": "YEAR", "raw_text": cid, "source_field": "f"}


def write_gold(root: Path) -> None:
    d = root / "development"
    d.mkdir(parents=True)
    rows = [
        {"notice_id": "KSTARTUP:1", "reviewer": "r1", "revision_history": [{"reviewer": "r2"}], "whole_notice_conditions_complete": True,
         "gold_conditions": [cond("a", "BUSINESS_AGE", "LT", 3), cond("b", "INDUSTRY", "IN", ["제조업"])], "missed_condition_candidates": []},
        {"notice_id": "BIZINFO:2", "reviewer": "r1", "revision_history": [{"reviewer": "r1"}], "whole_notice_conditions_complete": False,
         "gold_conditions": [cond("c", "INDUSTRY", "IN", ["음식점업"]), cond("p", "INDUSTRY", ctype="PREFERENCE")], "missed_condition_candidates": []},
    ]
    (d / "reviewed_condition_gold.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    old = root / "revision_history" / "old"  # 예전 판은 세지 않는다
    old.mkdir(parents=True)
    (old / "reviewed_condition_gold.jsonl").write_text(json.dumps({**rows[0], "notice_id": "KSTARTUP:999"}) + "\n", encoding="utf-8")


def write_labels(root: Path) -> None:
    def put(person, kind, nid, data):
        p = root / person / kind
        p.mkdir(parents=True, exist_ok=True)
        (p / (nid.replace(":", "_") + ".json")).write_text(json.dumps({"notice_id": nid, **data}, ensure_ascii=False), encoding="utf-8")
    req = {"requirements": [{"conditions": [{"cond_id": "G", "logic": "OR", "children": [
        {"attribute": "region", "value": {"label": "서울"}}, {"attribute": "other", "value": {"label": "기타"}}]},
        {"attribute": "business_age", "value": {"value": 3}}]}]}
    put("p1", "A", "KSTARTUP:1", req)
    put("p2", "A", "KSTARTUP:1", req)
    put("p1", "A", "BIZINFO:3", req)
    put("model_x", "B", "BIZINFO:3", {"reviewer": "model:x", "judgments": []})
    put("p2", "B", "KSTARTUP:1", {"reviewer": "사람", "judgments": []})


class GapReportTest(unittest.TestCase):
    def test_gold_folder_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_gold(root)
            r = gap.gold_report(root)
            self.assertEqual(r["notices"], 2)  # 예전 판(revision_history)의 999는 빠진다
            self.assertEqual(r["notices_by_source"], {"KSTARTUP": 1, "BIZINFO": 1})
            self.assertEqual(r["conditions"], 4)
            self.assertEqual(r["unsupported_by_field"], {"INDUSTRY": 1})  # 업종은 판정 규칙이 없다
            self.assertEqual(r["not_used_by_kind"], {"PREFERENCE:INDUSTRY": 1})
            self.assertEqual(r["notices_single_human_reviewer"], ["BIZINFO:2"])
            self.assertEqual(r["notices_partial_scope"], ["BIZINFO:2"])

    def test_labels_folder_excludes_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_labels(root)
            r = gap.labels_report(root)
            self.assertEqual(r["notices"], 2)
            self.assertEqual(r["human_annotators_per_item"], {"A": {"1": 1, "2": 1}, "B": {"0": 1, "1": 1}})
            self.assertEqual(r["items_single_human"], ["BIZINFO:3 [A]", "KSTARTUP:1 [B]"])
            self.assertEqual(r["items_model_only"], ["BIZINFO:3 [B]"])
            self.assertEqual(r["unsupported_by_attribute"], {"other": 3})  # OR 묶음 안의 조건까지 센다
            self.assertEqual(r["label_conditions"], 9)

    def test_next_to_label_skips_done_and_balances_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_gold(root / "gold")
            csv_path = root / "cand.csv"
            lines = ["notice_id,source,title", "KSTARTUP:1,KSTARTUP,이미 정답", "KSTARTUP:5,KSTARTUP,가", "KSTARTUP:6,KSTARTUP,나",
                     "KSTARTUP:7,KSTARTUP,다", "BIZINFO:8,BIZINFO,라"]
            csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            rep = gap.report([root / "gold", root / "없는폴더"], csv_path, n=2)
            nxt = rep["next_to_label"]
            self.assertEqual(nxt["second_annotator_needed"], ["BIZINFO:2"])
            self.assertEqual(sorted(x["source"] for x in nxt["new_notices"]), ["BIZINFO", "KSTARTUP"])
            self.assertNotIn("KSTARTUP:1", [x["notice_id"] for x in nxt["new_notices"]])
            self.assertEqual(nxt["candidates_unlabeled_by_source"], {"KSTARTUP": 3, "BIZINFO": 1})
            self.assertEqual(len(rep["missing"]), 1)
            # 같은 seed면 같은 후보
            self.assertEqual(gap.report([root / "gold"], csv_path, n=2)["next_to_label"]["new_notices"], nxt["new_notices"])

    @unittest.skipUnless((FINAL30 / "development" / "reviewed_condition_gold.jsonl").exists(), "정답 v1.1 없음")
    def test_current_gold_v11_numbers(self):
        # 2026-12-04 측정: 30건(K-Startup 15, 기업마당 15), 조건 116개 중 53개(45.7%)가 판정 규칙 없음, 업종 7개가 가장 많다
        r = gap.gold_report(FINAL30)
        self.assertEqual(r["notices"], 30)
        self.assertEqual(r["notices_by_source"], {"KSTARTUP": 15, "BIZINFO": 15})
        self.assertEqual(r["conditions"], 116)
        # APPLICANT_TYPE now routes through the existing applicant_type evaluator.
        # Explicit industry aliases (manufacturing and knowledge-based industry)
        # are now evaluable; ambiguous labels remain unsupported.
        self.assertEqual(r["conditions_unsupported"], 49)
        self.assertEqual(r["unsupported_by_field"]["INDUSTRY"], 5)
        self.assertEqual(r["conditions_not_used"], 3)
        self.assertEqual(len(r["notices_single_human_reviewer"]), 30)


if __name__ == "__main__":
    unittest.main()
