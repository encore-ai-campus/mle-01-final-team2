"""자동 판정을 다시 재는 도구(tools/auto_table_eval.py)의 셈. 모델과 DB를 부르지 않는다."""
import pytest

from tools import auto_table_eval as e


def test_score_counts_hits_and_macro_f1():
    s = e.score([("a", "a"), ("a", "b"), ("b", "b")], ["a", "b"])
    assert (s["hit"], s["n"]) == (2, 3)
    assert s["macro_f1"] == pytest.approx(2 / 3)


def test_wilson_interval():
    low, high = e.wilson(23, 47)
    assert (round(low, 3), round(high, 3)) == (0.353, 0.628)


def test_why_open_names_the_first_reason():
    note = "제목 지역"
    cond = {"attribute": "certification", "status": "UNKNOWN", "check": False}
    asked = ("확인필요", ["인증 없음"], [cond])
    assert e.why_open([("미충족", [], []), ("확인필요", [note], []), asked], note) == "지역이 제목에만 있음"
    assert e.why_open([("미충족", [], []), asked, asked], note) == "세 번 읽은 결과가 다름"
    assert e.why_open([asked] * 3, note) == "인증"
    assert e.why_open([("확인필요", ["업종"], [{**cond, "attribute": "other"}])] * 3, note) == "그 밖의 조건"


def test_v2_labels_change_only_the_two_decided_cases():
    v1, v2 = (e.read_jsonl(e.LABELS47[v]) for v in ("v1", "v2"))
    changed = [(a["case_id"], a["reference_verdict"], b["reference_verdict"]) for a, b in zip(v1, v2, strict=True) if a != b]
    assert changed == [("N07-P07B", "NOT_ELIGIBLE", "NEEDS_CHECK"), ("N20-P20B", "NOT_ELIGIBLE", "NEEDS_CHECK")]
    assert all({**b, "reference_verdict": a["reference_verdict"]} == {**a, **({"label_fix": b["label_fix"]} if a != b else {})} for a, b in zip(v1, v2))
