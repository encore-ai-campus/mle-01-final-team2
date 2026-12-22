#!/usr/bin/env python3
"""Supabase(Postgres) 논리 백업·확인·복원. 절차와 보관 규칙은 docs/guides/RUNBOOK_장애복구_플랜B_v0.1.md 5절.

무엇을 담나
- `public`의 모든 표(새 표가 생겨도 자동으로 들어간다). 단 다시 만들 수 있는 벡터 표(dense_vectors·dense_index_sets)는 뺀다.
  원본이 서버 파일 색인(data/index)이라 `python -m agent.rag.vector_store push`로 다시 채운다.
- `auth.users`·`auth.identities`: 모든 사용자 표가 auth.users(id)를 가리키고, identities가 있어야 Google 로그인이 같은 ID로 이어진다.
  세션·갱신 토큰·일회용 토큰은 넣지 않는다(복원 뒤 다시 로그인).
- Storage 파일(버킷 user-documents)은 담지 않는다. 가장 민감한 서류이고 원본은 사용자에게 있다. 개수만 남겨 무엇이 빠졌는지 알린다.
- `public` 스키마 정의는 참고용(schema_reference.sql)이다. 복원은 저장소의 supabase/migrations로 표를 먼저 만든다.

지키는 것
- 접속 문자열·암호화 키는 환경 변수로만 받고 출력하지 않는다. 평문은 디스크에 쓰지 않는다(메모리 → 암호화 → 파일).
- 개인정보가 들어 있다. git 폴더 안과 CI(GitHub Actions)에서는 실행을 거부한다.
- 행 수와 내용 해시를 덤프와 같은 스냅숏에서 재고, 복원 뒤 대상 DB에서 다시 재서 비교한다. 하나라도 다르면 종료 코드 1.

환경 변수
  SUPABASE_DB_URL        백업할 DB. Supabase는 Session pooler(5432). Transaction pooler(6543)는 스냅숏을 못 잡아 거부한다
  RESTORE_DB_URL         복원할 DB(백업 원본과 같으면 거부)
  BACKUP_ENCRYPTION_KEY  Fernet 키. 만들기: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  BACKUP_DIR             저장 폴더(--out 대신). git 저장소 밖

사용(psycopg 필요: pip install "psycopg[binary]>=3.2,<4". pg_dump·psql이 없으면 Docker 이미지로 돌린다)
  python tools/backup_supabase.py backup --out <폴더> [--keep-days 14]
  python tools/backup_supabase.py verify <파일.tar.gz.fernet>
  python tools/backup_supabase.py restore <파일.tar.gz.fernet> --confirm-target <사용자>@<호스트>

종료 코드: 0 성공, 1 실패(백업·확인·대조), 2 설정 오류나 안전 규칙에 막힘(DB에 쓰지 않음)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

FORMAT = 1
PG_IMAGE = "pgvector/pgvector:pg17"  # pg_dump는 서버와 같거나 높은 버전이어야 한다
REBUILDABLE = ("dense_vectors", "dense_index_sets")
AUTH_TABLES = ("users", "identities")
NAME = re.compile(r"^supabase_(\d{8}T\d{6}Z)\.tar\.gz\.fernet(\.json)?$")
COPY = re.compile(rb'^COPY ("?[\w]+"?)\.("?[\w]+"?) \(.*\) FROM stdin;\r?\n?$')
LOCAL = {"localhost", "127.0.0.1", "::1"}
SESSION = "set timezone='UTC'; set datestyle='ISO, MDY'; set intervalstyle='postgres'; set bytea_output='hex'; set row_security=off"


class Refused(Exception):
    """설정이 잘못됐거나 안전 규칙에 걸림. 아무것도 쓰지 않았다."""


class Failed(Exception):
    """실행했지만 결과를 믿을 수 없음."""


# ------------------------------------------------------------------ 접속·실행
def parse_dsn(url: str | None, name: str) -> dict[str, str]:
    """접속 문자열 → libpq 환경 변수. 명령줄에 비밀번호가 남지 않게 문자열을 그대로 넘기지 않는다."""
    if not url:
        raise Refused(f"환경 변수 {name}이 없습니다.")
    try:
        u = urlsplit(url.strip())
        port = u.port or 5432
    except ValueError:
        raise Refused(f"{name}의 모양이 올바르지 않습니다(값은 출력하지 않음).") from None
    if u.scheme not in ("postgres", "postgresql") or not u.hostname or not u.username:
        raise Refused(f"{name}은 postgresql://사용자:비밀번호@호스트:포트/DB 모양이어야 합니다(값은 출력하지 않음).")
    if port == 6543:
        raise Refused(f"{name}이 Transaction pooler(6543)입니다. Session pooler(5432) 주소를 쓰세요.")
    ssl = parse_qs(u.query).get("sslmode", ["prefer" if u.hostname in LOCAL else "require"])[0]
    return {"PGHOST": u.hostname, "PGPORT": str(port), "PGUSER": unquote(u.username), "PGPASSWORD": unquote(u.password or ""),
            "PGDATABASE": unquote(u.path.lstrip("/")) or "postgres", "PGSSLMODE": ssl}


def same_target(a: Mapping[str, str], b: Mapping[str, str]) -> bool:
    return all(a[k] == b[k] for k in ("PGHOST", "PGPORT", "PGUSER", "PGDATABASE"))


def redact(text: str, pg: Mapping[str, str]) -> str:
    for k in ("PGPASSWORD", "PGUSER", "PGHOST"):
        if pg.get(k):
            text = text.replace(pg[k], "***")
    return text


def client(tool: str, pg: Mapping[str, str], image: str) -> tuple[list[str], dict[str, str]]:
    """pg_dump·psql 실행 명령과 환경. PC에 없으면 Docker로. 비밀 값은 환경 변수 이름만 명령줄에 남는다."""
    env = {**os.environ, **pg}
    if shutil.which(tool):
        return [tool], env
    if not shutil.which("docker"):
        raise Refused(f"{tool}도 docker도 없습니다.")
    if pg["PGHOST"] in LOCAL:
        env["PGHOST"] = "host.docker.internal"
    cmd = ["docker", "run", "--rm", "-i", "--add-host", "host.docker.internal:host-gateway"]
    for k in pg:
        cmd += ["-e", k]
    return [*cmd, image, tool], env


def run_client(tool: str, args: list[str], pg: Mapping[str, str], image: str, stdin: bytes | None = None) -> bytes:
    cmd, env = client(tool, pg, image)
    p = subprocess.run([*cmd, *args], env=env, input=stdin if stdin is not None else b"", capture_output=True, check=False)
    if p.returncode != 0:
        # psql 오류의 DETAIL·CONTEXT에는 행 내용(개인정보)이 섞일 수 있어 첫 오류 줄만 남긴다
        lines = [x for x in p.stderr.decode("utf-8", "replace").splitlines() if re.search(r"error|fatal|오류", x, re.IGNORECASE)]
        raise Failed(f"{tool} 종료 코드 {p.returncode}: {redact(lines[0] if lines else '(메시지 없음)', pg)[:300]}")
    return p.stdout


def connect(pg: Mapping[str, str]):
    try:
        import psycopg
    except ImportError:
        raise Refused('psycopg가 없습니다: pip install "psycopg[binary]>=3.2,<4"') from None
    try:
        return psycopg.connect(host=pg["PGHOST"], port=pg["PGPORT"], user=pg["PGUSER"], password=pg["PGPASSWORD"],
                               dbname=pg["PGDATABASE"], sslmode=pg["PGSSLMODE"], connect_timeout=15, prepare_threshold=None)
    except psycopg.Error as e:
        raise Failed(f"DB 접속 실패({type(e).__name__})") from None


# ------------------------------------------------------------------ 내용 확인
def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def split_name(table: str) -> tuple[str, str]:
    schema, name = table.split(".", 1)
    return schema, name


def list_tables(cur) -> list[str]:
    cur.execute("select table_schema, table_name from information_schema.tables where table_type = 'BASE TABLE' and "
                "(table_schema = 'public' or (table_schema = 'auth' and table_name = any(%s))) order by 1, 2", (list(AUTH_TABLES),))
    return [f"{s}.{t}" for s, t in cur.fetchall() if not (s == "public" and t in REBUILDABLE)]


def list_columns(cur, table: str) -> list[str]:
    cur.execute("select column_name from information_schema.columns where table_schema = %s and table_name = %s "
                "and is_generated = 'NEVER' order by column_name", split_name(table))
    return [r[0] for r in cur.fetchall()]


def fingerprint(cur, table: str, columns: Iterable[str]) -> dict:
    """행 수와 순서에 상관없는 내용 해시. 열을 이름순으로 묶어 열 순서가 달라도 같다."""
    schema, name = split_name(table)
    row = "row(" + ", ".join(ident(c) for c in columns) + ")::text"
    cur.execute(f"select count(*), coalesce(sum(('x' || substr(md5({row}), 1, 15))::bit(60)::bigint), 0)::text "
                f"from {ident(schema)}.{ident(name)}")
    n, h = cur.fetchone()
    return {"rows": n, "hash": h}


def count_copy_rows(sql: bytes) -> dict[str, int]:
    """덤프 파일 안의 COPY 행 수. 파일이 잘렸으면 Failed."""
    out: dict[str, int] = {}
    table = None
    for line in io.BytesIO(sql):
        if table is None:
            if m := COPY.match(line):
                table = ".".join(g.decode().strip('"') for g in m.groups())
                out[table] = out.get(table, 0)
        elif line.rstrip(b"\r\n") == b"\\.":
            table = None
        else:
            out[table] += 1
    if table is not None:
        raise Failed(f"덤프가 {table} 중간에서 끊겼습니다.")
    return out


def diff(expected: Mapping[str, dict], actual: Mapping[str, dict]) -> list[str]:
    out = []
    for t in sorted(set(expected) | set(actual)):
        e, a = expected.get(t), actual.get(t)
        if e is None or a is None:
            out.append(f"{t}: {'기록에 없음' if e is None else '대상에 없음'}")
        elif e["rows"] != a["rows"]:
            out.append(f"{t}: 행 수 {e['rows']} → {a['rows']}")
        elif e.get("hash") != a.get("hash"):
            out.append(f"{t}: 행 수는 같지만 내용이 다름")
    return out


# ------------------------------------------------------------------ 파일
def fernet(env: Mapping[str, str]):
    from cryptography.fernet import Fernet

    try:
        return Fernet(env.get("BACKUP_ENCRYPTION_KEY", "").encode())
    except ValueError:
        raise Refused("BACKUP_ENCRYPTION_KEY가 없거나 Fernet 키가 아닙니다(값은 출력하지 않음).") from None


def check_out_dir(path: Path, env: Mapping[str, str]) -> Path:
    if env.get("GITHUB_ACTIONS") or env.get("CI"):
        raise Refused("CI에서는 돌리지 않습니다. 공개 저장소라 산출물로 개인정보가 샐 수 있습니다.")
    path = path.expanduser().resolve()
    if any((p / ".git").exists() for p in (path, *path.parents)):
        raise Refused("저장 폴더가 git 저장소 안입니다. 저장소 밖의 비공개 폴더를 쓰세요.")
    return path


def pack(files: Mapping[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def load(path: Path, env: Mapping[str, str]) -> tuple[dict, bytes]:
    """암호를 풀고 (manifest, data.sql)을 돌려준다. 파일 해시와 COPY 행 수가 기록과 다르면 Failed."""
    from cryptography.fernet import InvalidToken

    key = fernet(env)
    try:
        blob = path.read_bytes()
    except OSError as e:
        raise Refused(f"백업 파일을 읽지 못했습니다({type(e).__name__}).") from None
    try:
        with tarfile.open(fileobj=io.BytesIO(key.decrypt(blob)), mode="r:gz") as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
        manifest, sql = json.loads(files["manifest.json"]), files["data.sql"]
    except InvalidToken:
        raise Failed("복호화 실패: 키가 다르거나 파일이 손상됐습니다.") from None
    except (KeyError, ValueError, OSError, tarfile.TarError) as e:
        raise Failed(f"백업 파일 구조가 깨졌습니다({type(e).__name__}).") from None
    if manifest.get("format") != FORMAT:
        raise Failed(f"모르는 백업 형식입니다: {manifest.get('format')}")
    if hashlib.sha256(sql).hexdigest() != manifest["data_sha256"]:
        raise Failed("data.sql 해시가 기록과 다릅니다.")
    check_counts(manifest["tables"], sql)
    return manifest, sql


def check_counts(tables: Mapping[str, dict], sql: bytes) -> None:
    found = {t: {"rows": n} for t, n in count_copy_rows(sql).items()}
    if bad := diff({t: {"rows": v["rows"]} for t, v in tables.items()}, found):
        raise Failed("덤프 행 수가 DB와 다릅니다: " + "; ".join(bad))


def prune(folder: Path, keep_days: int, now: datetime) -> list[str]:
    """이 도구가 만든 이름의 파일만, 보관 기간이 지난 것을 지운다. 백업이 성공한 뒤에만 부른다."""
    gone = []
    for p in sorted(folder.iterdir()):
        m = NAME.match(p.name)
        if m and now - datetime.strptime(m[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC) > timedelta(days=keep_days):
            p.unlink()
            gone.append(p.name)
    return gone


# ------------------------------------------------------------------ 명령
def backup(out: Path, keep_days: int, image: str, env: Mapping[str, str]) -> dict:
    folder = check_out_dir(out, env)
    pg, key = parse_dsn(env.get("SUPABASE_DB_URL"), "SUPABASE_DB_URL"), fernet(env)
    t0, now = time.monotonic(), datetime.now(UTC)
    with connect(pg) as conn, conn.cursor() as cur:
        cur.execute(SESSION)
        conn.commit()
        cur.execute("set transaction isolation level repeatable read read only")
        cur.execute("select pg_export_snapshot(), current_setting('server_version')")
        snapshot, version = cur.fetchone()
        tables = list_tables(cur)
        if not any(t.startswith("public.") for t in tables):
            raise Failed("public에 표가 없습니다. 접속한 DB가 맞는지 확인하세요.")
        prints = {}
        for t in tables:
            cols = list_columns(cur, t)
            prints[t] = {**fingerprint(cur, t, cols), "columns": cols}
        storage = {}
        cur.execute("select to_regclass('storage.objects')")
        if cur.fetchone()[0]:
            cur.execute("select bucket_id, count(*) from storage.objects group by 1 order by 1")
            storage = dict(cur.fetchall())
        # 같은 스냅숏으로 떠야 위에서 센 값과 정확히 맞는다. 그래서 이 연결을 덤프가 끝날 때까지 잡아 둔다
        common = ["--no-owner", "--no-privileges", f"--snapshot={snapshot}"]
        auth = [f"--table={t}" for t in tables if t.startswith("auth.")]
        sql = run_client("pg_dump", ["--data-only", *common, *auth], pg, image) if auth else b""
        skip = [f"--exclude-table=public.{t}" for t in REBUILDABLE]
        sql += run_client("pg_dump", ["--data-only", "--schema=public", *skip, *common], pg, image)
        schema = run_client("pg_dump", ["--schema-only", "--schema=public", *common], pg, image)
    check_counts(prints, sql)
    manifest = {"format": FORMAT, "created_at": now.isoformat(timespec="seconds"), "server_version": version,
                "data_sha256": hashlib.sha256(sql).hexdigest(), "tables": prints,
                "not_included": {"rebuildable": list(REBUILDABLE), "storage_objects": storage}}
    blob = key.encrypt(pack({"manifest.json": json.dumps(manifest, ensure_ascii=False, indent=1).encode(),
                             "data.sql": sql, "schema_reference.sql": schema}))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"supabase_{now:%Y%m%dT%H%M%SZ}.tar.gz.fernet"
    tmp = path.with_suffix(".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
        load(tmp, env)  # 디스크에 쓴 파일을 다시 읽어 확인한 뒤에만 정식 이름을 준다
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    summary = {"file": path.name, "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob),
               "rows": {t: v["rows"] for t, v in prints.items()}, "storage_objects_not_included": storage,
               "seconds": round(time.monotonic() - t0, 1)}
    path.with_name(path.name + ".json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**summary, "pruned": prune(folder, keep_days, now)}


def restore(path: Path, confirm: str, image: str, env: Mapping[str, str]) -> dict:
    pg = parse_dsn(env.get("RESTORE_DB_URL"), "RESTORE_DB_URL")
    if env.get("SUPABASE_DB_URL") and same_target(pg, parse_dsn(env["SUPABASE_DB_URL"], "SUPABASE_DB_URL")):
        raise Refused("RESTORE_DB_URL이 백업 원본(SUPABASE_DB_URL)과 같습니다. 새 DB에 복원하세요.")
    if confirm != f"{pg['PGUSER']}@{pg['PGHOST']}":  # Supabase pooler는 프로젝트끼리 호스트가 같아 사용자까지 본다
        raise Refused("--confirm-target이 RESTORE_DB_URL의 사용자@호스트와 다릅니다.")
    t0 = time.monotonic()
    manifest, sql = load(path, env)
    want = manifest["tables"]
    with connect(pg) as conn, conn.cursor() as cur:
        cur.execute(SESSION)
        for t, v in want.items():
            missing = set(v["columns"]) - set(list_columns(cur, t))
            if missing:
                raise Refused(f"대상에 {t}의 열이 없습니다: {sorted(missing)}. supabase/migrations를 먼저 적용하세요.")
            cur.execute(f"select exists (select 1 from {'.'.join(ident(x) for x in split_name(t))})")
            if cur.fetchone()[0]:
                raise Refused(f"대상 표 {t}가 비어 있지 않습니다. 빈 DB에만 복원합니다(일부 행만 되살릴 때도 옆 DB에 복원한 뒤 옮긴다).")
    # 트리거를 끄고 한 트랜잭션으로 넣는다(가입 트리거가 profiles를 먼저 만들거나 updated_at이 바뀌지 않게). 실패하면 모두 취소
    run_client("psql", ["-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-f", "-"], pg, image,
               stdin=b"set session_replication_role = replica;\n" + sql)
    with connect(pg) as conn, conn.cursor() as cur:
        cur.execute(SESSION)
        got = {t: fingerprint(cur, t, v["columns"]) for t, v in want.items()}
    if bad := diff(want, got):
        raise Failed("복원한 내용이 백업과 다릅니다: " + "; ".join(bad))
    return {"tables": len(want), "rows": sum(v["rows"] for v in want.values()), "backup_created_at": manifest["created_at"],
            "not_included": manifest["not_included"], "seconds": round(time.monotonic() - t0, 1)}


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup", help="DB를 암호화한 파일로 백업한다(DB는 읽기만)")
    b.add_argument("--out", type=Path, default=env.get("BACKUP_DIR"), help="저장 폴더(git 저장소 밖). 기본 BACKUP_DIR")
    b.add_argument("--keep-days", type=int, default=14, help="성공한 뒤 이보다 오래된 백업을 지운다(기본 14일)")
    v = sub.add_parser("verify", help="DB 없이 파일만 확인한다")
    r = sub.add_parser("restore", help="마이그레이션만 적용한 빈 DB에 복원하고 대조한다")
    r.add_argument("--confirm-target", required=True, help="복원 대상을 다시 적는다: 사용자@호스트")
    for p in (v, r):
        p.add_argument("file", type=Path)
    for p in (b, r):
        p.add_argument("--pg-image", default=PG_IMAGE, help=f"pg_dump·psql이 PC에 없을 때 쓸 이미지(기본 {PG_IMAGE})")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "backup":
            if not a.out:
                raise Refused("--out이나 BACKUP_DIR이 필요합니다.")
            if a.keep_days < 1:
                raise Refused("--keep-days는 1 이상이어야 합니다.")
            res = backup(Path(a.out), a.keep_days, a.pg_image, env)
        elif a.cmd == "verify":
            m, _ = load(a.file, env)
            res = {"created_at": m["created_at"], "rows": {t: x["rows"] for t, x in m["tables"].items()}}
        else:
            res = restore(a.file, a.confirm_target, a.pg_image, env)
    except Refused as e:
        print(f"멈춤: {e}", file=sys.stderr)
        return 2
    except Failed as e:
        print(f"실패: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 — 예외 글에 접속 정보나 행 내용이 섞일 수 있어 종류만 남긴다
        print(f"실패: 예상하지 못한 오류({type(e).__name__})", file=sys.stderr)
        return 1
    print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
