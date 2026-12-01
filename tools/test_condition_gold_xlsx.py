"""조건 정답 검수 엑셀 → JSONL 변환(tools/condition_gold_xlsx.py) 시험. 원본 패킷은 임시 폴더로 복사해서 쓴다."""
import shutil
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from tools.condition_gold_xlsx import SheetError, merge, parse_logic
from tools.ingest_condition_gold_reviews import make_id, read_jsonl

ROOT = Path(__file__).resolve().parents[1]
PACKET = ROOT / "data/goldsets/conditions/v1/20261126_balanced/evaluation"

N_KEYS = ["notice_id", "source_system", "source_text", "(자동)", "(자동)", "adjudication_status", "gold_logic_roots",
          "(논리 상태)", "unresolved_relations.reason", "reviewer", "reviewed_at", "review_comment"]
C_KEYS = ["notice_id", "(C1, C2…)", "(참고)", "raw_text", "(자동)", "evidence.start_char", "evidence.end_char",
          "condition_type", "category", "field", "applicability_scope", "operator", "value", "value_type", "unit",
          "reference_date", "reference_date_type", "decision_possible", "review_status", "review_comment"]
E_KEYS = ["notice_id", "(예외/우대)", "raw_text", "(자동)", "evidence.start_char", "evidence.end_char",
          "applies_to / applies_when", "linkage_status", "benefit_type", "value", "unit", "review_status", "review_comment"]


def sheet(wb, name, keys, rows):
    ws = wb.create_sheet(name)
    for i, k in enumerate(keys, start=1):
        ws.cell(1, i, k)
        ws.cell(2, i, k)
    for r, row in enumerate(rows, start=3):
        for k, v in row.items():
            ws.cell(r, keys.index(k) + 1, v)


class LogicParseTest(unittest.TestCase):
    def test_precedence_and_flatten(self):
        (root,) = parse_logic("C1 AND C2 AND (C3 OR C4)")
        self.assertEqual(root["op"], "AND")
        self.assertEqual([c.get("ref") for c in root["children"][:2]], ["C1", "C2"])
        self.assertEqual(root["children"][2]["op"], "OR")
        (root,) = parse_logic("c1 or c2 and c3")  # 대소문자 무관, AND가 먼저
        self.assertEqual(root["op"], "OR")
        self.assertEqual(root["children"][1]["op"], "AND")
        (root,) = parse_logic("NOT C1")
        self.assertEqual(root, {"op": "NOT", "children": [{"ref": "C1"}]})
        self.assertEqual(len(parse_logic("C1 AND C2; C3")), 2)

    def test_errors(self):
        for bad in ("C1 AND", "(C1 OR C2", "C1 C2", "C1 & C2"):
            with self.assertRaises(SheetError, msg=bad):
                parse_logic(bad)


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "evaluation").mkdir()
        for f in ("condition_review.jsonl", "logic_review.jsonl"):
            shutil.copy(PACKET / f, self.tmp / "evaluation" / f)
        self.rows = read_jsonl(PACKET / "condition_review.jsonl")
        self.a = next(r for r in self.rows if r["source_text"] == "창녕군 소재 지방세 체납이 없는 중소기업")
        self.b = next(r for r in self.rows if r["notice_id"] == "KSTARTUP:179309")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def workbook(self, conds, notices, extras=()):
        wb = Workbook()
        wb.remove(wb.active)
        sheet(wb, "공고(20)", N_KEYS, notices)
        sheet(wb, "조건", C_KEYS, conds)
        sheet(wb, "예외·우대", E_KEYS, list(extras))
        path = self.tmp / "review.xlsx"
        wb.save(path)
        return path

    def base(self):
        a, b = self.a["notice_id"], self.b["notice_id"]
        conds = [
            {"notice_id": a, "(C1, C2…)": "C1", "raw_text": "창녕군 소재", "condition_type": "ELIGIBILITY",
             "category": "BUSINESS_LOCATION", "operator": "EQ", "value": "경상남도 창녕군", "value_type": "STRING",
             "decision_possible": "TRUE", "review_status": "VERIFIED"},
            {"notice_id": a, "(C1, C2…)": "C2", "raw_text": "지방세 체납이 없는", "condition_type": "ELIGIBILITY",
             "category": "TAX_DEBT", "operator": "NOT_EXISTS", "value": "지방세 체납", "value_type": "STRING",
             "decision_possible": True, "review_status": "VERIFIED"},
            {"notice_id": a, "(C1, C2…)": "C3", "raw_text": "목적 문구", "condition_type": "ELIGIBILITY",
             "review_status": "REJECTED"},  # 원문에 없어도 REJECTED는 건너뛴다
            {"notice_id": b, "(C1, C2…)": "C1", "raw_text": "예비창업자", "condition_type": "ELIGIBILITY",
             "category": "APPLICANT_TYPE", "operator": "EQ", "value": "예비창업자", "value_type": "STRING",
             "decision_possible": "TRUE", "review_status": "VERIFIED"},
            {"notice_id": b, "(C1, C2…)": "C2", "raw_text": "창업 7년 이내", "condition_type": "ELIGIBILITY",
             "category": "BUSINESS_AGE", "operator": "LTE", "value": 7, "value_type": "NUMBER", "unit": "YEAR",
             "decision_possible": "TRUE", "review_status": "VERIFIED"},
        ]
        notices = [
            {"notice_id": a, "adjudication_status": "REVIEWED_COMPLETE", "gold_logic_roots": "C1 AND C2",
             "(논리 상태)": "확정", "reviewer": "검수자", "reviewed_at": "2026-12-01", "review_comment": "시험"},
            {"notice_id": b, "adjudication_status": "REVIEWED_COMPLETE", "gold_logic_roots": "C1 OR C2",
             "(논리 상태)": "미확정", "unresolved_relations.reason": "시험 사유", "reviewer": "검수자", "reviewed_at": "2026-12-01"},
        ]
        extras = [{"notice_id": b, "(예외/우대)": "예외", "raw_text": "10년 이내 기업", "applies_to / applies_when": "C2",
                   "review_status": "VERIFIED"}]
        return conds, notices, extras

    def test_merge_validates_without_writing(self):
        before = (self.tmp / "evaluation" / "condition_review.jsonl").read_bytes()
        result = merge(self.workbook(*self.base()), self.tmp, "evaluation")
        self.assertFalse(result["written"])
        self.assertEqual(result["validation"]["reviewed_condition_records"], 2)
        self.assertEqual(result["stats"]["gold_conditions"], 4)
        self.assertEqual(result["stats"]["rejected_conditions"], 1)
        self.assertEqual(result["stats"]["unresolved_relations"], 1)
        self.assertEqual(result["stats"]["exceptions"], 1)
        self.assertEqual((self.tmp / "evaluation" / "condition_review.jsonl").read_bytes(), before)

    def test_write_produces_deterministic_ids_and_values(self):
        merge(self.workbook(*self.base()), self.tmp, "evaluation", write=True)
        rows = {r["notice_id"]: r for r in read_jsonl(self.tmp / "evaluation" / "condition_review.jsonl")}
        logic = {r["notice_id"]: r for r in read_jsonl(self.tmp / "evaluation" / "logic_review.jsonl")}
        a = rows[self.a["notice_id"]]
        c1 = a["gold_conditions"][0]
        self.assertEqual(c1["evidence_reference"], {"start_char": 0, "end_char": 6})
        self.assertEqual(c1["gold_condition_id"], make_id(a["notice_id"], "ELIGIBILITY", 0, 6, "창녕군 소재"))
        self.assertTrue(a["gold_conditions"][1]["decision_possible"])
        self.assertEqual(a["review_status"], "VERIFIED")
        self.assertTrue(a["reviewed_at"].startswith("2026-12-01T00:00:00"))
        self.assertEqual(a["revision_history"][-1]["revised_by"], "검수자")
        b = rows[self.b["notice_id"]]
        self.assertEqual(b["gold_conditions"][1]["value"], 7)
        root = logic[self.b["notice_id"]]["gold_logic_roots"][0]
        self.assertEqual((root["operator"], root["review_status"]), ("OR", "NEEDS_REVIEW"))
        self.assertEqual(logic[self.b["notice_id"]]["gold_exceptions"][0]["linkage_status"], "LINKED")
        untouched = [r for nid, r in rows.items() if nid not in (self.a["notice_id"], self.b["notice_id"])]
        self.assertTrue(all(r["review_status"] == "UNREVIEWED" and r["adjudication_status"] == "PENDING" for r in untouched))

    def test_write_updates_csv_and_reruns_without_duplicate_history(self):
        import csv
        import json

        path = self.workbook(*self.base())
        merge(path, self.tmp, "evaluation", write=True)
        merge(path, self.tmp, "evaluation", write=True)  # 같은 엑셀로 한 번 더
        rows = {r["notice_id"]: r for r in read_jsonl(self.tmp / "evaluation" / "condition_review.jsonl")}
        same_file = [h for h in rows[self.a["notice_id"]]["revision_history"]
                     if h.get("action") == "XLSX_MERGE" and h.get("source_file") == path.name]
        self.assertEqual(len(same_file), 1)
        with (self.tmp / "evaluation" / "condition_review.csv").open(encoding="utf-8-sig", newline="") as f:
            csv_rows = {r["notice_id"]: r for r in csv.DictReader(f)}
        self.assertEqual(len(csv_rows), len(rows))
        self.assertEqual(csv_rows[self.a["notice_id"]]["review_status"], "VERIFIED")
        self.assertEqual(json.loads(csv_rows[self.a["notice_id"]]["gold_conditions"]), rows[self.a["notice_id"]]["gold_conditions"])
        with (self.tmp / "evaluation" / "logic_review.csv").open(encoding="utf-8-sig", newline="") as f:
            self.assertIn("gold_logic_roots", next(csv.DictReader(f)))

    def test_rejects_bad_input(self):
        conds, notices, extras = self.base()
        conds[0]["raw_text"] = "원문에 없는 문구"
        with self.assertRaisesRegex(SheetError, "원문에 없습니다"):
            merge(self.workbook(conds, notices, extras), self.tmp, "evaluation")
        conds, notices, extras = self.base()
        notices[0]["adjudication_status"] = "CONFIRMED_NONE_IN_PROVIDED_TEXT"
        with self.assertRaisesRegex(SheetError, "CONFIRMED_NONE"):
            merge(self.workbook(conds, notices, extras), self.tmp, "evaluation")
        conds, notices, extras = self.base()
        notices[0]["gold_logic_roots"] = "C1 AND C9"
        with self.assertRaisesRegex(SheetError, "C9"):
            merge(self.workbook(conds, notices, extras), self.tmp, "evaluation")
        conds, notices, extras = self.base()
        notices[0]["reviewer"] = None
        with self.assertRaisesRegex(SheetError, "검수자"):
            merge(self.workbook(conds, notices, extras), self.tmp, "evaluation")


if __name__ == "__main__":
    unittest.main()
