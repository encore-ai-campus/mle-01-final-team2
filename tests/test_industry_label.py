"""AI가 표시한 업종 조건(tools/industry_label.py)을 받고, 쌓고, 판정에 쓰는 부분. 모델은 부르지 않는다."""
import json
from datetime import date

from tools import auto_table as at
from tools import auto_table_run as run
from tools import industry_label as L
from tools.graphrag.evaluator import Profile
from tools.graphrag.label_eval import resolve_region
from tools.requirement_review_queue import source_hash

ODD, SHOP, WISE = "가나다 관련 라마바 보유", "국내 주얼리 기업", "수출 실적이 있을 것"  # 낱말 규칙은 SHOP만 업종 조건으로 안다
TEXT = f"부산광역시 소재. {ODD}. {SHOP}. {WISE}. 문의 051-123-4567 a@b.kr"


def c(kind, quote, values=()):
    return {"kind": kind, "quote": quote, "values": list(values), "min": None, "max": None, "min_include": True, "max_include": True, "when": "now"}


def row(quotes, text=TEXT, **kw):
    t = {"common": [c("region", "부산광역시 소재", ["부산광역시"]), *(c("other", q) for q in quotes)], "tracks": [], "exclusions": [], "complete": True}
    return {"notice_id": "N", "source_text": text, "source_hash": source_hash(text), "source_field": "target", "title": "공고", "notice_meta": {"title": "공고"},
            "is_open": True, "tables": [t] * 3, **kw}


def say(r, sectors=None, **kw):
    p = Profile(region=resolve_region("부산광역시")[0], business_age_years=3, sme_status="certified", business_types=[], industry_sectors=sectors, **{"employees": 5, **kw})
    return at.Judge(r, r["tables"], date(2026, 12, 29)).verdict(p)[0]


def test_ai_mark_or_word_rule_asks_for_the_industry(monkeypatch):
    assert say(row([ODD])) == at.BASIC and say(row([SHOP])) == at.ASK
    marked = row([ODD], industry_labels={ODD: ["제조업"]})
    assert say(marked) == at.ASK and say(marked, ["관광·숙박"]) == at.ASK and say(marked, ["제조업"]) == at.BASIC
    assert say(marked, sme_facts={"main_industry_ksic": "C25"}) == at.BASIC
    assert say(row([ODD], industry_labels={ODD: []}), ["제조업"]) == at.ASK  # 분명히 드는 업종이 없다
    assert say(row([SHOP], industry_labels={ODD: []})) == at.ASK  # AI가 표시하지 않은 문구는 낱말 규칙으로 본다
    monkeypatch.setenv("INDUSTRY_UNKNOWN", "basic")
    assert say(marked) == at.BASIC


def test_a_picked_name_needs_the_ai_check_once_the_notice_was_asked():
    """AI가 업종 조건이 아니라고 한 문구는 낱말 규칙으로 한 번 더 보되, 고른 이름이 낱말로 맞는다고 통과시키지 않는다. 업종 코드로는 통과한다."""
    q = "국내 식품 제조기업"
    old, asked = row([q]), row([q], industry_labels={})
    assert say(old, ["농림수산·식품"]) == at.BASIC and say(asked, ["농림수산·식품"]) == at.ASK
    assert say(asked, sme_facts={"main_industry_ksic": "C10"}) == at.BASIC
    assert say(row([ODD], industry_labels={}), ["제조업"]) == at.BASIC  # 규칙도 업종으로 보지 않는 문구는 전처럼 막지 않는다


def test_labels_are_asked_once_saved_and_written(tmp_path, monkeypatch):
    seen = []

    def fake(self, text):
        seen.append(text)
        asked = text.split("[문구]\n")[1].splitlines()
        if "고장" in text:
            raise RuntimeError("HTTP 400")
        return json.dumps({"items": [{"no": n, "limits": ODD in q, "fits": []} for n, q in enumerate(asked, 1)]}), {"prompt_tokens": 7}
    monkeypatch.setattr(L.Labeler, "complete", fake)
    r, bad = row([ODD, WISE]), row([ODD], notice_id="E", title="고장")
    for k in (1, 2, 3):
        (tmp_path / f"read_{k}.jsonl").write_text("".join(json.dumps({"notice_id": x["notice_id"], "source_hash": x["source_hash"], "table": x["tables"][0]}) + "\n" for x in (r, bad)), encoding="utf-8")
    assert run.label_missing([r, bad], tmp_path, "k", 10, -1) == {"notices": 2, "left": 0, "not_started": 2, "seconds": 0}
    first = run.label_missing([r, bad], tmp_path, "k", 10, 60)
    assert (first["ok"], first["error"], first["prompt_tokens"]) == (1, 1, 7)
    for _ in range(4):
        run.label_missing([r, bad], tmp_path, "k", 10, 60)
    assert len(seen) == 1 + run.MAX_ERRORS and not any("4567" in x or "a@b" in x for x in seen)
    out = tmp_path / "t.jsonl"
    assert run.write([r, bad], tmp_path, out, True)["industry_labeled"] == 1
    assert [json.loads(x).get("industry_labels") for x in out.read_text(encoding="utf-8").splitlines()] == [{ODD: []}, None]
    run.write([r, bad], tmp_path, out)
    assert "industry_labels" not in out.read_text(encoding="utf-8")


def test_switches():
    on = {"auto_table": {"industry_label": True}}
    assert run.labels_enabled(on, {}) and not run.labels_enabled(on, {"INDUSTRY_LABEL": "off"}) and not run.labels_enabled({"auto_table": {}}, {})


def test_answers_that_did_not_come_back_are_left_out():
    class Half:
        def complete(self, text):
            return json.dumps({"items": [{"no": 1, "limits": True, "fits": ["제조업"]}]}), {}
    got = L.label(Half(), "제목", "원문", ["금형 제작", "수출\n실적"])[0]
    assert got == {"금형 제작": {"limits": True, "fits": ["제조업"]}} and L.trades({**got, "수출": {"limits": False, "fits": []}}) == {"금형 제작": ["제조업"]}


def test_insured_headcount_is_the_number_of_employees():
    q = "고용보험 피보험자 수 20인 이상 기업"
    r = row([q], f"부산광역시 소재. {q}")
    assert [say(r, employees=n) for n in (19, 20)] == [at.ASK, at.OK]
    many = "제조업, 건설업 : 상시종업원 10인 미만 업체"
    r = row([many], f"부산광역시 소재. {many}")
    assert say(r, ["제조업"], employees=10) == at.ASK and say(r, ["제조업"], employees=9) == at.BASIC and say(r, employees=9) == at.ASK
    for q in ("비정규직 근로자를 정규직으로 전환한 30인 미만 기업", "고용보험 피보험자수 10인 미만의 기업이라도 다음의 기업은 참여 가능", "최근 1년 이내 청년 근로자를 1인 이상 고용"):
        assert at._heads(c("other", q)) is None


def test_a_wish_that_names_the_industry_asks_for_it_now():
    """'다이캐스팅 부품 관련 수요기업'처럼 희망 문구가 업종도 정하면 업종을 확인하게 한다. 표시가 없으면 전처럼 막지 않는다."""
    r = row([])
    r["tables"][0]["common"].append({**c("other", ODD), "when": "future_or_wish"})
    assert say(r) == at.OK and L.quotes(r, r["tables"]) == [ODD]
    marked = {**r, "industry_labels": {ODD: ["제조업"]}}
    assert say(marked) == at.ASK and say(marked, ["관광·숙박"]) == at.ASK and say(marked, ["제조업"]) == at.OK


def test_too_wide_names_are_dropped_after_the_check(tmp_path, monkeypatch):
    def fake(self, text):
        assert "4567" not in text and "a@b" not in text
        if "고장" in text:
            return json.dumps({"items": []}), {}
        return json.dumps({"items": [{"no": 1, "counterexample": "", "covers": True}, {"no": 2, "counterexample": "정비 업체", "covers": False}]}), {"prompt_tokens": 5}
    monkeypatch.setattr(L.FitChecker, "complete", fake)
    r, bad = row([ODD]), row([ODD], notice_id="E", title="고장")
    for k in (1, 2, 3):
        (tmp_path / f"read_{k}.jsonl").write_text("".join(json.dumps({"notice_id": x["notice_id"], "source_hash": x["source_hash"], "table": x["tables"][0]}) + "\n" for x in (r, bad)), encoding="utf-8")
    both = {ODD: {"limits": True, "fits": ["제조업", "자동차·모빌리티"]}, WISE: {"limits": False, "fits": []}}
    (tmp_path / run.LABEL_FILE).write_text("".join(json.dumps({"notice_id": x["notice_id"], "source_hash": x["source_hash"], "labels": both}) + "\n" for x in (r, bad)), encoding="utf-8")
    got = [run.check_missing([r, bad], tmp_path, "k", 10, 60) for _ in range(run.MAX_ERRORS + 1)]
    assert (got[0]["ok"], got[0]["error"], got[1]["notices"], got[-1]["notices"]) == (1, 1, 1, 0)  # 답이 온 공고는 다시 묻지 않고, 거듭 실패하면 그만 묻는다
    run.write([r, bad], tmp_path, tmp_path / "t.jsonl", True)
    rows = [json.loads(x)["industry_labels"] for x in (tmp_path / "t.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows == [{ODD: ["제조업"]}, {ODD: ["제조업", "자동차·모빌리티"]}]  # 점검하지 못한 공고는 처음 표시를 쓴다
