"""임시 통과(tools/graphrag/provisional.py): 본문 요건 미검수만 걸린 확인 필요만 조건 충족으로 올리고, 표시를 남긴다."""
from tools.graphrag import provisional as P

ON = {P.ENV: "1"}


def _r(verdict="NEEDS_CHECK", reasons=("REQ_UNPARSED",)):
    return {"notice_id": "N1", "verdict": verdict, "reasons": list(reasons), "conditions": []}


def test_off_by_default_keeps_result():
    r = _r()
    assert P.apply(r, {}) is r
    assert not P.enabled({})


def test_only_unreviewed_needs_check_is_raised():
    out = P.apply(_r(), ON)
    assert out["verdict"] == "ELIGIBLE" and out["provisional"] is True and out["verdict_before"] == "NEEDS_CHECK"
    assert out["reasons"] == ["REQ_UNPARSED", P.REASON]


def test_original_result_is_not_mutated():
    r = _r()
    P.apply(r, ON)
    assert r["verdict"] == "NEEDS_CHECK" and r["reasons"] == ["REQ_UNPARSED"] and "provisional" not in r


def test_other_reasons_and_verdicts_stay():
    for r in (_r(reasons=("REQ_UNPARSED", "UNKNOWN_CONDITION")), _r(reasons=("REQ_UNPARSED", "SOFT_CONDITION_UNSATISFIED")),
              _r(reasons=("REQ_UNPARSED", "REVIEW_STALE")), _r(reasons=("UNKNOWN_CONDITION",)),
              _r(verdict="NOT_ELIGIBLE"), _r(verdict="ELIGIBLE", reasons=())):
        assert P.apply(r, ON) is r


def test_env_values():
    for v in ("1", "true", "YES", " on "):
        assert P.enabled({P.ENV: v})
    for v in ("", "0", "false", "off"):
        assert not P.enabled({P.ENV: v})


def test_engine_applies_when_env_on(monkeypatch):
    """엔진 evaluate_all 경로(검색·챗봇)에도 붙는다. 평가기 자체는 바꾸지 않는다."""
    from tools.graphrag import engine as E

    calls = []

    def fake_eval(n, prof, rg, opts, today=None):
        calls.append(n["notice_id"])
        return _r() | {"notice_id": n["notice_id"]}

    from types import SimpleNamespace

    eng = SimpleNamespace(notices=[{"notice_id": "A"}], reference_date=None, rg=None, is_listed=lambda n: True)
    monkeypatch.setattr(E, "evaluate_notice", fake_eval)
    monkeypatch.delenv(P.ENV, raising=False)
    assert E.Engine.evaluate_all(eng, None)[0]["verdict"] == "NEEDS_CHECK"
    monkeypatch.setenv(P.ENV, "1")
    out = E.Engine.evaluate_all(eng, None)[0]
    assert out["verdict"] == "ELIGIBLE" and out["provisional"] and P.REASON in out["reasons"]


def test_api_schema_carries_flag():
    from api.schemas.eligibility import NoticeVerdict

    v = NoticeVerdict(notice_id="N1", verdict="ELIGIBLE", structured="PASS", reasons=["REQ_UNPARSED", P.REASON],
                      conditions=[], provisional=True, verdict_before="NEEDS_CHECK")
    d = v.model_dump()
    assert d["provisional"] is True and d["verdict_before"] == "NEEDS_CHECK"
    assert NoticeVerdict(notice_id="N2", verdict="NEEDS_CHECK", structured="PASS", reasons=[], conditions=[]).provisional is False


def test_targets_lists_open_unreviewed_only():
    from types import SimpleNamespace

    eng = SimpleNamespace(notices=[{"notice_id": "A", "text_requirements": "unparsed", "title": "가"},
                                   {"notice_id": "B", "text_requirements": "reviewed"},
                                   {"notice_id": "C", "text_requirements": "partially_reviewed"},
                                   {"notice_id": "D", "text_requirements": "unparsed", "closed": True}],
                          is_listed=lambda n: not n.get("closed"))
    assert [r["notice_id"] for r in P.targets(eng)] == ["A", "C"]


def test_min_satisfied_keeps_results_without_checked_conditions():
    """확인한 조건 하한(2026-12-13): 1이면 충족 확인 조건이 없는 공고는 올리지 않는다. 기본 0은 예전과 같다."""
    from tools.graphrag.evaluator import SAT, CondResult

    sat = CondResult(cond_id="c1", attribute="region", status=SAT, strength="hard", reason="")
    none, one = _r(), {**_r(), "conditions": [sat]}
    env = {**ON, P.MIN_ENV: "1"}
    assert P.apply(none, env) is none
    assert P.apply(one, env)["verdict"] == "ELIGIBLE"
    assert P.apply(none, ON)["verdict"] == "ELIGIBLE"  # 기본(하한 없음)
    assert P.min_satisfied({P.MIN_ENV: "x"}) == 0


# ---------- 표시 방식 label(2026-12-16, 사용자 결정·팀 검토 전, B안) ----------
LABEL = {P.ENV: "1", P.MODE_ENV: "label"}


def test_label_mode_keeps_needs_check_and_marks_structure_ok():
    out = P.apply(_r(), LABEL)
    assert out["verdict"] == "NEEDS_CHECK" and out["structure_ok"] is True
    assert out["reasons"] == ["REQ_UNPARSED", P.LABEL_REASON]
    assert "provisional" not in out and "verdict_before" not in out


def test_label_mode_same_targets_as_pass():
    for r in (_r(reasons=("REQ_UNPARSED", "UNKNOWN_CONDITION")), _r(verdict="NOT_ELIGIBLE"), _r(verdict="ELIGIBLE", reasons=())):
        assert P.apply(r, LABEL) is r
    assert P.apply(_r(), {**LABEL, P.MIN_ENV: "1"})["verdict"] == "NEEDS_CHECK"  # 하한 미달이면 표시도 안 한다
    assert "structure_ok" not in P.apply(_r(), {**LABEL, P.MIN_ENV: "1"})


def test_mode_values():
    assert P.mode({}) == "pass" and P.mode({P.MODE_ENV: "x"}) == "pass"
    assert P.mode({P.MODE_ENV: " LABEL "}) == "label"
    assert P.apply(_r(), {P.MODE_ENV: "label"})["verdict"] == "NEEDS_CHECK"  # 임시 통과가 꺼져 있으면 아무것도 안 붙인다
