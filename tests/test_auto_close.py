"""공고 단위 자동 처리(tools/auto_close.py) 시험. 모델과 DB를 부르지 않는다."""
import json
from datetime import date

import pytest

from tools import auto_close as ac
from tools import auto_review as ar
from tools import review_draft as rd
from tools.graphrag import gold_bridge, label_eval
from tools.graphrag.evaluator import Profile, evaluate_notice
from tools.requirement_review_queue import source_hash

ON = {"enabled": True, "auto_close": {"enabled": True}}


def _cond(i, field, value, raw, op="IN", kind="ELIGIBILITY"):
    return {"id": i, "condition_type": kind, "field": field, "operator": op, "value": value, "unit": None, "raw_text": raw, "strength": "hard"}


def _pair(text, conds, op="AND", found=None, nid="BIZINFO:A"):
    """(큐 행, 초안). found에 든 id의 조건만 9B도 찾은 것으로 둔다."""
    row = {"notice_id": nid, "source_text": text, "source_hash": source_hash(text), "source_field": "service.eligibility_sections",
           "is_open": True, "review_status": "UNREVIEWED", "adjudication_status": "PENDING", "prefill_candidates": [], "auto_review": {"tier": "RED"}}
    elig = [c["id"] for c in conds if c["condition_type"] == "ELIGIBILITY"]
    d = {"conditions": conds, "groups": [{"id": "g", "op": op, "members": elig}] if len(elig) > 1 else [],
         "root": "g" if len(elig) > 1 else (elig or [None])[0], "complete": True, "ambiguous": [], "confidence": "high"}
    for c in conds:
        if found is None or c["id"] in found:
            s = text.index(c["raw_text"])
            row["prefill_candidates"].append({"attribute": c["field"], "condition_type": c["condition_type"], "operator": c["operator"], "value": c["value"],
                                              "extraction_method": "llm", "evidence_reference": {"start_char": s, "end_char": s + len(c["raw_text"])}})
    return row, {"notice_id": nid, "draft": d, "row": rd.to_draft_row(row, d)}


REGION = _cond("c1", "BUSINESS_LOCATION", ["부산광역시"], "부산광역시 소재")
SME = _cond("c2", "BUSINESS_TYPE", ["중소기업"], "중소기업")
TEXT = "○ 지원대상 : 부산광역시 소재 중소기업"


def _values(row):
    return {c["field"]: c["value"] for c in row["gold_conditions"]}


def _verdict(tmp_path, row, region):
    svc = tmp_path / "service"
    svc.mkdir(exist_ok=True)
    (svc / "auto_condition_gold.jsonl").write_text(json.dumps({k: row.get(k) for k in ar.INGEST_KEYS}, ensure_ascii=False) + "\n", encoding="utf-8")
    n = {"notice_id": row["notice_id"], "source": "BIZINFO", "conditions": [], "text_requirements": "unparsed"}
    gold_bridge.attach([n], gold_bridge.load_service(service_root=tmp_path))
    p = Profile(region=label_eval.resolve_region(region)[0], business_age_years=3, employees=5, sme_status="certified")
    return evaluate_notice(n, p, label_eval.rg(), today=date(2026, 12, 23))["verdict"]


def test_only_agreed_values_are_used_and_never_eligible(tmp_path):
    row, _, why = ac.close_row(*_pair(TEXT, [REGION, SME], found=["c1"]))
    assert _values(row) == {"BUSINESS_LOCATION": ["부산광역시"], "BUSINESS_TYPE": None}
    assert why == {"ok": 1, "한 모델만 찾음": 1} and row["whole_notice_conditions_complete"] is False
    assert _verdict(tmp_path, row, "서울특별시") == "NOT_ELIGIBLE"
    assert _verdict(tmp_path, row, "부산광역시") == "NEEDS_CHECK"
    both, _, _ = ac.close_row(*_pair(TEXT, [REGION, SME]))
    assert _verdict(tmp_path, both, "부산광역시") == "NEEDS_CHECK"  # 모두 맞아도 신청 가능은 내지 않는다


def test_alternative_does_not_fail_the_notice(tmp_path):
    row, _, _ = ac.close_row(*_pair("부산광역시 소재 또는 중소기업", [REGION, SME], op="OR", found=["c1"]))
    assert _verdict(tmp_path, row, "서울특별시") == "NEEDS_CHECK"


def test_partial_scope_and_mixed_values_stay_unknown():
    row, _, why = ac.close_row(*_pair("- 사회적기업: 부산광역시 소재", [REGION]))
    assert _values(row) == {"BUSINESS_LOCATION": None} and why["일부 대상만"] == 1
    ages = [_cond("a", "BUSINESS_AGE", 7, "업력 7년 이하", "LTE"), _cond("b", "BUSINESS_AGE", 10, "업력 10년 이하", "LTE")]
    row, _, why = ac.close_row(*_pair("지원대상 : 업력 7년 이하\n신산업은 업력 10년 이하", ages))
    assert why["값이 여럿"] == 2 and all(c["value"] is None for c in row["gold_conditions"])


def test_type_list_drops_logic():
    kinds = [_cond(f"k{i}", "BUSINESS_TYPE", [v], v) for i, v in enumerate(["중소기업", "여성기업", "사회적기업"])]
    row, _, _ = ac.close_row(*_pair("중소기업, 여성기업, 사회적기업", kinds))
    assert row["gold_logic_roots"] == []


def test_same_quote_with_two_conditions():
    q = "부산광역시 소재 중소기업"
    conds = [_cond("c1", "BUSINESS_LOCATION", ["부산광역시"], q), _cond("c2", "QUALITATIVE_QUALIFICATION", None, q, None)]
    row, _, _ = ac.close_row(*_pair(q, conds))
    assert _values(row) == {"BUSINESS_LOCATION": ["부산광역시"]}
    row, _, _ = ac.close_row(*_pair(q, conds, op="OR"))
    assert _values(row) == {"BUSINESS_LOCATION": None}  # 대안이면 하나만 남길 수 없다


@pytest.mark.parametrize("change,reason", [
    (lambda r, d: (r, None), "초안 없음"), (lambda r, d: (r, {**d, "error": "x"}), "초안 없음"),
    (lambda r, d: ({**r, "source_hash": "new"}, d), "원문이 바뀜"),
    (lambda r, d: (r, {**d, "draft": {**d["draft"], "truncated": True}}), "초안이 잘림"),
    (lambda r, d: (r, {**d, "row": {**d["row"], "gold_conditions": [], "gold_logic_roots": []}}), "조건을 못 찾음"),
])
def test_exceptions_go_to_people(change, reason):
    row, result, _ = ac.close_row(*change(*_pair(TEXT, [REGION, SME])))
    assert row is None and result == reason


def test_apply_skips_people_and_closed_notices(tmp_path):
    pairs = [_pair(TEXT, [REGION, SME], nid=f"BIZINFO:{x}") for x in "ABCDE"]
    rows, drafts = [p[0] for p in pairs], {p[0]["notice_id"]: p[1] for p in pairs}
    rows[1]["review_status"] = "NEEDS_REVIEW"
    rows[2]["is_open"] = False
    del drafts["BIZINFO:D"]
    path = tmp_path / "auto_condition_gold.jsonl"
    path.write_text(json.dumps({"notice_id": "BIZINFO:E", "reviewer": ar.AUTO_REVIEWER}) + "\n", encoding="utf-8")
    for _ in range(2):  # 다시 돌려도 같다
        rep = ac.apply(rows, drafts, tmp_path)
        assert rep["results"] == {"자동 처리": 1, "자동 확인": 1, "초안 없음": 1} and rep["human"] == 1
        assert sorted(json.loads(x)["notice_id"] for x in path.read_text(encoding="utf-8").splitlines()) == ["BIZINFO:A", "BIZINFO:E"]
    assert [r["auto_review"].get("closed") for r in rows] == [True, None, None, False, True]


def test_switch_off_does_nothing(tmp_path, monkeypatch, capsys):
    assert ac.enabled(ON) and not ac.enabled({**ON, "enabled": False}) and not ac.enabled({"enabled": True})
    monkeypatch.setattr(ac.ar, "load_policy", lambda *a: {**ON, "auto_close": {"enabled": False}})
    assert ac.main(["--queue", str(tmp_path / "none.jsonl"), "--draft"]) == 0
    assert json.loads(capsys.readouterr().out) == {"enabled": False} and not list(tmp_path.iterdir())


def test_draft_failure_keeps_going(tmp_path, monkeypatch, capsys):
    row, rec = _pair(TEXT, [REGION, SME])
    q, drafts = tmp_path / "queue.jsonl", tmp_path / "drafts"
    drafts.mkdir()
    (tmp_path / "service").mkdir()
    q.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    (drafts / "drafts_luna.jsonl").write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    monkeypatch.setattr(ac.ar, "load_policy", lambda *a: ON)

    def boom(*a, **k):
        raise SystemExit("접속 정보가 없다")
    monkeypatch.setattr(rd, "run", boom)
    assert ac.main(["--queue", str(q), "--drafts", str(drafts), "--draft"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["drafts"] == {"error": "SystemExit"} and out["closed"] == 1
    assert json.loads(q.read_text(encoding="utf-8"))["auto_review"]["closed"] is True


def test_tier_filter_uses_closed():
    from api.routers.reviews import _summary, _tier_ok
    closed = {"auto_review": {"tier": "RED", "closed": True}}
    left = {"auto_review": {"tier": None, "closed": False}}
    old = {"auto_review": {"tier": "RED"}}
    assert [_tier_ok(r, "human") for r in (closed, left, old)] == [False, True, True]
    assert [_tier_ok(r, "closed") for r in (closed, left, old)] == [True, False, False]
    assert _summary(closed)["auto_closed"] is True and _summary(old)["auto_closed"] is None
