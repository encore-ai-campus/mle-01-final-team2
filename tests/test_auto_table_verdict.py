"""네 구분 자동 판정의 서비스 연결(auto_table_verdict)과 새 공고 읽기 단계(auto_table_run): 켜고 끄기, 되돌리기, 다시 읽지 않기."""
import json
from datetime import date
from types import SimpleNamespace

import pytest

from api.services import auto_table_verdict as local
from tools import auto_table as at
from tools import auto_table_run as run
from tools.graphrag.evaluator import CondResult, Profile, basic_conditions_met
from tools.graphrag.label_eval import resolve_region
from tools.requirement_review_queue import source_hash


class Fake:
    reads = (0, 1, 2)

    def __init__(self, v, why=(), shown=()):
        self.v, self.why, self.shown = v, list(why), list(shown)

    def decide(self, p):
        return self.v, self.why, [(self.v, self.why, self.shown)] * 3


def cond(status, attribute="region", text="소재지", evidence="부산 소재 기업"):
    return {"id": "x", "status": status, "check": False, "attribute": attribute, "reason": text, "evidence": evidence, "path": None}


BASE = {"notice_id": "N", "verdict": "NEEDS_CHECK", "structured": "UNKNOWN", "reasons": ["REQ_UNPARSED"], "conditions": ["원래 조건"], "requirements": []}


@pytest.mark.parametrize("judge,verdict,basic", [
    (Fake(at.OK, shown=[cond("SATISFIED")]), "ELIGIBLE", False),
    (Fake(at.BASIC, ["제조기업"], [cond("SATISFIED"), cond("UNKNOWN", "other", "제조기업", "제조기업")]), "NEEDS_CHECK", True),
    (Fake(at.BASIC, ["세 번 읽은 결과가 달라 확인"]), "NEEDS_CHECK", True),
    (Fake(at.ASK, ["업력 미입력"], [cond("UNKNOWN", "business_age", "업력 미입력")]), "NEEDS_CHECK", False),
    (Fake(at.ASK, [at.TITLE_NOTE], [cond("SATISFIED")]), "NEEDS_CHECK", False),
    (Fake(at.BAD, ["지역 다름"], [cond("UNSATISFIED")]), "NOT_ELIGIBLE", False),
])
def test_four_verdicts_in_service_shape(judge, verdict, basic):
    r = local.result(BASE, judge, None)
    assert (r["verdict"], basic_conditions_met(r)) == (verdict, basic)
    assert r["filter_conditions"] == ["원래 조건"]


def test_individual_condition_is_listed():
    r = local.result(BASE, Fake(at.BASIC, ["제조기업"], [cond("SATISFIED"), cond("UNKNOWN", "other", "제조기업", "제조기업")]), None)
    assert r["individual"] == ["제조기업"]


ON = {"enabled": True, "auto_table": {"enabled": True}}


@pytest.mark.parametrize("policy,env,on", [
    (ON, {}, True), (ON, {"AUTO_TABLE": "off"}, False), (ON, {"AUTO_REVIEW": "off"}, False), ({**ON, "enabled": False}, {}, False),
    ({"enabled": True, "auto_table": {"enabled": False}}, {}, False), ({"enabled": True}, {}, False)])
def test_switches(policy, env, on):
    assert run.enabled(policy, env) is on


TEXT = "부산광역시에 사업장이 있는 기업이면 신청할 수 있습니다"
TABLE = {"common": [{"quote": "부산광역시에 사업장이 있는", "when": "now", "kind": "region", "values": ["부산광역시"], "min": None, "min_include": False,
                     "max": None, "max_include": False}], "tracks": [], "exclusions": [], "complete": True}
ROW = {"notice_id": "N", "source_hash": source_hash(TEXT), "source_text": TEXT, "source_field": "x", "title": "지원사업", "is_open": True,
       "review_status": "UNREVIEWED", "adjudication_status": "PENDING"}


def engine(text=TEXT, review=None):
    base = {**BASE, "conditions": []}
    return SimpleNamespace(by_id={"N": {"notice_id": "N", **({"gold_review": review} if review else {})}}, reference_date=date(2026, 12, 24),
                           chunks=[{"notice_id": "N", "chunk_id": "c", "section": "eligibility_api", "text": text}], evaluate_all=lambda p, *a, **k: [dict(base)])


def saved(tmp_path):
    for k in range(1, 4):
        (tmp_path / f"read_{k}.jsonl").write_text(json.dumps({"notice_id": "N", "source_hash": ROW["source_hash"], "table": TABLE}) + "\n", encoding="utf-8")
    out = tmp_path / "service" / run.FILE
    assert run.write([ROW], tmp_path, out) == {"open": 1, "judged": 1, "old_way": 0, "industry_labeled": 0, "industry_shared": 0}
    return out


BUSAN, DAEGU = (Profile(region=resolve_region(x)[0]) for x in ("부산광역시", "대구광역시"))


def test_new_verdict_and_every_way_back(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTO_TABLE", raising=False)
    monkeypatch.delenv("AUTO_REVIEW", raising=False)
    monkeypatch.setattr("tools.auto_review.load_policy", lambda: ON)
    out = saved(tmp_path)
    say = lambda e, p: e.evaluate_all(p)[0]["verdict"]  # noqa: E731
    e = engine()
    assert local.attach(e, out) == 1
    assert (say(e, BUSAN), say(e, DAEGU)) == ("ELIGIBLE", "NOT_ELIGIBLE")
    human = engine(review={"verification_method": "HUMAN"})
    local.attach(human, out)
    assert say(human, BUSAN) == "NEEDS_CHECK"  # 사람 검수가 먼저
    assert local.attach(engine("바뀐 원문입니다. 서울 기업만 신청할 수 있습니다"), out) == 0
    monkeypatch.setattr(e.auto_table.judges["N"], "decide", lambda p: 1 / 0)
    assert say(e, BUSAN) == "NEEDS_CHECK"  # 판정 오류
    monkeypatch.setenv("AUTO_TABLE", "off")
    off = engine()
    assert local.attach(off, out) == 0 and say(off, DAEGU) == "NEEDS_CHECK"
    monkeypatch.delenv("AUTO_TABLE")
    out.write_text("깨진 파일", encoding="utf-8")
    assert local.attach(engine(), out) == 0


def test_reads_each_text_once_and_stops_after_errors(tmp_path, monkeypatch):
    calls = []

    def fake(self, text):
        calls.append(text)
        if "실패" in text:
            raise RuntimeError("HTTP 400")
        return json.dumps(TABLE), {}
    monkeypatch.setattr(at.Reader, "complete", fake)
    rows = [{**ROW, "source_text": TEXT + " 문의 051-123-4567 a@b.kr"}, {**ROW, "notice_id": "E", "title": "실패"}]
    for _ in range(5):
        run.read_missing(rows, tmp_path, "k", 10)
    assert len(calls) == 3 + 3 * run.MAX_ERRORS
    assert not any("4567" in c or "a@b" in c for c in calls)
    run.read_missing([{**ROW, "source_hash": "new"}], tmp_path, "k", 10)
    assert len(calls) == 6 + 3 * run.MAX_ERRORS


def test_stops_starting_after_time_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "SECONDS", -1)
    assert run.read_missing([ROW], tmp_path, "k", 10)["not_started"] == 3 and not list(tmp_path.glob("*.jsonl"))


def test_only_open_untouched_notices():
    assert run.targets([ROW, {**ROW, "is_open": False}, {**ROW, "review_status": "VERIFIED"}, {**ROW, "stale_source": True}]) == [ROW]


def form(status, strength="soft"):
    return CondResult("form", "business_age", status, strength, "예비창업자 불가", "biz_enyy")


@pytest.mark.parametrize("text,facts,verdict", [
    (at.OK, (False, [form("SATISFIED")], []), "ELIGIBLE"),
    (at.OK, (True, [], [form("UNSATISFIED", "hard")]), "NOT_ELIGIBLE"),
    (at.OK, (False, [], [form("UNSATISFIED")]), "NEEDS_CHECK"),
    (at.BASIC, (False, [], [form("UNKNOWN")]), "NEEDS_CHECK"),
    (at.BAD, (False, [form("SATISFIED")], []), "NOT_ELIGIBLE"),
])
def test_form_fields_can_only_hold_back(text, facts, verdict):
    """K-Startup 신청 양식 항목과 글이 다르면 통과시키지 않는다."""
    r = local.result(BASE, Fake(text, ["이유"], [cond("SATISFIED")]), None, facts)
    assert r["verdict"] == verdict and not basic_conditions_met(r)


def test_age_field_with_every_adult_age_is_not_a_condition():
    ages = lambda *x: {"value": {"ranges": list(x)}}  # noqa: E731
    assert local._any_adult(ages((0, 20), (20, 40), (40, 200))) and local._any_adult(ages((20, 40), (40, 200)))
    assert not local._any_adult(ages((20, 40))) and not local._any_adult(ages((0, 20), (40, 200))) and not local._any_adult({})


def test_unchecked_wish_is_shown_as_a_thing_to_check():
    text = "다이캐스팅 부품 관련 수요기업"
    t = {"common": [{"kind": "other", "quote": text, "values": [], "min": None, "max": None, "min_include": True, "max_include": True, "when": "future_or_wish"}],
         "tracks": [], "exclusions": [], "complete": True}
    row = {"notice_id": "N", "source_text": text, "source_hash": source_hash(text), "source_field": "target", "notice_meta": {"title": "공고"}}
    r = local.result(BASE, at.Judge(row, [t] * 3, date(2026, 12, 27)), Profile())
    assert (r["verdict"], basic_conditions_met(r), r["individual"]) == ("NEEDS_CHECK", True, [text])
