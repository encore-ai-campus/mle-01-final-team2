#!/usr/bin/env bash
# 백업·복원 실습: 가짜 행 → 백업 → 원본 DB 삭제 → 새 DB에 복원 → 행 대조. 로컬 Docker만 쓰고 실제 Supabase에는 닿지 않는다.
# 실행: PY=<psycopg·cryptography가 있는 python> bash supabase/tests/run_backup_drill.sh
# 도구(tools/backup_supabase.py)의 해시와 별개로 psql이 뽑은 행 전체의 md5도 비교한다.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY=${PY:-python}
NAME=jiwongak-backupdrill
PORT=${PORT:-55439}
IMAGE=pgvector/pgvector:pg17
docker rm -f -v "$NAME" >/dev/null 2>&1 || true
OUT=$(mktemp -d)
trap 'docker rm -f -v "$NAME" >/dev/null 2>&1 || true; rm -rf "$OUT"' EXIT
now() { "$PY" -c 'import time; print(time.time())'; }
took() { "$PY" -c "print(f'   {$2 - $1:.1f}초')"; }
fail() { echo "FAIL: $1"; exit 1; }

docker run -d --name "$NAME" -e POSTGRES_PASSWORD=drill -p "127.0.0.1:$PORT:5432" "$IMAGE" >/dev/null
# 첫 초기화 때 임시 서버가 잠깐 떴다 내려가므로 TCP로 확인한다
for _ in $(seq 1 60); do docker exec "$NAME" pg_isready -h 127.0.0.1 -U postgres -q 2>/dev/null && break; sleep 1; done
sql() { local db=$1; shift; docker exec -i -e PGOPTIONS="-c client_min_messages=warning" "$NAME" psql -U postgres -d "$db" -v ON_ERROR_STOP=1 -qAt "$@"; }
schema() {
  sql postgres -c "create database $1"
  { cat supabase/tests/00_supabase_stub.sql
    echo "create table auth.identities (id uuid primary key, user_id uuid references auth.users(id) on delete cascade, provider text, provider_id text);"
    cat supabase/migrations/*.sql; } | sql "$1" >/dev/null
}
TABLES="auth.users auth.identities $(ls supabase/migrations/*.sql | xargs grep -ho 'create table if not exists public\.[a-z_]*' | awk '{print $NF}' | grep -v dense_ | sort | tr '\n' ' ')"
snapshot() { for t in $TABLES; do echo "$t $(sql "$1" -c "set timezone='UTC'; select count(*), md5(string_agg(x::text, '|' order by x::text)) from $t x")"; done; }

echo "1) 원본 DB와 가짜 행"; schema src; sql src < supabase/tests/20_fake_rows.sql >/dev/null; snapshot src > "$OUT/before"; cat "$OUT/before" | cut -c1-60
export BACKUP_ENCRYPTION_KEY; BACKUP_ENCRYPTION_KEY=$("$PY" -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
dsn() { echo "postgresql://postgres:drill@127.0.0.1:$PORT/$1"; }
tool() { "$PY" tools/backup_supabase.py "$@"; }

echo "2) 백업"; a=$(now); SUPABASE_DB_URL=$(dsn src) tool backup --out "$OUT/b" > "$OUT/log" || { cat "$OUT/log"; fail 백업; }; took "$a" "$(now)"
FILE=$(ls "$OUT"/b/*.fernet); echo "   $(wc -c < "$FILE") bytes"
if grep -qa "user1@test.local" "$FILE" "$FILE.json"; then fail "암호화되지 않은 값이 보인다"; fi
tool verify "$FILE" >/dev/null || fail "파일 확인"

echo "3) 사고: 원본 DB를 통째로 지운다"; sql postgres -c "drop database src with (force)"

echo "4) 새 DB에 마이그레이션 → 복원"; a=$(now); schema dst
RESTORE_DB_URL=$(dsn dst) tool restore "$FILE" --confirm-target postgres@127.0.0.1 > "$OUT/log" || { cat "$OUT/log"; fail 복원; }; took "$a" "$(now)"

echo "5) 대조"; snapshot dst > "$OUT/after"; diff "$OUT/before" "$OUT/after" || fail "행이 다르다"
echo "   표 $(wc -l < "$OUT/after")개의 행 수와 내용이 같다"
[ "$(sql dst -c 'select count(*) from public.dense_vectors')" = 0 ] || fail "벡터 표는 비어 있어야 한다"
if sql dst -c "delete from public.audit_logs" 2>/dev/null; then fail "복원 뒤 감사 로그가 지워졌다"; fi
[ "$(sql dst -c "insert into auth.users values ('00000000-0000-0000-0000-0000000009ff','new@test.local'); select count(*) from public.profiles where user_id = '00000000-0000-0000-0000-0000000009ff'")" = 1 ] || fail "가입 트리거가 돌지 않는다"
echo "   감사 로그 삭제 차단·가입 트리거 정상"

echo "6) 막혀야 하는 것"
expect() { local want=$1 what=$2 got=0; shift 2; "$@" >/dev/null 2>&1 || got=$?; [ "$got" = "$want" ] || fail "$what: 종료 코드 $got(기대 $want)"; echo "   OK($want) $what"; }
expect 2 "비어 있지 않은 DB에 복원" env RESTORE_DB_URL="$(dsn dst)" "$PY" tools/backup_supabase.py restore "$FILE" --confirm-target postgres@127.0.0.1
expect 2 "원본과 같은 DB에 복원" env SUPABASE_DB_URL="$(dsn dst)" RESTORE_DB_URL="$(dsn dst)" "$PY" tools/backup_supabase.py restore "$FILE" --confirm-target postgres@127.0.0.1
sql postgres -c "create database blank"
expect 2 "마이그레이션 전 DB에 복원" env RESTORE_DB_URL="$(dsn blank)" "$PY" tools/backup_supabase.py restore "$FILE" --confirm-target postgres@127.0.0.1
head -c 5000 "$FILE" > "$OUT/cut.fernet"; expect 1 "잘린 파일" "$PY" tools/backup_supabase.py verify "$OUT/cut.fernet"
expect 1 "없는 DB 백업" env SUPABASE_DB_URL="$(dsn nope)" "$PY" tools/backup_supabase.py backup --out "$OUT/b"
[ "$(ls "$OUT/b" | wc -l)" = 2 ] || fail "실패한 백업이 파일을 남겼다"
echo "BACKUP DRILL PASSED"
