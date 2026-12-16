"""중단된 임시 통과 안전 게이트와 호환 인터페이스의 동작을 검증한다."""
from tools.graphrag import provisional as P

ON = {P.ENV: "1"}


def _r(verdict="NEEDS_CHECK", reasons=("REQ_UNPARSED",)):
    return {"notice_id": "N1", "verdict": verdict, "reasons": list(reasons), "conditions": []}


def test_off_by_default_keeps_result():
    r = _r()
    assert P.apply(r, {}) is r
    assert not P.enabled({})


def test_unparsed_body_is_a_hard_block_for_provisional_pass():
    result = _r()
    out = P.apply(result, ON)
    assert out is result
    assert out["verdict"] == "NEEDS_CHECK"
    assert out["reasons"] == ["REQ_UNPARSED"]
    assert "provisional" not in out


def test_hard_unsatisfied_condition_blocks_even_if_reason_list_omits_it():
    result = _r(reasons=()) | {"conditions": [{"status": "SATISFIED", "strength": "soft"},
                                               {"status": "UNSATISFIED", "strength": "hard"}]}
    assert P.apply(result, ON) is result


def test_n18_or_satisfied_still_cannot_override_unparsed_body_gate():
    """N18: the hard pre-founder atom is an OR alternative; unparsed body remains the blocker."""
    result = _r() | {"requirements": [{"logic": "OR", "status": "SATISFIED"}], "conditions": [
        {"attribute": "applicant_type", "status": "SATISFIED", "strength": "soft"},
        {"attribute": "business_age", "status": "SATISFIED", "strength": "hard"},
        {"attribute": "applicant_type", "status": "UNSATISFIED", "strength": "hard"},
    ]}
    assert P.apply(result, ON) is result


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


def test_engine_does_not_promote_when_compatibility_env_is_on(monkeypatch):
    """환경변수 인터페이스를 유지해도 중단 상태에서는 엔진 결과를 승격하지 않는다."""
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
    assert out["verdict"] == "NEEDS_CHECK" and not out.get("provisional")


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
    """하한 설정은 유지하지만, 충족 조건만으로 미검수 본문 게이트를 넘지 않는다."""
    from tools.graphrag.evaluator import SAT, CondResult

    sat = CondResult(cond_id="c1", attribute="region", status=SAT, strength="hard", reason="")
    none, one = _r(), {**_r(), "conditions": [sat]}
    env = {**ON, P.MIN_ENV: "1"}
    assert P.apply(none, env) is none
    assert P.apply(one, env) is one
    assert P.apply(none, ON) is none  # 기본 하한과 무관하게 본문 미검수 차단 유지
    assert P.min_satisfied({P.MIN_ENV: "x"}) == 0


LABEL = {P.ENV: "1", P.MODE_ENV: "label"}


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
    hard_unsatisfied = _r(reasons=()) | {"conditions": [{"status": "UNSATISFIED", "strength": "hard"}]}
    assert P.apply(hard_unsatisfied, LABEL) is hard_unsatisfied
    assert P.apply(_r(), {**LABEL, P.MIN_ENV: "1"})["verdict"] == "NEEDS_CHECK"  # 하한 미달이면 표시도 안 한다
    assert "structure_ok" not in P.apply(_r(), {**LABEL, P.MIN_ENV: "1"})


def test_mode_values():
    assert P.mode({}) == "pass" and P.mode({P.MODE_ENV: "x"}) == "pass"
    assert P.mode({P.MODE_ENV: " LABEL "}) == "label"
    assert P.apply(_r(), {P.MODE_ENV: "label"})["verdict"] == "NEEDS_CHECK"  # 임시 통과가 꺼져 있으면 아무것도 안 붙인다
