"""개체(지역) 정규화 정확도와 업력·나이 선택값 해석의 회귀 하한.

사례는 tests/fixtures/의 손으로 확인한 표(저장소 지역 자료만 근거)이고, 해석기는 실제 코드(label_eval.resolve_region,
RegionGraph.resolve_abbr·find_by_name, normalize_values)다. 2026-12-04에 잰 값을 하한으로 둔다. 나아지면 하한을 올린다.
지역 자료(data/사전/지역_코드표.csv, data/ref/region_groups.json)는 git에 있어 CI에서도 돈다.
"""
from __future__ import annotations

import json
import unittest

from tools import eval_region_normalization as ev
from tools.graphrag import label_eval


class FixtureIntegrityTest(unittest.TestCase):
    """기대값 자체가 지역 자료와 맞는지(해석기와 무관하게) 확인한다."""

    def test_expected_codes_exist_in_region_data(self):
        g = label_eval.rg()
        data = json.loads(ev.REGION_CASES.read_text(encoding="utf-8"))
        for c in data["cases"]:
            self.assertIn(c["expected"], ("code", "ambiguous", "unresolved"), c)
            self.assertTrue(c.get("basis"), c)
            if c["expected"] == "code":
                self.assertIn(c["code"], g.nodes, c)
                self.assertNotIn(c["code"], g.retired, c)
            if c["expected"] == "ambiguous":
                self.assertGreaterEqual(len(c["candidates"]), 2, c)
                for rid in c["candidates"]:
                    self.assertIn(rid, g.nodes, c)

    def test_same_name_candidates_match_region_table(self):
        g = label_eval.rg()
        for name in ("중구", "동구", "고성군", "강서구", "남구", "서구"):
            case = next(c for c in json.loads(ev.REGION_CASES.read_text(encoding="utf-8"))["cases"] if c["surface"] == name)
            self.assertEqual(sorted(case["candidates"]), sorted(g.find_by_name(name)), name)

    def test_incheon_junggu_is_retired_and_split(self):
        g = label_eval.rg()
        self.assertEqual(g.successors["REGION:2811000000"], ["REGION:2812500000", "REGION:2815500000"])


class RegionNormalizationFloorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = ev.evaluate_regions()

    def test_main_resolver_floor(self):
        r = self.rep["resolvers"]["label_eval.resolve_region"]
        self.assertEqual(r["cases"], 56)
        self.assertGreaterEqual(r["precision"], 1.0)
        self.assertGreaterEqual(r["recall"], 1.0)
        self.assertGreaterEqual(r["ambiguity_abstain"], 1.0)
        self.assertGreaterEqual(r["unresolved_abstain"], 1.0)

    def test_gwangju_si_needs_parent(self):
        # '광주시'만으로는 경기도 광주시인지 통합 전 광주광역시인지 모른다
        self.assertEqual(self.rep["resolvers"]["label_eval.resolve_region"]["wrong"], [])
        self.assertEqual(label_eval.resolve_region("광주시"), (None, True))
        self.assertEqual(label_eval.resolve_region("경기도 광주시"), ("REGION:4161000000", False))
        self.assertEqual(label_eval.resolve_region("광주광역시"), ("REGION_GROUP:GWANGJU_OLD", False))
        self.assertEqual(label_eval.resolve_region("제주시"), ("REGION:5011000000", False))

    def test_old_full_names(self):
        for full, short in (("전라남도", "전남"), ("전라북도", "전북"), ("전라남도 순천시", "전남 순천시"), ("전라북도 군산시", "전북 군산시")):
            self.assertEqual(label_eval.resolve_region(full), label_eval.resolve_region(short), full)
            self.assertFalse(label_eval.resolve_region(full)[1], full)
        self.assertEqual(label_eval.resolve_region("전라도"), (None, True))  # 남도인지 북도인지 모른다

    def test_same_name_sigungu_never_forced_without_parent(self):
        for s in ("중구", "동구", "고성군", "남구", "서구", "강서구", "고성"):
            self.assertEqual(label_eval.resolve_region(s), (None, True), s)

    def test_parent_disambiguates_same_name(self):
        self.assertEqual(label_eval.resolve_region("강원 고성군"), ("REGION:5182000000", False))
        self.assertEqual(label_eval.resolve_region("경남 고성군"), ("REGION:4882000000", False))
        self.assertEqual(label_eval.resolve_region("서울 해운대구"), (None, True))

    def test_abbreviation_resolver_floor(self):
        a = self.rep["abbr_only"]
        self.assertEqual((a["precision"], a["recall"]), (1.0, 1.0))
        r = self.rep["resolvers"]["RegionGraph.resolve_abbr"]
        self.assertEqual(r["precision"], 1.0)  # 약칭 사전은 정식 이름을 받지 않지만 틀린 코드를 내지도 않는다

    def test_find_by_name_floor(self):
        r = self.rep["resolvers"]["RegionGraph.find_by_name"]
        self.assertGreaterEqual(r["precision"], 0.9286)
        self.assertGreaterEqual(r["ambiguity_abstain"], 0.875)

    def test_ambiguity_census(self):
        c = self.rep["census"]
        # 2026-12-04: 지역 이름 267개 중 7개(남구·동구·북구·중구 각 5곳, 서구 4곳, 강서구·고성군 각 2곳)가 코드 28개에 대응
        self.assertEqual(c["ambiguous_names"], 7)
        self.assertEqual(c["nodes_under_ambiguous_names"], 28)
        self.assertEqual(set(c["ambiguous_names_list"]), {"남구", "동구", "북구", "중구", "서구", "강서구", "고성군"})
        self.assertIn("광주시(REGION:4161000000)", c["sigungu_base_equals_abbreviation"])


class ValueParsingTest(unittest.TestCase):
    def test_business_and_founder_age_cases(self):
        rep = ev.evaluate_values()
        self.assertEqual(rep["business_age"]["accuracy"], 1.0, rep["business_age"]["wrong"])
        self.assertEqual(rep["founder_age"]["accuracy"], 1.0, rep["founder_age"]["wrong"])
        self.assertEqual(rep["business_age"]["cases"], 10)
        self.assertEqual(rep["founder_age"]["cases"], 8)


if __name__ == "__main__":
    unittest.main()


class AmbiguityCasesV2Test(unittest.TestCase):
    """모호·예외 지역명(강사 피드백 ④, 2026-12-13). 기대값은 지역 자료만 근거. 2026-12-13 값을 하한으로 둔다."""

    CASES = ev.ROOT / "tests" / "fixtures" / "region_ambiguity_cases_v2.json"

    def test_fixture_integrity(self):
        g = label_eval.rg()
        for c in json.loads(self.CASES.read_text(encoding="utf-8"))["cases"]:
            self.assertIn(c["expected"], ("code", "ambiguous", "unresolved"), c)
            self.assertTrue(c.get("basis"), c)
            if c["expected"] == "code":
                self.assertIn(c["code"], g.nodes, c)
                self.assertNotIn(c["code"], g.retired, c)
            if c["expected"] == "ambiguous":
                self.assertGreaterEqual(len(c["candidates"]), 2, c)

    def test_resolver_never_commits_wrongly(self):
        res = ev.evaluate_regions(self.CASES)["resolvers"]["label_eval.resolve_region"]
        self.assertEqual(res["precision"], 1.0)
        self.assertEqual(res["ambiguity_abstain"], 1.0)
        self.assertEqual(res["unresolved_abstain"], 1.0)
        self.assertGreaterEqual(res["recall"], 0.88)  # 못 푸는 것: 전라북도(옛 이름)·'서울특별시 전역'·경상권(공고 정의 묶음)
