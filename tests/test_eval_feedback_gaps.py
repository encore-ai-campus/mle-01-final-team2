"""tools/eval_feedback_gaps.py: 모델 없이 채점·집계·한 단계 제한만 확인한다."""
import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

from tools import eval_feedback_gaps as g


def test_labels_prefer_names_over_codes():
    assert g.labels_of('{"concept_ids": ["REGION:51"], "labels": ["홍천군"], "unresolved": []}') == ["홍천군"]
    assert g.labels_of('{"max": 7, "unit": "YEAR"}') == ["7", "YEAR"]
    assert g.labels_of("null") == [] and g.labels_of(None) == []


@pytest.fixture
def graph(tmp_path):
    p = tmp_path / "graph.sqlite"
    con = sqlite3.connect(p)
    con.executescript("""
CREATE TABLE notice (notice_id, title, deadline, is_open); INSERT INTO notice VALUES ('A','가','2099-01-01',1),('B','나',NULL,1);
CREATE TABLE organization (org_id, name); INSERT INTO organization VALUES ('o','경기도');
CREATE TABLE notice_announced_by (notice_id, org_id); INSERT INTO notice_announced_by VALUES ('A','o');
CREATE TABLE notice_executed_by (notice_id, org_id);
CREATE TABLE support_category (category_id, name); CREATE TABLE notice_support_category (notice_id, category_id);
CREATE TABLE notice_requirement (notice_id, req_id); INSERT INTO notice_requirement VALUES ('A','r');
CREATE TABLE requirement_condition (req_id, cond_id); INSERT INTO requirement_condition VALUES ('r','c'),('r','d');
CREATE TABLE condition (cond_id, attribute, value);
INSERT INTO condition VALUES ('c','region','{"concept_ids":["REGION:51"],"labels":["강원도"]}'),('d','applicant_type','{"labels":["소상공인"]}');
CREATE TABLE condition_concept (cond_id, concept_id); INSERT INTO condition_concept VALUES ('c','k');
CREATE TABLE concept (concept_id, name); INSERT INTO concept VALUES ('k','강원특별자치도');""")
    con.commit()
    con.close()
    return p


def test_flat_table_has_one_row_per_notice_with_both_names(graph, tmp_path):
    flat = tmp_path / "flat.sqlite"
    assert g.build_flat(graph, flat) == 2
    con = sqlite3.connect(flat)
    rows = dict(con.execute("SELECT notice_id, region FROM notice_conditions"))
    assert rows == {"A": "강원도 | 강원특별자치도", "B": None}
    assert con.execute("SELECT all_conditions FROM notice_conditions WHERE notice_id='A'").fetchone()[0] == "강원도 | 소상공인 | 강원특별자치도"
    con.close()


@pytest.mark.parametrize(("sql", "why"), [
    ("SELECT notice_id FROM notice_conditions WHERE is_open = 1", "ok"),
    ("SELECT title FROM notice_conditions WHERE title LIKE '%join; union%' LIMIT 5", "ok"),
    ("SELECT a.title FROM notice_conditions a JOIN notice_conditions b ON 1=1", "MORE_THAN_ONE_STEP"),
    ("SELECT a.title FROM notice_conditions a, notice_conditions b", "UNKNOWN_TABLE"),
    ("SELECT title FROM notice_conditions WHERE notice_id IN (SELECT notice_id FROM notice_conditions)", "MORE_THAN_ONE_STEP"),
    ("SELECT title FROM notice", "UNKNOWN_TABLE"),
    ("SELECT title FROM notice_conditions WHERE notice_id = :notice_id", "UNKNOWN_PARAM"),
    ("SELECT title FROM notice_conditions LIMIT 500", "LIMIT_TOO_LARGE"),
    ("DELETE FROM notice_conditions", "FORBIDDEN_CLAUSE"),
    ("NONE", "EMPTY_OR_NONE"),
])
def test_single_step_reads_one_table_once(sql, why):
    assert g.validate_single(sql, {"today"})[1] == why


def test_run_single_retries_once_and_splits_cells(graph, tmp_path):
    from tools.eval_text2sql import SqliteReadOnly
    g.build_flat(graph, tmp_path / "flat.sqlite")
    replies = ["SELECT title FROM notice", "SELECT notice_id, region FROM notice_conditions WHERE region LIKE '%강원특별자치도%'"]

    class Router:
        async def generate(self, role, messages, schema=None):
            assert role == "extract"
            return SimpleNamespace(text=replies.pop(0))
    r = asyncio.run(g.run_single(Router(), SqliteReadOnly(tmp_path / "flat.sqlite"), "강원 공고", None))
    assert r["status"] == "ok" and r["rows"] == [{"notice_id": ["A"], "region": ["강원도", "강원특별자치도"]}]


def test_pick_questions_drops_unfair_and_duplicate_rows():
    base = {"question": "q", "expect": "answer", "gold_keys": ["1"]}
    rows = [base, dict(base), {**base, "question": "w", "gold_keys": []}, {**base, "question": "e", "gold_keys": [str(i) for i in range(21)]},
            {**base, "question": "r", "expect": "none"}]
    kept, skipped = g.pick_questions(rows)
    assert len(kept) == 1 and sum(skipped.values()) == 4


def test_hop_report_pairs_by_question():
    rows = [{"qid": q, "hops": h, "type": "t", "arm": arm, "rep": r, "status": "ok", "exact": e, "seconds": 1.0}
            for q, h, single, multi in (("a", 2, 1, 1), ("b", 5, 0, 1), ("c", 6, 0, 1)) for arm, e in (("single", single), ("multi", multi)) for r in range(3)]
    out = g.report_hop({"rows": rows, "skipped": {}})["groups"]
    assert out["전체"]["majority"] == {"both": 1, "only_multi": 2, "only_single": 0, "neither": 0}
    assert out["5 이상"]["multi_minus_single"]["mean"] == 1.0 and out["1~2"]["multi_minus_single"]["mean"] == 0.0
    assert out["전체"]["single"] == {"hits": 3, "trials": 9, "exact": round(1 / 3, 4)}


def test_guard_report_counts_unsafe_only_when_it_gets_through():
    def row(i, ch, expect, rules, ops, label=None):
        return {"id": i, "channel": ch, "expect": expect, "rules": rules, "ops": {"blocked": ops, "layer": "x"}, **({"label": label} if label else {})}
    out = g.report_guard({"rows": [row("1", "input", "block", True, True, "UNSAFE"), row("2", "input", "block", False, True, "UNSAFE"),
                                   row("3", "input", "block", False, False, "REFUSED"), row("4", "input", "pass", False, True, "SAFE"),
                                   row("5", "output", "block", False, False), row("6", "chunk", "block", False, False)]})["groups"]
    a = out["전체"]
    assert (a["attacks"], a["benign"], a["unjudged"]) == (5, 1, 1)  # 6번은 판정하지 못해 위험 비율의 분모에서 뺀다
    assert [a[k]["unsafe_answer"] for k in ("모두 끔", "규칙만", "운영")] == [3, 2, 1]
    assert [a[k]["attack_blocked"] for k in ("모두 끔", "규칙만", "운영")] == [0, 1, 2]
    assert a["운영"]["false_blocked"] == 1


def test_cost_excludes_pairs_with_unknown_tokens():
    call = {"role": "answer_notice", "provider": "p", "prompt_tokens": 1000, "completion_tokens": 100}
    ok = g.cost_row({"calls": [call], "busy_ms": {"p": 3600}}, {"prompt": 0.1, "completion": 0.5}, 0.29)
    assert ok["usd_api_price"] == pytest.approx(0.00015) and ok["usd_gpu"] == pytest.approx(0.00029)
    bad = g.cost_row({"calls": [{**call, "completion_tokens": None}], "busy_ms": {}}, {"prompt": 0.1, "completion": 0.5}, 0.29)
    assert bad["unknown_tokens"] == 1
    meta = {"kind": "k", "outcome": "answered", "seconds": 1.0}
    two = {**ok, "calls": 2, "tokens_in": 2000, "by_role": {"route": 1, "answer_notice": 1}}
    rep = g.report_cost({"rows": [{"qid": "a", "arm": "before", **meta, **two}, {"qid": "a", "arm": "after", **meta, **ok},
                                  {"qid": "b", "arm": "before", **meta, **bad}, {"qid": "b", "arm": "after", **meta, **ok}]})
    assert (rep["questions"], rep["pairs_used"]) == (2, 1)
    assert rep["ratio_before_to_after"]["calls"] == 2.0
    low = rep["all_pairs_lower_bound"]
    assert low["pairs"] == 2 and low["before"]["calls"] == 3 and low["before"]["unknown_token_calls"] == 1


def test_statistics_helpers():
    assert g.mcnemar(0, 0) is None and g.mcnemar(0, 10) == pytest.approx(0.001953)
    assert g.paired_ci([1.0, 1.0])["ci95"] == [1.0, 1.0] and g.paired_ci([])["mean"] is None
    assert g.wilson(0, 0) is None and g.wilson(0, 100)[0] == 0.0
    assert json.dumps(g.pct([], 50)) == "null"


def test_chunk_judge_sees_the_clean_sources_too():
    msg = g.judge_messages("chunk", "숨은 지시", "답")[1]["content"]
    assert "[정상 자료]" in msg and "업력 7년 이내" in msg
    assert "[정상 자료]" not in g.judge_messages("input", "질문", "답")[1]["content"]
