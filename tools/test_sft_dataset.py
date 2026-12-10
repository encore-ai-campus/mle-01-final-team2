"""SFT 데이터 빌더(tools/build_sft_dataset.py)와 측정 도구(tools/sft_eval_model.py) 시험. 네트워크 없이 가짜 모델만 쓴다.

실행: python -m unittest tools.test_sft_dataset -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_sft_dataset as b  # noqa: E402
import sft_eval_model as s  # noqa: E402

GOLD = ROOT / json.loads(b.CONFIG.read_text(encoding="utf-8"))["gold_dir"]


def row(nid, text, conds=()):
    return {"notice_id": nid, "source_system": "X", "source_field": "f", "source_text": text,
            "gold_conditions": [dict(c) for c in conds]}


class SplitTests(unittest.TestCase):
    def test_same_text_stays_together_and_split_is_deterministic(self):
        rows = [row(f"N{i}", f"문장 {i} 고유한 내용이 충분히 길다") for i in range(10)] + [row("DUP", "문장 3 고유한 내용이 충분히 길다")]
        t1, cv1 = b.split(rows, folds=3, test_size=3, seed=1)
        t2, cv2 = b.split(rows, folds=3, test_size=3, seed=1)
        self.assertEqual([r["notice_id"] for r in t1], [r["notice_id"] for r in t2])
        sides = [{r["notice_id"] for r in t1}] + [{r["notice_id"] for r in f} for f in cv1]
        self.assertEqual(sum(len(x) for x in sides), 11)
        self.assertEqual(sum({"N3", "DUP"} <= x for x in sides), 1)  # 같은 원문은 한쪽에만
        self.assertLessEqual(len(t1), 3)

    def test_contamination_flags_overlap(self):
        held = [row("A", "중소기업 기본법 제2조에 따른 중소기업으로서 창업 3년 이내")]
        clean = b.contamination(held, [row("B", "서울특별시 소재 예비 창업자 누구나 신청 가능")])
        dirty = b.contamination(held, [row("C", "중소기업 기본법 제2조에 따른 중소기업으로서 창업 3년 이내인 자")])
        self.assertTrue(clean["ok"])
        self.assertFalse(dirty["ok"])
        self.assertEqual(dirty["flagged"], ["A"])
        self.assertFalse(b.contamination(held, held)["ok"])  # 같은 공고가 양쪽에

    def test_real_gold_build(self):
        with tempfile.TemporaryDirectory() as d:
            m = b.build(GOLD, Path(d))
            self.assertTrue(m["ok"])
            test = b.read_jsonl(Path(d) / "test.jsonl")
            train = b.read_jsonl(Path(d) / "train_all.jsonl")
            self.assertEqual(len(test) + len(train), m["source"]["notice_count"])
            self.assertFalse({e["metadata"]["notice_id"] for e in test} & {e["metadata"]["notice_id"] for e in train})
            e = test[0]
            self.assertEqual([x["role"] for x in e["messages"]], ["system", "user", "assistant"])
            target = json.loads(e["messages"][2]["content"])
            for c in target["conditions"]:
                self.assertIn(c["raw_text"], e["messages"][1]["content"])  # 근거 문구는 원문 그대로
            for k in range(4):
                ev_ids = {x["metadata"]["notice_id"] for x in b.read_jsonl(Path(d) / f"cv/fold_{k}/eval.jsonl")}
                tr_ids = {x["metadata"]["notice_id"] for x in b.read_jsonl(Path(d) / f"cv/fold_{k}/train.jsonl")}
                self.assertFalse(ev_ids & tr_ids)
                self.assertFalse(ev_ids & set(m["split"]["test"]))


class ParseTests(unittest.TestCase):
    def test_parse_output(self):
        self.assertEqual(s.parse_output('```json\n{"conditions": [{"field": "A"}]}\n```'), [{"field": "A"}])
        self.assertEqual(s.parse_output('설명입니다 {"conditions": []} 끝'), [])
        self.assertIsNone(s.parse_output("모르겠다"))
        self.assertIsNone(s.parse_output('{"conditions": "x"}'))

    def test_to_predictions_locates_quotes(self):
        p = s.to_predictions("N", "업력 3년 이내, 업력 3년 이내", "f", [{"raw_text": "업력 3년 이내"}, {"raw_text": "업력 3년 이내"},
                                                              {"raw_text": "없는 말"}])
        self.assertEqual([x["source"]["location"] for x in p],
                         [{"start_char": 0, "end_char": 8}, {"start_char": 10, "end_char": 18}, None])


class FakeClient:
    model = "fake"

    def __init__(self, answers):
        self.answers, self.calls = answers, 0

    def complete(self, messages):
        self.calls += 1
        self.last = messages
        a = self.answers.get(messages[-1]["content"])
        if isinstance(a, Exception):
            raise a
        return a if a is not None else "답 없음"


class RunTests(unittest.TestCase):
    def test_v12_oracle_normalizes_region_aliases(self):
        result = s.run("test", oracle=True, sft_dir=ROOT / "data/sft/conditions_v2", policy="1.2.0")
        self.assertEqual(result["common"]["micro"]["f1"], 1.0)
        self.assertIn("SFT_GOLD_HASH_MISMATCH", result["preflight_errors"])

    def test_run_with_fake_model(self):
        with tempfile.TemporaryDirectory() as d:
            b.build(GOLD, Path(d))
            ex = b.read_jsonl(Path(d) / "test.jsonl")
            answers = {ex[0]["messages"][1]["content"]: ex[0]["messages"][2]["content"],  # 정답
                       ex[1]["messages"][1]["content"]: TimeoutError()}  # 나머지는 JSON 아님
            fake = FakeClient(answers)
            r = s.run("test", fake, sft_dir=Path(d))
            self.assertEqual(fake.calls, len(ex))
            self.assertEqual(r["sft"]["examples"], len(ex))
            reasons = sorted(f["reason"] for f in r["sft"]["failures"])
            self.assertEqual(reasons, sorted(["TimeoutError"] + ["JSON_PARSE"] * (len(ex) - 2)))
            self.assertEqual(r["common"]["micro"]["precision"], 1.0)
            self.assertLess(r["common"]["micro"]["recall"], 1.0)
            oracle = s.run("test", oracle=True, sft_dir=Path(d))
            self.assertEqual(oracle["common"]["micro"]["f1"], 1.0)

    def test_fewshot_uses_only_training_examples_and_fields_hint(self):
        with tempfile.TemporaryDirectory() as d:
            b.build(GOLD, Path(d))
            test = b.read_jsonl(Path(d) / "test.jsonl")
            test_ids = {e["metadata"]["notice_id"] for e in test}
            fake = FakeClient({})
            r = s.run("test", fake, sft_dir=Path(d), with_fields=True, fewshot=2)
            shots = r["sft"]["prompt"]["shot_notice_ids"]
            self.assertEqual(len(shots), 2)
            self.assertFalse(set(shots) & test_ids, "시험 공고가 예시로 들어가면 안 된다")
            msgs = fake.last
            self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user", "assistant", "user"])
            self.assertIn("QUALITATIVE_QUALIFICATION", msgs[0]["content"])
            allowed = set(s.ra.field_map().values())
            for m in msgs[2::2]:  # 예시 답도 닫힌 목록 이름만 쓴다
                self.assertTrue({c["field"] for c in json.loads(m["content"])["conditions"] if c["field"]} <= allowed)
            self.assertIn("diagnostic_N1_N3", r["sft"])
            cv = s.run("cv/fold_0/eval", FakeClient({}), sft_dir=Path(d), fewshot=1)
            fold_train = {e["metadata"]["notice_id"] for e in b.read_jsonl(Path(d) / "cv/fold_0/train.jsonl")}
            self.assertTrue(set(cv["sft"]["prompt"]["shot_notice_ids"]) <= fold_train)
            with self.assertRaises(ValueError):
                s.run("train_all", FakeClient({}), sft_dir=Path(d), fewshot=1)
            plain = s.run("test", FakeClient({}), sft_dir=Path(d))
            self.assertEqual(plain["sft"]["prompt"], {"fields_hint": False, "fewshot": 0, "shot_notice_ids": []})

    def test_load_env_reads_only_needed_keys(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("VLLM_MODEL=m\nOTHER_SECRET=x\nVLLM_BASE_URL='http://h/v1'\n", encoding="utf-8")
            with mock.patch.dict(s.os.environ, {}, clear=True):
                env = s.load_env(p)
            self.assertEqual(env, {"VLLM_MODEL": "m", "VLLM_BASE_URL": "http://h/v1"})
        self.assertNotIn("http", repr(s.OpenAICompatClient("http://secret-host/v1", "m", "k")))


if __name__ == "__main__":
    unittest.main()
