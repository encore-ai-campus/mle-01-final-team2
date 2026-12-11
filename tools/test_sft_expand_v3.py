"""SFT 데이터 늘리기 v3: 교사 3회 합의·안정도·음성 예, 기존 은 라벨 겹침 F1."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sft_expand_v3 as x

ALLOWED = {"BUSINESS_LOCATION", "BUSINESS_AGE", "APPLICANT_AGE", "BUSINESS_TYPE"}
TEXT = "김해시에 본점을 두고 업력 3년 이상인 중소기업"


def c(field, op, value, quote, kind="ELIGIBILITY", unit=None):
    return {"condition_type": kind, "field": field, "category": field, "operator": op, "value": value, "unit": unit, "raw_text": quote}


LOC = c("BUSINESS_LOCATION", "EQ", "김해시", "김해시에 본점을 두고")
AGE = c("BUSINESS_AGE", "GTE", 3, "업력 3년 이상", unit="YEAR")
SME = c("BUSINESS_TYPE", "EQ", "중소기업", "중소기업")


class ExpandV3Test(unittest.TestCase):
    def test_keeps_conditions_agreed_in_two_of_three_runs(self):
        v = x.vote_one(TEXT, [[LOC, AGE, SME], [LOC, AGE], [LOC, SME, {**AGE, "value": 5}]], ALLOWED)
        assert v["keep"] and [s[1] for s in v["agreed"]] == ["BUSINESS_LOCATION", "BUSINESS_AGE", "BUSINESS_TYPE"]
        assert v["stability"] == 0.75  # 합의 3 / 나온 것 4(값 5짜리)


    def test_number_types_and_list_order_do_not_split_votes(self):
        a = c("BUSINESS_TYPE", "IN", ["중소기업", "소상공인"], "중소기업")
        b = {**a, "value": ["소상공인", "중소기업"]}
        assert x._key(a) == x._key(b)
        assert x._key({**AGE, "value": 3}) == x._key({**AGE, "value": 3.0})


    def test_rejects_quotes_not_in_text_and_bad_vocab(self):
        fake = c("BUSINESS_LOCATION", "EQ", "부산", "부산에 본점")
        bad_field = c("REVENUE", "GTE", 1, "업력 3년 이상")
        v = x.vote_one(TEXT, [[fake, bad_field, LOC], [fake, bad_field, LOC], [LOC]], ALLOWED)
        assert [s[1] for s in v["agreed"]] == ["BUSINESS_LOCATION"] and v["invalid_share"] > 0.5


    def test_unstable_notice_is_dropped(self):
        v = x.vote_one(TEXT, [[LOC], [AGE], [SME, LOC]], ALLOWED)
        assert not v["keep"] and v["reason"] == "UNSTABLE"  # 합의 1 / 나온 것 3


    def test_negative_only_when_all_three_runs_empty(self):
        assert x.vote_one(TEXT, [[], [], []], ALLOWED)["reason"] == "NEGATIVE"
        assert not x.vote_one(TEXT, [[], []], ALLOWED)["keep"]
        assert x.vote_one(TEXT, [[]], ALLOWED)["reason"] == "PARSE_FAILED"


    def test_pair_f1(self):
        assert x._pair_f1([("E", "A"), ("E", "B")], [("E", "A")]) == 2 / 3
        assert x._pair_f1([], []) == 1.0 and x._pair_f1([("E", "A")], []) == 0.0


    def test_parse_handles_wrapped_json(self):
        assert x._parse('설명 {"conditions": [{"field": "A"}, 3]} 끝') == [{"field": "A"}]
        assert x._parse("아님") is None


    def test_between_is_converted_to_gold_shape(self):
        t = "만 19세 이상 39세 이하"
        r = c("APPLICANT_AGE", "BETWEEN", {"lower": 19, "upper": 39}, "만 19세 이상 39세 이하", unit="YEAR")
        g = {**r, "value": {"lower": {"value": 19, "inclusive": True}, "upper": {"value": 39, "inclusive": True}}}
        v = x.vote_one(t, [[r], [g], [r]], ALLOWED | {"APPLICANT_AGE"})
        assert v["agreed"][0][3] == g["value"] and v["stability"] == 1.0


if __name__ == "__main__":
    unittest.main()
