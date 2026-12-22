"""백업 도구(tools/backup_supabase.py)의 안전 규칙과 파일 확인 시험. DB·Docker·네트워크 없이 돈다.

실제 Postgres 왕복은 supabase/tests/run_backup_drill.sh가 한다.
실행: python -m unittest tools.test_backup_supabase -v
"""
import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import backup_supabase as B

SQL = (b"SET statement_timeout = 0;\n"
       b"COPY auth.users (id, email) FROM stdin;\nu1\ta@test.local\nu2\tb@test.local\n\\.\n\n"
       b'COPY public."user_conditions" (id, name) FROM stdin;\n1\tline\\nbreak\n\\.\n'
       b"COPY public.messages (id) FROM stdin;\n\\.\n")
ROWS = {"auth.users": 2, "public.user_conditions": 1, "public.messages": 0}
KEY = Fernet.generate_key().decode()
ENV = {"BACKUP_ENCRYPTION_KEY": KEY}
SECRET = "p@ss-unit-test"
DSN = "postgresql://postgres.abc:p%40ss-unit-test@pooler.example.test:5432/postgres"


def write_backup(folder: Path, sql: bytes = SQL, rows=None, sha: str | None = None) -> Path:
    m = {"format": B.FORMAT, "created_at": "2026-12-22T00:00:00+00:00", "data_sha256": sha or hashlib.sha256(sql).hexdigest(),
         "tables": {t: {"rows": n, "hash": "0", "columns": ["id"]} for t, n in (rows or ROWS).items()}, "not_included": {}}
    p = folder / "supabase_20261222T000000Z.tar.gz.fernet"
    p.write_bytes(Fernet(KEY).encrypt(B.pack({"manifest.json": json.dumps(m).encode(), "data.sql": sql})))
    return p


def run(argv, env):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = B.main(argv, env)
    return rc, out.getvalue() + err.getvalue()


class DsnTests(unittest.TestCase):
    def test_parses_and_requires_ssl_for_remote(self):
        pg = B.parse_dsn(DSN, "X")
        self.assertEqual((pg["PGPASSWORD"], pg["PGUSER"], pg["PGSSLMODE"]), (SECRET, "postgres.abc", "require"))
        self.assertEqual(B.parse_dsn("postgresql://u:p@localhost/db", "X")["PGSSLMODE"], "prefer")

    def test_refuses_transaction_pooler_and_bad_urls_without_echo(self):
        for bad in (DSN.replace("5432", "6543"), "mysql://u:" + SECRET + "@h/db", "postgresql://u:" + SECRET + "@h:notaport/db", "", None):
            with self.assertRaises(B.Refused) as c:
                B.parse_dsn(bad, "SUPABASE_DB_URL")
            self.assertNotIn(SECRET, str(c.exception))

    def test_password_is_not_on_command_line(self):
        with mock.patch.object(B.shutil, "which", lambda t: "docker" if t == "docker" else None):
            cmd, env = B.client("pg_dump", B.parse_dsn(DSN, "X"), "img")
        self.assertNotIn(SECRET, " ".join(cmd))
        self.assertEqual(env["PGPASSWORD"], SECRET)

    def test_client_error_hides_secrets_and_row_values(self):
        err = f"psql: FATAL: password {SECRET} for postgres.abc at pooler.example.test\nDETAIL: Key (email)=(a@test.local) error".encode()
        with mock.patch.object(B.shutil, "which", lambda t: t), \
                mock.patch.object(B.subprocess, "run", return_value=subprocess.CompletedProcess([], 3, b"", err)), \
                self.assertRaises(B.Failed) as c:
            B.run_client("psql", [], B.parse_dsn(DSN, "X"), "img")
        for s in (SECRET, "postgres.abc", "pooler.example.test", "a@test.local"):
            self.assertNotIn(s, str(c.exception))


class ContentTests(unittest.TestCase):
    def test_counts_rows(self):
        self.assertEqual(B.count_copy_rows(SQL), ROWS)

    def test_truncated_dump_fails(self):
        with self.assertRaises(B.Failed):
            B.count_copy_rows(SQL[:SQL.index(b"u2")])

    def test_diff_reports_rows_content_and_missing(self):
        a = {"t1": {"rows": 1, "hash": "a"}, "t2": {"rows": 1, "hash": "a"}, "t3": {"rows": 1, "hash": "a"}}
        self.assertEqual(B.diff(a, a), [])
        self.assertEqual(len(B.diff(a, {"t1": {"rows": 2, "hash": "a"}, "t2": {"rows": 1, "hash": "b"}})), 3)


class FileTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def test_verify_ok(self):
        rc, out = run(["verify", str(write_backup(self.dir))], ENV)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("a@test.local", out)

    def test_verify_fails_on_wrong_key_damage_and_mismatch(self):
        p = write_backup(self.dir)
        self.assertEqual(run(["verify", str(p)], {"BACKUP_ENCRYPTION_KEY": Fernet.generate_key().decode()})[0], 1)
        p.write_bytes(p.read_bytes()[:-20])
        self.assertEqual(run(["verify", str(p)], ENV)[0], 1)
        self.assertEqual(run(["verify", str(write_backup(self.dir, rows={**ROWS, "auth.users": 3}))], ENV)[0], 1)
        self.assertEqual(run(["verify", str(write_backup(self.dir, sha="0" * 64))], ENV)[0], 1)

    def test_missing_key_is_refused(self):
        self.assertEqual(run(["verify", str(write_backup(self.dir))], {})[0], 2)

    def test_backup_refuses_git_folder_and_ci(self):
        env = {**ENV, "SUPABASE_DB_URL": DSN}
        with mock.patch.object(B, "connect", side_effect=AssertionError("DB에 닿으면 안 된다")):
            self.assertEqual(run(["backup", "--out", str(ROOT / "data" / "x")], env)[0], 2)
            self.assertEqual(run(["backup", "--out", str(self.dir)], {**env, "GITHUB_ACTIONS": "true"})[0], 2)

    def test_restore_refuses_source_and_wrong_target(self):
        p = str(write_backup(self.dir))
        env = {**ENV, "RESTORE_DB_URL": DSN}
        with mock.patch.object(B, "connect", side_effect=AssertionError("DB에 닿으면 안 된다")):
            rc, out = run(["restore", p, "--confirm-target", "postgres.abc@pooler.example.test"], {**env, "SUPABASE_DB_URL": DSN})
            self.assertEqual(rc, 2)
            self.assertNotIn(SECRET, out)
            self.assertEqual(run(["restore", p, "--confirm-target", "postgres.other@pooler.example.test"], env)[0], 2)

    def test_unexpected_error_prints_type_only(self):
        with mock.patch.object(B, "load", side_effect=RuntimeError(SECRET)):
            rc, out = run(["verify", "x"], ENV)
        self.assertEqual(rc, 1)
        self.assertNotIn(SECRET, out)

    def test_prune_only_touches_own_old_files(self):
        old, new = "supabase_20261201T000000Z.tar.gz.fernet", "supabase_20261221T000000Z.tar.gz.fernet"
        for n in (old, old + ".json", new, "notes.txt", "supabase_old.sql"):
            (self.dir / n).write_text("x")
        self.assertEqual(B.prune(self.dir, 14, datetime(2026, 12, 22, tzinfo=UTC)), [old, old + ".json"])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["notes.txt", new, "supabase_old.sql"])


if __name__ == "__main__":
    unittest.main()
