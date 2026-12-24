"""자격 판정 정답셋(data/goldsets/judgment/v1)의 형식 시험. 판정 점수는 보지 않는다."""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "data/goldsets/judgment/v1"
MAN = json.loads((D / "manifest.json").read_text(encoding="utf-8"))
NOTICES = [json.loads(x) for x in (D / "notices.jsonl").read_text(encoding="utf-8").splitlines()]
CASES = [json.loads(x) for x in (D / "cases.jsonl").read_text(encoding="utf-8").splitlines()]


def leaves(node: dict) -> list[str]:
    return [node["condition_id"]] if node["node_type"] == "CONDITION_REF" else [i for k in node["children"] for i in leaves(k)]


def test_files_match_manifest():
    for name, want in MAN["sha256"].items():
        assert hashlib.sha256((D / name).read_bytes()).hexdigest() == want, name
    assert len(NOTICES) == MAN["notices"] == len({n["notice_id"] for n in NOTICES})
    assert [n["notice_id"] for n in NOTICES] == [c["notice_id"] for c in CASES]
    assert sum(len(c["cases"]) for c in CASES) == MAN["cases"]
    for name, s in MAN["sets"].items():
        ids = {n["notice_id"] for n in NOTICES if n["set"] == name and n["split"] == s["split"]}
        assert len(ids) == s["notices"]
        assert dict(Counter(x[-1] for c in CASES if c["notice_id"] in ids for x in c["cases"])) == s["expected"]


def test_conditions_point_into_source_and_logic():
    for n in NOTICES:
        ids = {c["gold_condition_id"] for c in n["conditions"]}
        for c in n["conditions"]:
            at = c["evidence_reference"]
            assert n["source_text"][at["start_char"]:at["end_char"]] == c["raw_text"], (n["notice_id"], c["raw_text"])
        assert all(i in ids for r in n["logic_roots"] for i in leaves(r)), n["notice_id"]


def test_cases_have_known_answers():
    width, answers = len(MAN["case_columns"]), set(MAN["expected_values"])
    assert all(len(x) == width and x[-1] in answers for c in CASES for x in c["cases"])


def test_contacts_are_masked():
    text = (D / "notices.jsonl").read_text(encoding="utf-8")
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w", text)
    assert not re.search(r"(?<!\d)0\d{1,2}[-) .]{1,2}\d{3,4}[- .]\d{4}(?!\d)", text)
