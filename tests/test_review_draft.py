"""검수 초안 도구(tools/review_draft.py) 시험. 모델·DB를 부르지 않는다."""
from tools import review_draft as rd


def test_pieces_keep_positions():
    text = "가" * 1000 + "\n" + "나줄\n" * 300 + "끝"
    ps = rd.pieces(text, 400)
    assert all(len(p) <= 400 for p, _ in ps)
    for p, s in ps:
        assert text[s:s + len(p)] == p


def test_salvage_truncated_output():
    raw = '{"conditions": [{"id": "c1", "condition_type": "ELIGIBILITY", "field": "BUSINESS_LOCATION", "operator": "IN", ' \
          '"value": ["서울"], "unit": null, "raw_text": "서울 소재", "strength": "hard"}, {"id": "c2", "condition_type": "ELIG'
    d = rd.parse(raw)
    assert d and d["truncated"] and len(d["conditions"]) == 1 and d["complete"] is False


def test_anchor_ignores_spaces():
    assert rd.anchor("서울시 소재  중소기업", "소재 중소기업") == (4, 12)
    assert rd.anchor("abc", "없음") is None


def _draft():
    return {"conditions": [
        {"id": "c1", "condition_type": "ELIGIBILITY", "field": "BUSINESS_LOCATION", "operator": "IN", "value": ["서울"], "unit": None,
         "raw_text": "서울 소재", "strength": "hard"},
        {"id": "c2", "condition_type": "ELIGIBILITY", "field": "BUSINESS_TYPE", "operator": "IN", "value": ["중소기업"], "unit": None,
         "raw_text": "중소기업", "strength": "hard"},
        {"id": "c3", "condition_type": "ELIGIBILITY", "field": "APPLICANT_TYPE", "operator": "IN", "value": ["예비창업자"], "unit": None,
         "raw_text": "예비창업자", "strength": "hard"},
        {"id": "c9", "condition_type": "ELIGIBILITY", "field": "OTHER", "operator": None, "value": None, "unit": None,
         "raw_text": "원문에 없는 말", "strength": "hard"}],
        "groups": [{"id": "g1", "op": "AND", "members": ["c1", "c2"]}, {"id": "g2", "op": "OR", "members": ["g1", "c3"]}],
        "root": "g2", "complete": True, "ambiguous": [], "confidence": "high"}


TARGET = {"notice_id": "N1", "source_text": "서울 소재 중소기업 또는 예비창업자", "source_hash": "h"}


def test_draft_row_shape_and_logic():
    row = rd.to_draft_row(TARGET, _draft())
    assert row["draft_meta"]["unanchored"] == 1
    assert row["whole_notice_conditions_complete"] is False  # 위치 못 찾은 조건이 있으면 완결로 보지 않는다
    assert all(c["review_status"] == "DRAFT" for c in row["gold_conditions"])
    root = row["gold_logic_roots"][0]
    assert root["operator"] == "OR" and root["children"][0]["operator"] == "AND"


def test_merge_pieces_ands_roots():
    m = rd.merge_pieces([{"conditions": [{"id": "c1"}], "groups": [], "root": "c1", "complete": True, "confidence": "high"},
                         {"conditions": [{"id": "c1"}], "groups": [], "root": "c1", "complete": False, "confidence": "medium"}])
    assert [c["id"] for c in m["conditions"]] == ["p1_c1", "p2_c1"]
    assert m["root"] == "pieces_and" and m["complete"] is False and m["confidence"] == "medium"


def test_score_matches_human_row():
    pred = rd.to_draft_row(TARGET, _draft())
    gold = {"notice_id": "N1", "whole_notice_conditions_complete": True,
            "gold_conditions": [dict(c, review_status="VERIFIED", gold_condition_id="G" + str(i))
                                for i, c in enumerate(pred["gold_conditions"])],
            "gold_logic_roots": []}
    ids = [c["gold_condition_id"] for c in gold["gold_conditions"]]
    gold["gold_logic_roots"] = [{"node_type": "LOGICAL_GROUP", "operator": "OR", "children": [
        {"node_type": "CONDITION_REF", "condition_id": ids[2]},
        {"node_type": "LOGICAL_GROUP", "operator": "AND", "children": [
            {"node_type": "CONDITION_REF", "condition_id": ids[1]}, {"node_type": "CONDITION_REF", "condition_id": ids[0]}]}]}]
    s = rd.score_one(pred, gold)
    assert s["tp_strict"] == 3 and s["found_strict"] == 3 and s["logic_match"] is True
    gold["gold_logic_roots"][0]["operator"] = "AND"
    assert rd.score_one(pred, gold)["logic_match"] is False


def test_schema_is_strict_compatible():
    sch = rd.output_schema()
    assert sch["additionalProperties"] is False
    item = sch["properties"]["conditions"]["items"]
    assert set(item["required"]) == set(item["properties"])


def test_meaning_match_ignores_notation_only():
    def c(op, value, field="BUSINESS_LOCATION", start=0):
        return {"condition_type": "ELIGIBILITY", "field": field, "operator": op, "value": value,
                "evidence_reference": {"start_char": start, "end_char": start + 5}}
    gold = c("EQ", "부산광역시")
    assert rd.match(c("IN", ["부산시"]), gold, "meaning") and not rd.match(c("IN", ["부산시"]), gold, True)
    assert not rd.match(c("IN", ["서울"]), gold, "meaning")
    assert not rd.match(c("NOT_IN", ["부산"]), gold, "meaning")
    assert not rd.match(c("IN", ["부산", "울산"]), gold, "meaning")
    assert not rd.match(c("IN", ["부산"], start=9), gold, "meaning")
    assert not rd.match(c("LTE", 7, "BUSINESS_AGE"), c("LTE", 10, "BUSINESS_AGE"), "meaning")
