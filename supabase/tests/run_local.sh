#!/usr/bin/env bash
# Supabase 시스템 표 마이그레이션을 로컬 Postgres(pgvector)에서 시험한다. 실제 Supabase에는 닿지 않는다.
# 실행: bash supabase/tests/run_local.sh   (docker 필요)
set -euo pipefail
cd "$(dirname "$0")/.."
NAME=jiwongak-sqltest
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" -e POSTGRES_PASSWORD=test pgvector/pgvector:pg16 >/dev/null
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
for _ in $(seq 1 30); do
  if docker exec "$NAME" pg_isready -U postgres -q 2>/dev/null; then break; fi
  sleep 1
done
sleep 2
run() { docker exec -i -e PGOPTIONS="-c client_min_messages=warning" "$NAME" psql -U postgres -v ON_ERROR_STOP=1 -q "$@"; }
run < tests/00_supabase_stub.sql
for f in migrations/*.sql; do
  echo "== $f (1회)"; run < "$f"
  echo "== $f (2회, 다시 실행)"; run < "$f"
done
docker exec -i "$NAME" psql -U postgres -v ON_ERROR_STOP=1 -q -o /dev/null < tests/10_rls_checks.sql 2>&1 | grep -E "OK|FAIL|ERROR|PASSED"
