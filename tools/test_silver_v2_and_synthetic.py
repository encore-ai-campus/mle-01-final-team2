"""은 라벨 2차 선정(질 점수)·합성 변형·학습 파일 묶기 시험.

실행: python -m unittest tools.test_silver_v2_and_synthetic
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import select_label_expansion as sel  # noqa: E402
import sft_synthetic_variants as syn  # noqa: E402
import silver_labels as sl  # noqa: E402


def gold_row(text, *conds):
    gc = []
    for field, op, value, unit, quote in conds:
        s = text.find(quote)
        gc.append({"condition_type": "ELIGIBILITY", "category": field, "field": field, "operator": op, "value": value,
                   "unit": unit, "raw_text": quote, "evidence_reference": {"start_char": s, "end_char": s + len(quote)}})
    return {"notice_id": "T:1", "source_system": "KSTARTUP", "source_field": "x", "source_text": text, "gold_conditions": gc}


class SelectionTests(unittest.TestCase):
    def test_qual_score_prefers_unruled_fields(self):
        self.assertGreater(sel.qual_score("국세 체납이 없고 사업자등록을 마친 대학생 팀"), sel.qual_score("창업 7년 이내 중소기업"))

    def test_prior_and_long_texts_excluded(self):
        rows = [{"notice_id": f"N{i}", "source_system": "KSTARTUP", "raw_text": f"창업 {i}년 이내 기업 대상 지원 사업 공고 본문입니다 체납 없는 기업" * (30 if i == 3 else 1)}
                for i in range(6)]
        chosen, meta = sel.select(rows, set(), 10, 1, 10, "qual", 200, {"N0"})
        ids = {c["notice_id"] for c in chosen}
        self.assertNotIn("N0", ids)
        self.assertNotIn("N3", ids)
        self.assertEqual(meta["excluded"].get("앞선 추가 라벨과 같음"), 1)


class SyntheticTests(unittest.TestCase):
    def test_number_swap_moves_value_and_quote(self):
        r = gold_row("○ 창업 7년 이내 기업, 서울 소재", ("BUSINESS_AGE", "LTE", 7, "YEAR", "창업 7년 이내"),
                     ("BUSINESS_LOCATION", "EQ", "서울특별시", None, "서울 소재"))
        new, ch = syn.num_variant(r, 1)
        c = new["gold_conditions"][0]
        self.assertEqual(ch["kind"], "NUM")
        self.assertNotEqual(c["value"], 7)
        self.assertEqual(c["raw_text"], f"창업 {c['value']}년 이내")
        loc = new["gold_conditions"][1]["evidence_reference"]
        self.assertEqual(new["source_text"][loc["start_char"]:loc["end_char"]], "서울 소재")

    def test_region_swap_same_kind(self):
        r = gold_row("경남 도내에 소재하고 있는 기업", ("BUSINESS_LOCATION", "EQ", "경상남도", None, "경남 도내에 소재하고 있는"))
        new, ch = syn.reg_variant(r, 1)
        self.assertTrue(ch["to"].endswith("도"))  # 도는 도로
        self.assertEqual(new["gold_conditions"][0]["value"], ch["to"])
        self.assertIn(ch["surface"][1], new["source_text"])

    def test_youth_range_stays_youth(self):
        r = gold_row("만 19~39세 이하의 청년", ("APPLICANT_AGE", "BETWEEN",
                     {"lower": {"value": 19, "inclusive": True}, "upper": {"value": 39, "inclusive": True}}, "YEAR", "만 19~39세 이하의 청년"))
        new, _ = syn.num_variant(r, 3)
        v = new["gold_conditions"][0]["value"]
        self.assertIn((v["lower"]["value"], v["upper"]["value"]), syn.YOUTH_RANGES)

    def test_built_variants_only_from_train_and_parse(self):
        rows, info = syn.build()
        test = set(json.loads((ROOT / "data/sft/conditions_v2/manifest.json").read_text(encoding="utf-8"))["split"]["test"])
        self.assertGreater(info["made"], 0)
        for e in rows:
            self.assertNotIn(e["metadata"]["synthetic_of"], test)
            for c in json.loads(e["messages"][2]["content"])["conditions"]:
                self.assertIn(c["raw_text"], e["messages"][1]["content"])


class WriteSftTests(unittest.TestCase):
    def test_default_file_unchanged_and_extra_appended(self):
        before = (ROOT / "data/sft/conditions_v2/train_plus_silver.jsonl").read_bytes().replace(b"\r\n", b"\n")
        tmp = Path(tempfile.mkdtemp())
        for f in ("train_all.jsonl", "test.jsonl"):
            (tmp / f).write_bytes((ROOT / "data/sft/conditions_v2" / f).read_bytes())
        sl.write_sft(tmp)
        generated = (tmp / "train_plus_silver.jsonl").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(generated, before)
        extra = tmp / "x.jsonl"
        extra.write_text((ROOT / "data/sft/conditions_v2/test.jsonl").read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
        sl.write_sft(tmp, [sl.DIR], "t2", [extra])  # 시험 원문은 붙지 않는다
        self.assertEqual(len((tmp / "t2.jsonl").read_text(encoding="utf-8").splitlines()), 48)


if __name__ == "__main__":
    unittest.main()
