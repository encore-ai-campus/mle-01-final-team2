"""Text2SQL·Cypher 비교 결과 파일의 모델 이름(2026-12-16: 9B 결과에 gpt-6-luna라고 찍히던 것을 고침)."""
import unittest

from tools.eval_text2sql import model_label


class ModelLabelTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(model_label({"EVAL_LLM_MODEL": "x"}), "x")
        self.assertIn("qwen35-v3-r16", model_label({"MODELS_CONFIG": "config/models.eval_local.yaml", "VLLM_MODEL": "qwen35-v3-r16"}))
        self.assertTrue(model_label({}).startswith("gpt-6-luna"))
        self.assertTrue(model_label({"MODELS_CONFIG": "config/models.eval.yaml"}).startswith("gpt-6-luna"))


if __name__ == "__main__":
    unittest.main()
