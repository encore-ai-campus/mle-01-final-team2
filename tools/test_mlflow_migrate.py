"""tools/mlflow_migrate.py 시험(네트워크 없이)."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mlflow_migrate as mm  # noqa: E402


def run(rid, status="FINISHED"):
    return SimpleNamespace(info=SimpleNamespace(run_id=rid, status=status))


class MigrateTests(unittest.TestCase):
    def test_plan_skips_unfinished_and_already_migrated(self):
        todo, skipped = mm.plan([run("a"), run("b", "FAILED"), run("c"), run("d", "RUNNING")], {"c"})
        self.assertEqual([r.info.run_id for r in todo], ["a"])
        self.assertEqual(skipped, {"not_finished": 2, "already_migrated": 1})

    def test_dagshub_env_maps_keys_and_reports_missing(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".env"
            f.write_text("DAGS_HUB_TRACKING_URI=https://dagshub.com/u/r.mlflow/\nDAGS_HUB_TRACKING_USERNAME=u\nDAGS_HUB_TOKEN=t\n", encoding="utf-8")
            uri, auth = mm.dagshub_env(f)
            self.assertEqual(uri, "https://dagshub.com/u/r.mlflow")
            self.assertEqual(auth, {"MLFLOW_TRACKING_USERNAME": "u", "MLFLOW_TRACKING_PASSWORD": "t"})
            f.write_text("DAGS_HUB_TRACKING_URI=x\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                mm.dagshub_env(f)


if __name__ == "__main__":
    unittest.main()
