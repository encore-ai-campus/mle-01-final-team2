"""Text2SQL·Cypher 비교 결과 파일의 모델 이름(2026-12-16: 9B 결과에 gpt-6-luna라고 찍히던 것을 고침)."""
import unittest

from tools.eval_text2sql import SQL_SYSTEMS, fix_category_dots_sql, model_label, validate_sql


class ModelLabelTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(model_label({"EVAL_LLM_MODEL": "x"}), "x")
        self.assertIn("qwen35-v3-r16", model_label({"MODELS_CONFIG": "config/models.eval_local.yaml", "VLLM_MODEL": "qwen35-v3-r16"}))
        self.assertTrue(model_label({}).startswith("gpt-6-luna"))
        self.assertTrue(model_label({"MODELS_CONFIG": "config/models.eval.yaml"}).startswith("gpt-6-luna"))


class SqlPromptV02Tests(unittest.TestCase):
    """text2sql v0.2(2026-12-16): Cypher v0.9 규칙을 SQL로 옮김. 예시 쿼리는 검사를 통과해야 한다."""

    def test_category_dots(self):
        q = "SELECT 1 FROM support_category s WHERE s.name = '융자·보증' AND k.name = '바이오·헬스' LIMIT 1"
        out = fix_category_dots_sql(q)
        self.assertIn("'융자ㆍ보증'", out)
        self.assertIn("'바이오·헬스'", out)  # 개념 이름은 그대로

    def test_versions_and_rules(self):
        v1, v2 = SQL_SYSTEMS["v0.1"][0], SQL_SYSTEMS["v0.2"][0]
        self.assertNotIn("14. 법령 이름으로", v1)
        for rule in ("14. 법령 이름으로", "15. \"○○ 분야 공고\"", "16. 시도 안의 시군"):
            self.assertIn(rule, v2)
        self.assertTrue(SQL_SYSTEMS["v0.2"][1].startswith("text2sql-v0.2"))

    def test_v02_examples_pass_validation(self):
        import re

        v2 = SQL_SYSTEMS["v0.2"][0]
        blocks = re.findall(r"```sql\n(.*?)```", v2, re.DOTALL)
        self.assertGreaterEqual(len(blocks), 8)
        for b in blocks:
            ok, why, _ = validate_sql(b, {"notice_id", "today"})
            self.assertTrue(ok, (why, b[:80]))


if __name__ == "__main__":
    unittest.main()
