import json
import unittest
from pathlib import Path

from tools.condition_extractor_context_v1 import extract_context_candidates
from tools.extract_condition_candidates import extract_one


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/condition_extractor_context"


def load_split(name):
    return [json.loads(line) for line in (FIXTURES / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]


def signature(condition):
    return (condition.get("field"), json.dumps(condition.get("value"), sort_keys=True),
            condition.get("operator"), condition.get("unit"), condition.get("raw_text"))


def score(rows, extractor):
    tp = fp = fn = zero = gold_total = 0
    for item in rows:
        source = {"notice_id": item["id"], "source_system": "SYNTHETIC_TEST",
                  "raw_text": item["text"], "evidence": []}
        predicted = extractor(source)
        gold = {(g["field"], json.dumps(g["value"], sort_keys=True), g["operator"],
                 g.get("unit"), g["quote"]) for g in item["gold"]}
        actual = {signature(c) for c in predicted}
        tp += len(gold & actual)
        fp += len(actual - gold)
        fn += len(gold - actual)
        gold_total += len(gold)
        zero += not predicted
        for c in predicted:
            loc = c["source"]["location"]
            assert source["raw_text"][loc["start_char"]:loc["end_char"]] == c["source"]["evidence_text"] == c["raw_text"]
    return {"tp": tp, "fp": fp, "fn": fn, "gold": gold_total, "zero": zero,
            "precision": tp / (tp + fp) if tp + fp else 0,
            "recall": tp / (tp + fn) if tp + fn else 0,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0}


class ContextExtractorTests(unittest.TestCase):
    def test_development_corpus_has_expected_detection_and_no_false_positives(self):
        rows = load_split("development")
        result = score(rows, extract_context_candidates)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (13, 0, 0))
        self.assertEqual(result["zero"], 0)

    def test_separate_validation_corpus(self):
        rows = load_split("validation")
        result = score(rows, extract_context_candidates)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (9, 0, 0))
        self.assertEqual(result["zero"], 0)

    def test_legacy_candidate_function_is_preserved_and_evidence_is_anchored(self):
        row = {"notice_id": "SYNTHETIC_TEST:legacy", "source_system": "SYNTHETIC_TEST",
               "raw_text": "李쎌뾽 ??7???댄븯?대ŉ, 以묒냼湲곗뾽?닿퀬 ?쒖슱?밸퀎?쒖뿉 ?뚯옱",
               "evidence": [{"chunk_ids": []}]}
        self.assertEqual(extract_context_candidates(row), extract_one(row))


if __name__ == "__main__":
    unittest.main()
