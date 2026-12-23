"""자동 분류·자동 확인(tools/auto_review.py) 안전장치 테스트."""
from __future__ import annotations

import json

import pytest

from tools import auto_review as ar
from tools.graphrag import gold_bridge
from tools.requirement_review_queue import check_row, rule_prefill, source_hash

POLICY = {"version": "test", "green_groups": {f"{g}|agree": {} for g in ar.EVALUABLE}}


def _row(text: str, llm: list[tuple[str, str, object, str]], nid: str = "BIZINFO:T1") -> dict:
    """llm: (field, operator, value, raw_text). 9B 후보는 raw_text 위치로 근거를 잡는다."""
    segs = [{"chunk_id": "c", "section": "eligibility_api", "label": "", "condition_type": "ELIGIBILITY", "start": 0, "end": len(text)}]
    cands = rule_prefill(nid, "BIZINFO", text, segs)
    for f, op, v, raw in llm:
        s = text.index(raw)
        cands.append({"extraction_method": "llm", "anchored": True, "condition_type": "ELIGIBILITY", "attribute": f, "operator": op,
                      "value": v, "raw_text": raw, "evidence_reference": {"start_char": s, "end_char": s + len(raw)}})
    return {"notice_id": nid, "source_system": "BIZINFO", "source_field": "service.eligibility_sections", "source_text": text,
            "source_hash": source_hash(text), "segments": segs, "prefill_candidates": cands, "gold_conditions": [],
            "missed_condition_candidates": [], "gold_logic_roots": [], "review_status": "UNREVIEWED", "adjudication_status": "PENDING",
            "reviewer": None, "reviewed_at": None, "stale_source": False, "whole_notice_conditions_complete": False}


BOTH = [("BUSINESS_LOCATION", "EQ", "시흥시", "시흥시"), ("BUSINESS_TYPE", "EQ", "중소기업", "중소기업")]


def _llm(row: dict) -> list[dict]:
    return [c for c in row["prefill_candidates"] if c["extraction_method"] == "llm"]


def test_agree_is_green_and_auto_row_passes_ingest_check():
    row = _row("○ 지원대상 : 시흥시 소재 중소기업", [("BUSINESS_LOCATION", "EQ", "시흥시", "시흥시"),
                                              ("BUSINESS_TYPE", "EQ", "중소기업", "중소기업")])
    assert ar.triage_row(row, POLICY)["tier"] == ar.GREEN
    auto = ar.auto_row(row)
    assert auto is not None and check_row(auto) == []
    assert auto["whole_notice_conditions_complete"] is False  # 신청 가능을 내지 않게
    assert {c["verification_method"] for c in auto["gold_conditions"]} == {"AUTO"}


def _cand(i: int, value: str, start: int, field: str = "BUSINESS_TYPE", kind: str = "ELIGIBILITY", tier: str = ar.YELLOW) -> dict:
    return {"candidate_id": f"C{i}", "extraction_method": "llm", "condition_type": kind, "attribute": field, "operator": "EQ",
            "value": value, "evidence_reference": {"start_char": start, "end_char": start + 3}, "auto_review": {"tier": tier}}


def test_repeats_fold_under_first_and_keep_strictest_tier():
    a, b, other, excl = (_cand(1, "중소기업", 50, tier=ar.RED), _cand(2, "중소기업", 5), _cand(3, "대기업", 9),
                         _cand(4, "중소기업", 70, kind="EXCLUSION"))
    todo = ar.mark_repeats([a, b, other, excl])
    assert todo == {ar.RED: 1, ar.YELLOW: 2, ar.INFO: 0, "total": 3, "repeats": 1}
    assert "fold" not in b["auto_review"]
    assert a["auto_review"]["fold"] == "repeat" and a["auto_review"]["repeat_of"] == "C2"
    assert "fold" not in other["auto_review"] and "fold" not in excl["auto_review"]


def test_values_that_cannot_be_read_are_not_folded():
    assert ar.mark_repeats([_cand(1, None, 1), _cand(2, None, 9)])["total"] == 2


def test_folding_does_not_change_tier_or_auto_publish():
    """되풀이를 접어도 행 단계는 그대로라 자동 반영이 늘지 않는다."""
    text = "○ 지원대상 : 중소기업, 비영리기관\n○ 신청자격 : 중소기업, 비영리기관"
    row = _row(text, [("BUSINESS_TYPE", "EQ", "비영리기관", "비영리기관")])
    late = {**_llm(row)[0], "evidence_reference": {"start_char": text.rindex("비영리기관"), "end_char": len(text)}}
    row["prefill_candidates"].append(late)
    s = ar.triage_row(row, POLICY)
    assert s["tier"] == ar.RED and s["todo"]["repeats"] >= 1
    assert ar.auto_row(row) is None


def test_info_stays_visible_and_only_covered_rule_lines_fold():
    """판정에 쓰지 않는 후보도 사람 정답에 많이 들어간다. 같은 문구의 되풀이와, 9B가 덮은 규칙 줄만 접는다."""
    def info(i: int, text: str, start: int, method: str = "llm") -> dict:
        return {"candidate_id": f"I{i}", "extraction_method": method, "anchored": True, "condition_type": "EXCLUSION",
                "attribute": "OTHER", "operator": None, "value": None, "raw_text": text,
                "evidence_reference": {"start_char": start, "end_char": start + len(text)}}
    text = "휴·폐업 중인 기업\n세금 체납 기업\n휴·폐업 중인 기업\n그 밖의 제외 대상"
    row = {"notice_id": "T", "source_text": text, "prefill_candidates": [
        info(1, "휴·폐업 중인 기업", 0), info(2, "휴·폐업 중인 기업", text.rindex("휴·폐업")),
        info(3, "세금 체납 기업", text.index("세금")), info(4, "세금 체납 기업", text.index("세금"), "rule"),
        info(5, "그 밖의 제외 대상", text.index("그 밖"), "rule")]}
    s = ar.triage_row(row, POLICY)
    assert [c["auto_review"].get("fold") for c in row["prefill_candidates"]] == [None, "repeat", None, "paired", None]
    assert s["todo"] == {ar.RED: 0, ar.YELLOW: 0, ar.INFO: 3, "total": 3, "repeats": 1}
    assert s["tier"] is None and s["human_needed"] is False  # 단계 계산은 그대로


def test_rule_only_condition_needs_human():
    row = _row("○ 지원대상 : 시흥시 소재 중소기업", [("BUSINESS_LOCATION", "EQ", "시흥시", "시흥시")])
    assert ar.triage_row(row, POLICY)["tier"] == ar.YELLOW  # 규칙만 찾은 '중소기업'은 사람이 본다
    assert ar.auto_row(row) is None


def test_policy_off_class_is_yellow():
    row = _row("○ 지원대상 : 시흥시 소재 중소기업", [("BUSINESS_LOCATION", "EQ", "시흥시", "시흥시")])
    ar.triage_row(row, {"version": "t", "green_groups": {}})
    assert _llm(row)[0]["auto_review"]["tier"] == ar.YELLOW


@pytest.mark.parametrize("text,field,value,raw", [
    ("서울 소재 중소기업 또는 예비창업자", "BUSINESS_TYPE", "중소기업", "중소기업"),       # 또는
    ("울산광역시 밀집지역 소재 중소기업", "BUSINESS_LOCATION", "울산광역시", "울산광역시"),  # 좁은 구역
])
def test_risky_wording_is_red(text, field, value, raw):
    row = _row(text, [(field, "EQ", value, raw)])
    ar.triage_row(row, POLICY)
    assert _llm(row)[0]["auto_review"]["tier"] == ar.RED
    assert ar.auto_row(row) is None


def test_same_line_different_threshold_is_red():
    # 동료 검수 PR #403 KSTARTUP:179850: '창업 7년 이내 …, 신산업 분야는 창업 10년 이내'
    text = "공고일 기준 창업 7년 이내 법인기업, 신산업 분야는 창업 10년 이내 법인기업"
    row = _row(text, [("BUSINESS_AGE", "LTE", 7, "창업 7년 이내"), ("BUSINESS_AGE", "LTE", 10, "창업 10년 이내")])
    ar.triage_row(row, POLICY)
    assert {c["auto_review"]["tier"] for c in _llm(row)} == {ar.RED}


def test_preference_header_is_red():
    text = "자동차부품기업\n□ 공통 우대사항\n- 매출 목표가 높은 기업\n- 부산광역시에 사업장을 보유한 기업"
    row = _row(text, [("BUSINESS_LOCATION", "EQ", "부산광역시", "부산광역시")])
    ar.triage_row(row, POLICY)
    assert _llm(row)[0]["auto_review"]["tier"] == ar.RED


def test_type_list_is_red():
    text = "인력 채용에 애로가 있는 중소기업 및 중소기업에 취업할 의사가 있는 구직자"
    row = _row(text, [("BUSINESS_TYPE", "EQ", "중소기업", "중소기업")])
    ar.triage_row(row, POLICY)
    assert _llm(row)[0]["auto_review"]["tier"] == ar.RED


def test_unanchored_llm_is_quick_check_not_auto():
    row = _row("○ 지원대상 : 시흥시 소재 중소기업", BOTH)
    _llm(row)[0]["anchored"] = False
    ar.triage_row(row, POLICY)
    assert _llm(row)[0]["auto_review"]["tier"] == ar.YELLOW  # v2: 원문이 애매한 게 아니라 빠른 확인
    assert ar.auto_row(row) is None


IN_POLICY = {"version": "test", "green_groups": {**POLICY["green_groups"], "LOCATION|agree_in": {}, "TYPE|agree_in": {}}}


def test_or_inside_in_candidate_is_captured():
    """'서울 또는 경기 소재'는 9B가 IN[서울, 경기]로 잡았고 규칙이 둘을 따로 찾았다 → 일치(정책이 켠 경우만 GREEN)."""
    row = _row("○ 지원대상 : 서울 또는 경기 소재 중소기업",
               [("BUSINESS_LOCATION", "IN", ["서울특별시", "경기도"], "서울 또는 경기"), ("BUSINESS_TYPE", "EQ", "중소기업", "중소기업")])
    assert ar.triage_row(row, IN_POLICY)["tier"] == ar.GREEN
    loc = [c for c in _llm(row) if c["attribute"] == "BUSINESS_LOCATION"][0]["auto_review"]
    assert loc["class"] == "LOCATION|agree_in"
    auto = ar.auto_row(row)  # 근거 안의 '또는'은 묶음 논리 검사에서도 뺀다
    assert auto is not None and check_row(auto) == []
    row2 = _row("○ 지원대상 : 서울 또는 경기 소재 중소기업",
                [("BUSINESS_LOCATION", "IN", ["서울특별시", "경기도"], "서울 또는 경기"), ("BUSINESS_TYPE", "EQ", "중소기업", "중소기업")])
    assert ar.triage_row(row2, POLICY)["tier"] == ar.YELLOW  # 운영 정책은 아직 IN을 켜지 않았다


def test_or_outside_in_candidate_still_red():
    row = _row("○ 지원대상 : 서울 또는 경기 소재 중소기업 또는 예비창업자",
               [("BUSINESS_LOCATION", "IN", ["서울특별시", "경기도"], "서울 또는 경기")])
    ar.triage_row(row, IN_POLICY)
    assert _llm(row)[0]["auto_review"]["tier"] == ar.RED


def test_single_value_when_line_has_or_is_red():
    row = _row("○ 지원대상 : 서울 또는 경기 소재 중소기업", [("BUSINESS_LOCATION", "EQ", "서울특별시", "서울")])
    ar.triage_row(row, IN_POLICY)
    assert _llm(row)[0]["auto_review"]["tier"] == ar.RED


def test_priority_support_term_is_not_preference():
    row = _row("○ 지원대상 : 시흥시 소재 우선지원대상기업 중 중소기업", BOTH)
    assert ar.triage_row(row, POLICY)["tier"] == ar.GREEN
    row2 = _row("○ 지원대상 : 시흥시 소재 중소기업(100인 미만 우선 선정)", BOTH)
    assert ar.triage_row(row2, POLICY)["tier"] == ar.RED


def test_hope_is_risky_only_for_location():
    row = _row("○ 지원대상 : 시흥시 내 창업을 희망하는 자", [("BUSINESS_LOCATION", "EQ", "시흥시", "시흥시")])
    ar.triage_row(row, POLICY)
    assert _llm(row)[0]["auto_review"]["tier"] == ar.RED
    row2 = _row("○ 지원대상 : 스마트공장 구축을 희망하는 중소기업", [("BUSINESS_TYPE", "EQ", "중소기업", "중소기업")])
    ar.triage_row(row2, POLICY)
    assert _llm(row2)[0]["auto_review"]["tier"] == ar.GREEN


def test_footnote_follows_note_line():
    ok = _row("○ 지원대상 : 시흥시 소재 중소기업\\*\n\\* 중소기업기본법 제2조에 따른 기업", BOTH)
    assert ar.triage_row(ok, POLICY)["tier"] == ar.GREEN
    bad = _row("○ 지원대상 : 시흥시 소재 중소기업\\*\n\\* 단, 중견기업도 신청 가능", BOTH)
    assert ar.triage_row(bad, POLICY)["tier"] == ar.RED
    note = _row("○ 지원대상 : 소상공인\n\\* 시흥시 소재 중소기업도 지원", BOTH)
    ar.triage_row(note, POLICY)
    assert any(c["auto_review"]["tier"] == ar.RED for c in _llm(note))  # 각주 줄 자체의 조건


def test_write_auto_skips_touched_rows(tmp_path):
    a = _row("○ 지원대상 : 시흥시 소재 중소기업", BOTH, nid="BIZINFO:A")
    b = _row("○ 지원대상 : 시흥시 소재 중소기업", BOTH, nid="BIZINFO:B")
    b["review_status"] = "NEEDS_REVIEW"  # 사람이 손댄 행
    rep = ar.write_auto([a, b], tmp_path, POLICY)
    rows = [json.loads(x) for x in (tmp_path / "auto_condition_gold.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["notice_id"] for r in rows] == ["BIZINFO:A"] and rep["auto_rows"] == 1
    off = ar.write_auto([a], tmp_path, {**POLICY, "enabled": False})
    assert off["auto_rows"] == 0 and (tmp_path / "auto_condition_gold.jsonl").read_text(encoding="utf-8") == ""


def test_engine_prefers_human_and_never_opens_gate(tmp_path, monkeypatch):
    svc = tmp_path / "service"
    svc.mkdir()
    a = _row("○ 지원대상 : 시흥시 소재 중소기업", BOTH, nid="BIZINFO:A")
    b = _row("○ 지원대상 : 시흥시 소재 중소기업", BOTH, nid="BIZINFO:B")
    ar.write_auto([a, b], svc, POLICY)
    human = {**json.loads((svc / "auto_condition_gold.jsonl").read_text(encoding="utf-8").splitlines()[1]),
             "verification_method": None, "reviewer": "someone"}
    (svc / "reviewed_condition_gold.jsonl").write_text(json.dumps(human, ensure_ascii=False) + "\n", encoding="utf-8")
    gold = gold_bridge.load_service(service_root=tmp_path)
    assert gold["BIZINFO:A"]["review"]["verification_method"] == "AUTO"
    assert gold["BIZINFO:B"]["review"]["verification_method"] == "HUMAN"
    assert gold["BIZINFO:A"]["review"]["eligibility_gate"] is False  # 자동 확인만으로는 신청 가능 불가
    monkeypatch.setenv("AUTO_REVIEW", "off")
    assert "BIZINFO:A" not in gold_bridge.load_service(service_root=tmp_path)


def test_wilson_and_sample_audit():
    assert ar.wilson_lower(0, 0) == 0.0 and 0.78 < ar.wilson_lower(14, 14) < 0.79
    rows = [{"notice_id": f"N{i}", "gold_conditions": [{"verification_method": "AUTO", "auto_class": c, "field": "X"}]}
            for i, c in enumerate(["LOCATION|agree"] * 5 + ["TYPE|agree"] * 5)]
    sample = ar.sample_audit(rows, 4, seed=1)
    assert len(sample) == 4 and {s["auto_class"] for s in sample} == {"LOCATION|agree", "TYPE|agree"}


def test_exception_list_item_is_red():
    """재무 기준의 예외 목록에 있는 업력은 신청 자격이 아니다(2026-12-23 사람 검수에서 나온 오류)."""
    text = "- 부채비율이 1,000% 이상인 경우. 다만, 아래의 어느 하나에 해당하는 경우는 예외로 지원 가능\n① 창업 3년 미만의 중소기업\n② 창업 5년 미만의 기업"
    row = _row(text, [("BUSINESS_AGE", "LT", 3, "창업 3년 미만")])
    ar.triage_row(row, ar.load_policy())
    assert _llm(row)[0]["auto_review"]["tier"] == ar.RED
    assert "예외" in ar.list_intro(text, text.index("창업 3년"))
    assert ar.list_intro("- 지원대상\n창업 3년 미만", 7) == ""


def test_employee_age_is_red_but_founder_age_stays():
    """지원금으로 채용할 사람의 나이는 신청자 나이가 아니다."""
    bad = _row("구직등록 기간이 3개월 이상인 만 35세 이상의 사람", [("APPLICANT_AGE", "GTE", 35, "만 35세 이상")])
    ar.triage_row(bad, ar.load_policy())
    assert _llm(bad)[0]["auto_review"]["tier"] == ar.RED
    good = _row("만 39세 이하 대표자", [("APPLICANT_AGE", "LTE", 39, "만 39세 이하")])
    ar.triage_row(good, ar.load_policy())
    assert "근로자" not in " ".join(_llm(good)[0]["auto_review"]["reasons"])
