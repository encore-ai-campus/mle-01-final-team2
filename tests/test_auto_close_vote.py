"""여러 번 읽고 합의하는 자동 처리(tools/auto_close_vote.py) 시험. 모델과 DB를 부르지 않는다."""
from tests.test_auto_close import REGION, SME, TEXT, _cond, _pair, _values
from tools import auto_close_vote as av


def _close(text, *reads, found=None):
    pairs = [_pair(text, c, op=op, found=found) for c, op in reads]
    rows = [p[0] for p in pairs]
    row = {**rows[0], "prefill_candidates": [c for r in rows for c in r["prefill_candidates"]]}
    return av.close_row(row, [p[1] for p in pairs])


def test_only_values_every_read_requires():
    same = ([REGION, SME], "AND")
    row, result, _ = _close(TEXT, same, same, same)
    assert result == "자동 처리" and _values(row) == {"BUSINESS_LOCATION": ["부산광역시"], "BUSINESS_TYPE": ["중소기업"]}
    assert row["whole_notice_conditions_complete"] is False
    row, _, _ = _close(TEXT, same, same, ([REGION, SME], "OR"))  # 한 번이라도 '또는'으로 읽으면 쓰지 않는다
    assert set(_values(row).values()) == {None} and row["gold_logic_roots"] == []


def test_missing_reads_go_to_human():
    r, d = _pair(TEXT, [REGION, SME])
    assert av.close_row(r, [d, None, None])[:2] == (None, "초안 부족")
    assert _values(av.close_row(r, [d, d, None])[0]) == {"BUSINESS_LOCATION": None, "BUSINESS_TYPE": None}


def test_region_name_from_rule_at_same_place():
    text = "지원대상 : 도내 본사를 둔 기업"
    r, d = _pair(text, [_cond("c1", "BUSINESS_LOCATION", ["도내 본사"], "도내 본사")], found=[])
    s = text.index("도내")
    r["prefill_candidates"] = [{"attribute": "BUSINESS_LOCATION", "condition_type": "ELIGIBILITY", "operator": "WITHIN", "extraction_method": "rule",
                                "value": {"name": "경상남도", "label": "도내"}, "evidence_reference": {"start_char": s, "end_char": s + 2}}]
    assert _values(av.close_row(r, [d, d, d])[0]) == {"BUSINESS_LOCATION": ["경상남도"]}


def test_nested_regions_agree_but_different_ones_do_not():
    a, b = _cond("a", "BUSINESS_LOCATION", ["충청북도"], "충북 소재"), _cond("b", "BUSINESS_LOCATION", ["청주시", "증평군"], "청주시, 증평군")
    row, _, _ = _close("지원대상 : 충북 소재\n참여지역 : 청주시, 증평군", *[([a, b], "AND")] * 3)
    assert [c["value"] for c in row["gold_conditions"]] == [["충청북도"], ["청주시", "증평군"]]
    c = _cond("c", "BUSINESS_LOCATION", ["부산광역시"], "부산 소재")
    row, _, _ = _close("지원대상 : 충북 소재\n참여지역 : 부산 소재", *[([a, c], "AND")] * 3)
    assert all(x["value"] is None for x in row["gold_conditions"])


def test_type_list_keeps_region():
    kinds = [_cond(f"k{i}", "BUSINESS_TYPE", [v], v) for i, v in enumerate(["중소기업", "여성기업", "사회적기업"])]
    row, _, _ = _close("부산광역시 소재 중소기업, 여성기업, 사회적기업", *[([REGION, *kinds], "AND")] * 3)
    assert [c["field"] for c in row["gold_conditions"] if c["value"]] == ["BUSINESS_LOCATION"]


def test_later_duty_is_not_a_current_condition():
    c = _cond("c", "BUSINESS_LOCATION", ["서천군"], "창업 후 최소 1년 이상 서천군 관내 사업장 소재지 유지가 가능한 자")
    row, _, _ = _close("지원대상 : " + c["raw_text"], *[([c], "AND")] * 3)
    assert _values(row) == {"BUSINESS_LOCATION": None}


def test_or_where_every_branch_needs_same_region():
    a, b = _cond("a", "BUSINESS_LOCATION", ["춘천시"], "본사 춘천시"), _cond("b", "BUSINESS_LOCATION", ["춘천시"], "공장 춘천시")
    row, _, _ = _close("지원대상 : 본사 춘천시 또는 공장 춘천시", *[([a, b], "OR")] * 3)
    assert ["춘천시"] in [c["value"] for c in row["gold_conditions"]]
    c = _cond("c", "BUSINESS_LOCATION", ["원주시"], "공장 원주시")
    row, _, _ = _close("지원대상 : 본사 춘천시 또는 공장 원주시", *[([a, c], "OR")] * 3)
    assert all(x["value"] is None for x in row["gold_conditions"])


def test_gwangju_si_follows_the_only_clue():
    for text, want in (("광주광역시 공고. 지원대상 : 광주시 소재", "광주광역시"), ("경기도 공고. 지원대상 : 광주시 소재", "경기도 광주시"),
                       ("지원대상 : 광주시 소재", None), ("경기도와 광주광역시 공고. 지원대상 : 광주시 소재", None)):
        row, _, _ = _close(text, *[([_cond("a", "BUSINESS_LOCATION", ["광주시"], "광주시 소재")], "AND")] * 3)
        assert [c["value"] for c in row["gold_conditions"]] == [[want] if want else None], text
