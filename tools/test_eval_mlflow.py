"""tools/eval_mlflow.py 시험. MLflow와 로컬 데이터 없이 돈다(가짜 mlflow·가짜 평가 묶음).

실행: python -m unittest tools.test_eval_mlflow
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import eval_mlflow as em  # noqa: E402

REC = {"params": {"system_variant": "x", "dataset": "d"}, "metrics": {"micro.f1": 0.5, "case_count": 2.0},
       "artifacts": {"summary.json": {"a": 1}, "per_case.json": {"N:1": {"f1": 0.5}}}}


class FakeMlflow:
    def __init__(self):
        self.calls = []

    def set_tracking_uri(self, uri):
        self.calls.append(("uri", uri))

    def set_experiment(self, name):
        self.calls.append(("experiment", name))

    @contextlib.contextmanager
    def start_run(self, run_name):
        self.calls.append(("run", run_name))
        yield type("Run", (), {"info": type("Info", (), {"run_id": "r1"})()})()

    def log_params(self, p):
        self.calls.append(("params", p))

    def log_metrics(self, m):
        self.calls.append(("metrics", m))

    def set_tags(self, t):
        self.calls.append(("tags", t))

    def log_dict(self, obj, name):
        self.calls.append(("dict", name))


class EvalMlflowTest(unittest.TestCase):
    def setUp(self):
        self._runners = dict(em.RUNNERS)
        em.RUNNERS.update({"extraction": lambda: REC, "extraction_queue": lambda: None, "verdict": lambda: REC, "retrieval": lambda: None, "crag": lambda: REC})

    def tearDown(self):
        em.RUNNERS.clear()
        em.RUNNERS.update(self._runners)

    def test_flatten_keeps_numbers_only(self):
        got = em.flatten({"micro": {"f1": 0.5, "tp": 3, "status": "DEFINED", "ok": True}, "x": None, "구분": {"n": 1}})
        self.assertEqual(got, {"micro.f1": 0.5, "micro.tp": 3.0, "__.n": 1.0})

    def test_logs_params_metrics_tags_and_case_artifacts(self):
        fake = FakeMlflow()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(em.main(["--suite", "extraction", "--tracking-uri", "http://mlflow.test", "--role", "baseline"], mlflow=fake), 0)
        kinds = dict((k, v) for k, v in fake.calls if k in ("uri", "experiment", "tags"))
        self.assertEqual(kinds["uri"], "http://mlflow.test")
        self.assertEqual(kinds["experiment"], em.EXPERIMENT)
        self.assertEqual(kinds["tags"]["baseline_role"], "baseline")
        params = next(v for k, v in fake.calls if k == "params")
        self.assertEqual((params["suite"], params["system_variant"]), ("extraction", "x"))
        self.assertIn("git_sha", params)
        self.assertEqual({v for k, v in fake.calls if k == "dict"}, {"summary.json", "per_case.json"})

    def test_skipped_suite_is_not_logged_and_dry_run_writes_nothing(self):
        fake = FakeMlflow()
        with contextlib.redirect_stdout(io.StringIO()):
            em.main(["--suite", "extraction_queue,verdict"], mlflow=fake)
        self.assertEqual(sum(k == "run" for k, _ in fake.calls), 1)
        fake = FakeMlflow()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            em.main(["--dry-run"], mlflow=fake)
        self.assertEqual(fake.calls, [])
        self.assertIn('"suite": "extraction"', out.getvalue())

    def test_crag_runs_only_when_named(self):
        fake = FakeMlflow()
        with contextlib.redirect_stdout(io.StringIO()):
            em.main([], mlflow=fake)
        self.assertNotIn("crag", [v["suite"] for k, v in fake.calls if k == "params"])
        fake = FakeMlflow()
        with contextlib.redirect_stdout(io.StringIO()):
            em.main(["--suite", "crag"], mlflow=fake)
        self.assertEqual([v["suite"] for k, v in fake.calls if k == "params"], ["crag"])

    def test_label_goes_to_run_name_and_params(self):
        fake = FakeMlflow()
        with contextlib.redirect_stdout(io.StringIO()):
            em.main(["--suite", "extraction", "--label", "kordoc"], mlflow=fake)
        self.assertTrue(next(v for k, v in fake.calls if k == "run").endswith("-kordoc"))
        self.assertEqual(next(v for k, v in fake.calls if k == "params")["label"], "kordoc")

    def test_attachment_engine_reads_latest_extraction_report(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(em.attachment_engine(root), "none")
            ext = root / "data/bizinfo/extracted"
            for name, rep in (("20261124_094715", {"files": 3}),
                              ("20261124_101546", {"files": 4, "engines": {"kordoc": 3, "builtin": 1}, "kordoc_version": "4.25.33"}),
                              ("00_manual_x", {"files": 1})):
                (ext / name).mkdir(parents=True)
                (ext / name / "extraction_report.json").write_text(json.dumps(rep), encoding="utf-8")
            self.assertEqual(em.attachment_engine(root), "kordoc-4.25.33(builtin 1·kordoc 3)")
            (ext / "20261124_101546" / "extraction_report.json").write_text(json.dumps({"files": 4}), encoding="utf-8")
            self.assertEqual(em.attachment_engine(root), "builtin(builtin 4)")

    def test_unknown_suite_is_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            em.main(["--suite", "nope"], mlflow=FakeMlflow())


if __name__ == "__main__":
    unittest.main()
