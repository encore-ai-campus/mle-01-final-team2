"""QLoRA 학습 스크립트(tools/sft_train_qlora.py)의 GPU 없는 부분 시험: 데이터 변환·시험 누수 막기·분할 선택.

실행: python -m unittest tools.test_sft_train_qlora
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import sft_train_qlora as T


class PrepareTests(unittest.TestCase):
    def test_train_all_has_no_test_notices_and_converts(self):
        p = T.prepare(T.DATA, "train_all")
        s = p["summary"]
        self.assertEqual((s["n_train"], s["n_train_gold"], s["n_train_silver"], s["n_eval"]), (24, 24, 0, 0))
        ex = p["train"][0]
        self.assertEqual([m["role"] for m in ex["prompt"]], ["system", "user"])
        self.assertEqual(ex["completion"][0]["role"], "assistant")
        self.assertIn("conditions", json.loads(ex["completion"][0]["content"]))
        self.assertNotIn("metadata", ex)

    def test_silver_counts(self):
        s = T.prepare(T.DATA, "train_plus_silver")["summary"]
        self.assertEqual((s["n_train"], s["n_train_gold"], s["n_train_silver"]), (48, 24, 24))

    def test_folds_split_train_and_eval(self):
        for k in range(4):
            s = T.prepare(T.DATA, f"fold{k}")["summary"]
            self.assertEqual((s["n_train"], s["n_eval"]), (18, 6), k)
            self.assertTrue(s["eval_file"].endswith(f"fold_{k}/eval.jsonl"))

    def test_leak_of_test_notice_stops(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            d = tmp / "v2"
            shutil.copytree(T.DATA, d)
            test_row = (d / "test.jsonl").read_text(encoding="utf-8").splitlines()[0]
            with (d / "train_all.jsonl").open("a", encoding="utf-8") as f:
                f.write(test_row + "\n")
            with self.assertRaises(SystemExit) as cm:
                T.prepare(d, "train_all")
            self.assertIn("시험 공고", str(cm.exception))
        finally:
            shutil.rmtree(tmp)

    def test_bad_rows_rejected(self):
        with self.assertRaises(ValueError):
            T.to_prompt_completion({"messages": [{"role": "user", "content": "x"}]})
        with self.assertRaises(ValueError):  # 답이 JSON이 아님
            T.to_prompt_completion({"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": "글"}]})
        with self.assertRaises(ValueError):
            T.split_files(T.DATA, "fold9x")

    def test_dry_run_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = T.main(["--base-model", "Qwen/Example-1.5B-Instruct", "--train", "fold1", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("qwen-cond-example-1_5b-instruct-fold1-r16", buf.getvalue())
        self.assertIn("시험 6건 제외", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
