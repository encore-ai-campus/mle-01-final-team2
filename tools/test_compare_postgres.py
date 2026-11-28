"""서버형 SQL 비교(tools/graphrag/compare_postgres.py)의 순수 부분 시험. PostgreSQL 없이 돈다.

실행: python -m unittest tools.test_compare_postgres -v
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from graphrag import compare_neo4j as cn  # noqa: E402
from graphrag import compare_postgres as cp  # noqa: E402


class PostgresCompareTests(unittest.TestCase):
    def test_sql_is_same_except_parameter_style(self):
        for name, src in (("A", cn.SQL_A), ("A2", cn.SQL_A2), ("A3", cn.SQL_A3)):
            self.assertNotIn(":u", cp.ARMS[name])
            self.assertEqual(cp.ARMS[name].replace("%(u)s", ":u"), src)

    def test_only_local_hosts(self):
        cp.check_local("postgresql://bench:bench@localhost:15432/bench")
        cp.check_local("postgresql://bench:bench@127.0.0.1:15432/bench")
        with self.assertRaises(SystemExit):
            cp.check_local("postgresql://u:p@db.abcd.supabase.co:5432/postgres")

    def test_split_rows(self):
        self.assertEqual(cp.split_rows([("N1", "SAT"), ("N1", "UNK"), ("N2", "UNK")]), ({"N1"}, {"N2"}))

    def test_align_with_cleaned_drops_graph_only_conditions(self):
        cleaned = {"notices": [{"notice_id": "N1", "conditions": [{"attribute": "region", "value": {"concept_id": "R:1"}}]},
                               {"notice_id": "N2", "conditions": [{"attribute": "region", "value": {"concept_id": "R:9"}}]},
                               {"notice_id": "N3", "conditions": []}]}
        keep, cond, dropped = cn.align_with_cleaned({"N1": "R:1", "N2": "R:2", "N3": "R:3", "N4": "R:4"}, cleaned)
        self.assertEqual(keep, {"N1": "R:1"})
        self.assertEqual(set(cond), {"N1"})
        self.assertEqual(dropped, ["N2", "N3", "N4"])


if __name__ == "__main__":
    unittest.main()
