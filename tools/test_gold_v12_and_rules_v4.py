"""정답 v1.2 만들기·채점 정책 1.2.0·규칙 v4·은 라벨 도구 시험. 네트워크 없이 돈다.

실행: python -m unittest tools.test_gold_v12_and_rules_v4 -v
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_gold_v12 as g12  # noqa: E402
import condition_rules_v3 as r3  # noqa: E402
import condition_rules_v4 as r4  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402
import silver_labels as sl  # noqa: E402


def row(text):
    return {"notice_id": "T:1", "source_system": "BIZINFO", "raw_text": text, "chunk_ids": [], "evidence": []}


def spans(preds, field):
    return [(p["value"], p["raw_text"]) for p in preds if p.get("field") == field]


class GoldV12Tests(unittest.TestCase):
    def test_respan_conventions(self):
        t = "- 공고일 기준 창업 7년 이내 초기 기업"
        s, e, ch = g12.respan(t, 0, len(t), "BUSINESS_AGE")
        self.assertEqual((t[s:e], ch), ("창업 7년 이내", ["S1", "S2", "S3"]))
        t2 = "-「사회적기업 육성법」에 따른 사회적기업"
        s, e, ch = g12.respan(t2, 0, len(t2), "BUSINESS_TYPE")
        self.assertEqual(t2[s:e], "「사회적기업 육성법」에 따른 사회적기업")  # 유형에는 S2·S3을 쓰지 않는다

    def test_meeting_1201_transforms(self):
        """결정 시트 1-1 ①·③, 3-1 ①(사용자 결정 2026-12-01, 팀 검토 전)."""
        t = "- 「사회적기업 육성법」 제2조에 의한 사회적기업(비영리사업자 가능)"
        s, e, ch = g12.respan(t, 0, len(t), "BUSINESS_TYPE")
        self.assertEqual((t[s:e], ch), ("「사회적기업 육성법」 제2조에 의한 사회적기업", ["S1", "S4"]))
        t2 = "제조업(스마트제조, 제조AI 등)"
        self.assertEqual(g12.respan(t2, 0, len(t2), "INDUSTRY")[:2], (0, len(t2)))  # 업종 괄호는 값의 일부라 그대로
        m = g12.build(write=False)
        self.assertEqual((m["changed_conditions_by_transform"]["N4"], m["changed_conditions_by_transform"]["S4"]), (1, 3))
        import region_canon as rc
        self.assertEqual(rc.canon_value("강원도"), rc.canon_value("강원특별자치도"))
        self.assertEqual(rc.canon_value(["경남", "서울특별시"]), [rc.canon_value("경상남도"), rc.canon_value("서울")])
        self.assertEqual(rc.canon_value("도내"), "도내")  # 풀 수 없는 말은 그대로

    def test_built_gold_keeps_ids_and_source(self):
        m = g12.build(write=False)
        self.assertEqual((m["notices"], m["conditions"]), (30, 116))
        old = [json.loads(x) for x in (g12.SRC / "reviewed_condition_gold.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        new, _ = v12.load_gold()
        self.assertEqual([c["gold_condition_id"] for r in old for c in r["gold_conditions"]],
                         [c["gold_condition_id"] for r in new for c in r["gold_conditions"]])
        allowed = set(json.loads(sl.ra.FIELD_MAP.read_text(encoding="utf-8"))["fields"])
        for r in new:
            for c in r["gold_conditions"]:
                ref = c["evidence_reference"]
                self.assertEqual(r["source_text"][ref["start_char"]:ref["end_char"]], c["raw_text"])
                if c["field"]:
                    self.assertIn(c["field"], allowed)
                    self.assertEqual(c["field"], c["category"])

    def test_policy_120_oracle_is_perfect(self):
        gold, _ = v12.load_gold()
        preds = []
        for r in gold:
            for i, c in enumerate(r["gold_conditions"]):
                ref = c["evidence_reference"]
                # N5(1-2 ①)는 이름 바꾸기가 아니라 분류를 바꾼 것이라 예측도 인증으로 내야 맞는다
                old = c.get("field_v11", c["field"]) if "N5" not in c.get("v12_changes", []) else c["field"]
                preds.append({"condition_id": f"P{i}", "notice_id": r["notice_id"], "condition_type": c["condition_type"],
                              "category_id": old if "field_v11" in c else c["category"],
                              "field": old, "operator": c["operator"], "value": c["value"], "unit": c["unit"],
                              "raw_text": c["raw_text"], "source": {"source_field": c["source_field"], "location": dict(ref),
                                                                    "evidence_text": c["raw_text"]}})
        self.assertEqual(v12.score(preds)["f1"], 1.0)  # 옛 필드 이름으로 내도 정책 1.2.0은 같은 목록으로 바꿔 잰다


class SocialEconomyTests(unittest.TestCase):
    """결정 시트 1-2 ①(사용자 결정 2026-12-01, 팀 검토 전): 사회적경제 기업은 인증(CERTIFICATION)."""

    def test_field_rule(self):
        from graphrag.social_economy import social_economy_field as f
        self.assertEqual(f("BUSINESS_TYPE", "사회적기업"), "CERTIFICATION")
        self.assertEqual(f("BUSINESS_TYPE", ["예비마을기업", "마을기업"]), "CERTIFICATION")
        self.assertEqual(f("BUSINESS_TYPE", ["협동조합", "자활기업"]), "CERTIFICATION")  # 섞인 목록도 인증(평가용 20건 표기)
        self.assertEqual(f("BUSINESS_TYPE", ["협동조합", "사회적협동조합"]), "BUSINESS_TYPE")
        self.assertEqual(f("INDUSTRY", "사회적기업"), "INDUSTRY")

    def test_gold_v12_n5(self):
        gold, _ = v12.load_gold()
        n5 = [c for r in gold for c in r["gold_conditions"] if "N5" in c.get("v12_changes", [])]
        self.assertEqual(len(n5), 7)
        self.assertTrue(all(c["field"] == c["category"] == "CERTIFICATION" and c["field_v11"] == "BUSINESS_TYPE" for c in n5))
        coop = [c for r in gold for c in r["gold_conditions"] if c.get("value") == "사회적협동조합"]
        self.assertEqual([c["field"] for c in coop], ["BUSINESS_TYPE"])  # 협동조합은 기업 형태 그대로

    def test_rules_v4_emit_certification(self):
        rw = row("「사회적기업 육성법」에 따른 (예비)사회적기업")
        got = r4.c1_conventions(rw, r3.r2_social(rw, []))
        self.assertEqual([(c["field"], c["value"]) for c in got], [("CERTIFICATION", ["사회적기업", "예비사회적기업"])])


class RulesV4Tests(unittest.TestCase):
    def test_type_list_does_not_cross_lines(self):
        rw = row("중소기업 및 스타트업 등\n창업기업\n· 예비창업자")
        got = spans(r4.r12_type_list(rw, []), "BUSINESS_TYPE")
        self.assertEqual(got, [(["중소기업", "스타트업"], "중소기업 및 스타트업 등")])

    def test_location_residence_age_found(self):
        rw = row("부산 소재 기업, 인천광역시 거주 중인 만 19~39세 청년, 설립 후 7년 미만, 만 40세 이상")
        out = r4.r16_age(rw, r4.r15_found(rw, r4.RULES["R17"](rw, r4.RULES["R14"](rw, []))))
        self.assertEqual(spans(out, "BUSINESS_LOCATION"), [("부산광역시", "부산 소재")])
        self.assertEqual(spans(out, "APPLICANT_ADDRESS"), [("인천광역시", "인천광역시 거주 중인")])
        self.assertEqual(spans(out, "BUSINESS_AGE"), [(7, "설립 후 7년 미만")])
        ages = spans(out, "APPLICANT_AGE")
        self.assertIn(({"lower": {"value": 19, "inclusive": True}, "upper": {"value": 39, "inclusive": True}}, "만 19~39세"), ages)
        self.assertIn((40, "만 40세 이상"), ages)

    def test_yebi_and_field_stopwords(self):
        rw = row("(예비)창업자, 핀테크 분야 사업, 지원 분야 안내")
        self.assertEqual(spans(r4.r13_yebi(rw, []), "BUSINESS_TYPE"), [(["창업자", "예비창업자"], "(예비)창업자")])
        self.assertEqual(spans(r4.r11_field(rw, []), "INDUSTRY"), [("핀테크", "핀테크 분야")])

    def test_c1_outputs_closed_fields_and_convention_spans(self):
        t = "- 대표자 만 39세 이하, 창업 3년 이내 기업"
        rw = row(t)
        a, b = 0, t.index(",")  # 앞 기호까지 넣은 근거 → C1이 기호를 뺀다
        c = t.index("창업")
        base = [r4.v2._make(rw, "REPRESENTATIVE_AGE", 39, "LTE", "YEAR", a, b, category="REPRESENTATIVE_AGE"),
                r4.v2._make(rw, "BUSINESS_AGE", 3, "LTE", "YEAR", c, len(t), category="BUSINESS_AGE")]
        out = r4.c1_conventions(rw, base)
        self.assertEqual([(p["field"], p["category_id"], p["raw_text"]) for p in out],
                         [("APPLICANT_AGE", "APPLICANT_AGE", "대표자 만 39세 이하"), ("BUSINESS_AGE", "BUSINESS_AGE", "창업 3년 이내")])


class SilverLabelTests(unittest.TestCase):
    PK = {"T:1": {"notice_id": "T:1", "source_system": "BIZINFO", "title": "t", "stratum": "x",
                  "source_text": "서울 소재 중소기업, 중소기업 우대"}}

    def test_resolve_offsets_occurrence_and_errors(self):
        spec = {"notices": {"T:1": [["ELIGIBILITY", "BUSINESS_TYPE", "EQ", "중소기업", None, "중소기업", 1],
                                    ["ELIGIBILITY", "NOT_A_FIELD", "EQ", "x", None, "서울"],
                                    ["ELIGIBILITY", "BUSINESS_LOCATION", "EQ", "서울특별시", None, "부산"]]}}
        out, errors = sl.resolve(spec, self.PK)
        self.assertEqual(out["T:1"][0]["evidence_reference"], {"start_char": 12, "end_char": 16})
        self.assertEqual(len(errors), 2)

    def test_judge_and_finalize_with_fake_model(self):
        spec = {"notices": {"T:1": [["ELIGIBILITY", "BUSINESS_TYPE", "EQ", "중소기업", None, "중소기업"],
                                    ["ELIGIBILITY", "QUALITATIVE_QUALIFICATION", None, None, None, "우대"]]}}
        resolved, _ = sl.resolve(spec, self.PK)

        class Fake:
            model = "fake-judge"

            def complete(self, messages):
                assert "서울 소재" in messages[1]["content"]
                return json.dumps({"labels": [{"index": 0, "verdict": "OK"}, {"index": 1, "verdict": "FIX", "fix": {"condition_type": "PREFERENCE"}}],
                                   "missing": [{"field": "BUSINESS_LOCATION", "raw_text": "서울 소재"}]})

        judged = sl.run_judge(Fake(), resolved, self.PK)
        self.assertTrue(judged[0]["ok"])
        adjud = {"T:1": {"fix": {"1": {"condition_type": "PREFERENCE", "raw_text": "중소기업 우대"}},
                         "add": [["ELIGIBILITY", "BUSINESS_LOCATION", "EQ", "서울특별시", None, "서울 소재"]]}}
        rows, stats = sl.finalize(resolved, judged, adjud, self.PK)
        got = [(c["condition_type"], c["field"], c["raw_text"]) for c in rows[0]["gold_conditions"]]
        self.assertIn(("PREFERENCE", "QUALITATIVE_QUALIFICATION", "중소기업 우대"), got)
        self.assertIn(("ELIGIBILITY", "BUSINESS_LOCATION", "서울 소재"), got)
        self.assertEqual(stats["judge_verdicts"], {"OK": 1, "FIX": 1, "DROP": 0})
        self.assertEqual(stats["accepted"], {"fix": 1, "drop": 0, "add": 1})

    def test_key_reader_only_reads_open_api(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("OTHER=x\nOPEN_API='k'\n", encoding="utf-8")
            with mock.patch.dict(sl.os.environ, {}, clear=True):
                self.assertEqual(sl.load_key(p), "k")
        self.assertNotIn("k", repr(sl.OpenAIJudge("secret-key")).replace("OpenAIJudge", ""))


if __name__ == "__main__":
    unittest.main()
