"""LLM 비교 실행기(tools/sft_compare_models.py) 시험. 네트워크 없이 가짜 모델만 쓴다.

실행: python -m unittest tools.test_sft_compare_models -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_sft_dataset as b  # noqa: E402
import sft_compare_models as c  # noqa: E402

GOLD = ROOT / "data/goldsets/conditions/v1.1/20261126/final30/development"


class Echo:
    """정답을 아는 가짜 모델: 마지막 user 글에 맞는 정답을 돌려준다."""

    def __init__(self, model, answers):
        self.model, self.answers, self.seen = model, answers, []

    def complete(self, messages):
        self.seen.append(len(messages))
        return self.answers.get(messages[-1]["content"], "{}")


class ArmTests(unittest.TestCase):
    def test_parse_arm(self):
        self.assertEqual(c.parse_arm("base"), {"name": "base", "model": "base", "fields": False, "fewshot": 0})
        self.assertEqual(c.parse_arm("fields-shot2"), {"name": "fields-shot2", "model": "base", "fields": True, "fewshot": 2})
        self.assertEqual(c.parse_arm("qlora-fields-shot3")["model"], "qlora")
        for bad in ("lora", "fields-", "-shot2", "base--fields", "shotx"):
            with self.assertRaises(ValueError, msg=bad):
                c.parse_arm(bad)

    def test_default_arms_and_qlora_needs_adapter(self):
        self.assertEqual([a["name"] for a in c.arms_from(None, None)], list(c.DEFAULT_ARMS))
        self.assertEqual(c.arms_from(None, "adapter")[-1]["name"], "qlora")
        with self.assertRaises(ValueError):
            c.arms_from("qlora", None)

    def test_external_model_is_refused_without_flag(self):
        env = {"VLLM_BASE_URL": "http://h/v1", "VLLM_MODEL": "gpt-6-luna"}
        with mock.patch.object(c.s, "load_env", return_value=env), mock.patch.object(c, "compare") as run:
            self.assertEqual(c.main(["--arms", "base"]), 3)
            run.assert_not_called()

    def test_compare_routes_arms_and_writes_table(self):
        with tempfile.TemporaryDirectory() as d:
            b.build(GOLD, Path(d))
            ex = b.read_jsonl(Path(d) / "test.jsonl")
            answers = {e["messages"][1]["content"]: e["messages"][2]["content"] for e in ex}
            base, adapter = Echo("qwen-base", answers), Echo("qwen-lora", answers)
            out = c.compare("test", c.arms_from("base,fields-shot2,qlora", "qwen-lora"), base, adapter, sft_dir=Path(d))
            rows = {r["arm"]: r for r in out["rows"]}
            self.assertEqual(rows["base"]["model"], "qwen-base")
            self.assertEqual(rows["qlora"]["model"], "qwen-lora")
            self.assertEqual(rows["base"]["f1"], 1.0)  # 정답을 그대로 내면 상한
            self.assertIn("preflight_errors", rows["base"])
            self.assertEqual(set(base.seen), {2, 6})  # base: system+user, shot2: system+2쌍+user
            self.assertEqual(len(rows["fields-shot2"]["shots"]), 2)
            self.assertIsNotNone(rows["fields-shot2"]["diag_f1_N1_N3"])
            md = c.to_markdown("test", out["rows"], {"tp": 3, "fp": 8, "fn": 20, "precision": 0.27, "recall": 0.13, "f1": 0.18})
            self.assertIn("| qlora |", md)
            self.assertIn("규칙 최신판", md)

    def test_preview_has_no_model_call(self):
        p = c.prompt_preview("test", c.parse_arm("fields-shot2"))
        self.assertEqual(len(p["shot_notice_ids"]), 2)
        self.assertGreater(p["prompt_chars_max"], 0)


if __name__ == "__main__":
    unittest.main()
