"""Retrieval tools support package imports and direct CLI execution."""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RetrievalImportTests(unittest.TestCase):
    def _run(self, command: list[str], cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    def test_package_imports_load_retrieval_artifacts(self):
        result = self._run([
            sys.executable,
            "-c",
            "from tools import eval_graph_fusion, retrieval_eval; "
            "assert hasattr(eval_graph_fusion, 'run'); "
            "assert hasattr(retrieval_eval, 'evaluate')",
        ])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_top_level_tool_imports_load_retrieval_artifacts(self):
        result = self._run([
            sys.executable,
            "-c",
            "import eval_graph_fusion, retrieval_eval; "
            "assert hasattr(eval_graph_fusion, 'run'); "
            "assert hasattr(retrieval_eval, 'evaluate')",
        ], ROOT / "tools")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_both_direct_script_help_commands_work(self):
        for script in ("tools/retrieval_eval.py", "tools/eval_graph_fusion.py"):
            with self.subTest(script=script):
                result = self._run([sys.executable, script, "--help"])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout.lower())


if __name__ == "__main__":
    unittest.main()
