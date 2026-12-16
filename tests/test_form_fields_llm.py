"""양식 칸 정리(모델 + 코드 검증) 구조 테스트. kordoc·모델 없이 모양·학습 데이터·평가만 본다(2026-12-16)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.services import form_fields_llm as ffl  # noqa: E402
from api.services.application_draft import FormStore, plan_field  # noqa: E402

FORMS = [ffl.LForm(form=1, title="신청서", doc_type="APPLICATION"), ffl.LForm(form=2, title="계획서", doc_type="BUSINESS_PLAN"),
         ffl.LForm(form=3, title="동의서", doc_type="CONSENT")]
RESOLVED = [
    {"cell": 0, "name": "업체명", "kind": "short", "options": [], "unit": "", "group": "", "section": "", "form": 1, "label": "업  체  명", "fill": "cell", "fixed": False},
    {"cell": -1, "name": "자금구분", "kind": "choice", "options": ["운전", "시설"], "unit": "", "group": "", "section": "", "form": 1, "label": "자금구분", "fill": "tick", "fixed": False},
    {"cell": -1, "name": "기업체 연혁", "kind": "manual", "options": [], "unit": "", "group": "", "section": "", "form": 2, "label": "기업체 연혁", "fill": "manual", "fixed": False},
    {"cell": 7, "name": "기업소개", "kind": "narrative", "options": [], "unit": "", "group": "", "section": "1. 기업소개", "form": 2, "label": "기업소개", "fill": "cell", "fixed": True},
    {"cell": -1, "name": "성명", "kind": "short", "options": [], "unit": "", "group": "", "section": "", "form": 3, "label": "성명", "fill": "manual", "fixed": False},
]


class ShapeTests(unittest.TestCase):
    def test_parts_same_shape_as_rule_extractor(self):
        parts = ffl.to_parts(FORMS, RESOLVED)
        self.assertEqual([(p["part"], p["doc_type"], len(p["fields"])) for p in parts], [(1, "APPLICATION", 2), (2, "BUSINESS_PLAN", 2), (3, "CONSENT", 0)])
        f = parts[0]["fields"][0]
        self.assertEqual((f["id"], f["label"], f["display"], f["fill"]), ("p1-f01", "업  체  명", "업체명", "cell"))  # 채울 때는 kordoc 라벨, 화면은 display
        self.assertEqual(parts[0]["fields"][1]["kind"], "choice")
        self.assertEqual(parts[1]["fields"][0]["kind"], "table")  # 표 열 머리 아래 칸 → 화면의 '직접 채울 곳'

    def test_formstore_reads_it(self):
        row = {"notice_id": "BIZINFO:X", "attachment_id": "ATT:z", "file_name": "a.hwpx", "saved_as": "a.hwpx",
               "parts": ffl.to_parts(FORMS, RESOLVED), "fields_source": "llm"}
        st = FormStore([row])
        r = st.forms_response("BIZINFO:X")
        self.assertEqual([f["document_type"] for f in r["forms"]], ["APPLICATION", "BUSINESS_PLAN"])
        self.assertEqual(r["sign_yourself"], ["동의서"])
        self.assertEqual(plan_field(st.by_id["ATT:z:p1"]["fields"][0], {}, {})["display"], "업체명")

    def test_target_uses_fixed_cells(self):
        t = json.loads(ffl.to_target(FORMS, RESOLVED))
        self.assertEqual([f["cell"] for f in t["fields"]], [0, -1, -1, 7, -1])  # 코드가 다시 맞춘 번호를 정답으로 배운다
        self.assertEqual(t["fields"][4]["kind"], "manual")  # 파일에 못 넣은 짧은 칸은 manual로
        ffl.LOut.model_validate(t)  # 학습 정답이 모델 출력 스키마와 같다


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        raw = {"file": "a.hwpx", "prompt_version": ffl.PROMPT_VERSION, "provider": "openai_default", "truncated": False,
               "user": "[문서]\n...\n\n[후보]\n0 | 업 체 명 |  | 0,1", "target": ffl.to_target(FORMS, RESOLVED), "resolved": RESOLVED}
        (self.tmp / "raw.jsonl").write_text(json.dumps(raw, ensure_ascii=False) + "\n" + json.dumps({**raw, "file": "b.hwpx"}, ensure_ascii=False) + "\n", encoding="utf-8")
        sys.path.insert(0, str(ROOT / "tools"))
        import build_form_fields_llm as tool
        self.tool = tool

    def test_sft_holds_out_test_files(self):
        (self.tmp / "test.txt").write_text("b.hwpx\n", encoding="utf-8")
        ns = type("A", (), {"raw": str(self.tmp / "raw.jsonl"), "test": str(self.tmp / "test.txt"), "out": str(self.tmp / "sft"), "keep_truncated": False})
        self.tool.cmd_sft(ns)
        train = (self.tmp / "sft" / "train.jsonl").read_text(encoding="utf-8").splitlines()
        held = (self.tmp / "sft" / "test_inputs.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual((len(train), len(held)), (1, 1))
        msg = json.loads(train[0])["messages"]
        self.assertEqual([m["role"] for m in msg], ["system", "user", "assistant"])
        self.assertEqual(msg[0]["content"], ffl.SYSTEM)

    def test_eval(self):
        gold = {"file": "a.hwpx", "fields": [{"name": "업체명", "kind": "short"}, {"name": "자금구분", "kind": "choice", "options": ["운전", "시설"]},
                                              {"name": "대표자", "kind": "short"}]}
        (self.tmp / "gold.jsonl").write_text(json.dumps(gold, ensure_ascii=False) + "\n", encoding="utf-8")
        ns = type("A", (), {"gold": str(self.tmp / "gold.jsonl"), "pred": str(self.tmp / "raw.jsonl")})
        self.assertEqual(self.tool.cmd_eval(ns), 0)  # 출력: 정밀도 2/5, 재현율 2/3, 보기 1/1


if __name__ == "__main__":
    unittest.main()
