#!/usr/bin/env python3
"""무료 등급 DB 일시 정지 방지용 읽기 질의. GitHub Actions `db-keepalive`가 하루 한 번 돌린다.

- Supabase Free는 7일 동안 DB 활동이 적으면 멈추고, Aura Free도 오래 쓰지 않으면 멈춘다(docs/guides/GUIDE_배포점검_v0.1.md §7).
- **읽기만 한다.** Supabase는 `ingest_runs`(개인 정보 없는 수집 기록 표)에서 id 1개, Aura는 Notice 건수 1번.
- 비밀 값이 없으면 그 대상은 건너뛴다(SKIPPED). 계정 이전 전에도 작업이 실패로 남지 않게 하려는 것이다.
- 출력에는 대상 이름·상태·걸린 시간만 남긴다. 주소·키·응답 본문은 찍지 않는다.

환경 변수: SUPABASE_URL, SUPABASE_SECRET_KEY / NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD, (NEO4J_DATABASE)
사용: python tools/keepalive_ping.py            # 실패한 대상이 있으면 종료 코드 1
"""
from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable, Mapping

SUPABASE_KEYS = ("SUPABASE_URL", "SUPABASE_SECRET_KEY")
NEO4J_KEYS = ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD")


def ping_supabase(env: Mapping[str, str], get=None) -> None:
    if get is None:
        import httpx

        get = httpx.get
    key = env["SUPABASE_SECRET_KEY"]
    # 대시보드의 REST 주소(…/rest/v1/)를 그대로 넣어도 기본 주소만 쓴다(api/core/config.py와 같은 규칙). 안 그러면 /rest/v1/rest/v1 → 404
    base = re.sub(r"/(rest|auth)/v1/?$", "", env["SUPABASE_URL"].strip()).rstrip("/")
    r = get(base + "/rest/v1/ingest_runs",
            params={"select": "id", "limit": "1"},
            headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=30)
    r.raise_for_status()


def ping_neo4j(env: Mapping[str, str], driver_factory=None) -> None:
    if driver_factory is None:
        from neo4j import GraphDatabase

        driver_factory = GraphDatabase.driver
    with driver_factory(env["NEO4J_URI"], auth=(env["NEO4J_USERNAME"], env["NEO4J_PASSWORD"])) as d:
        d.execute_query("MATCH (n:Notice) RETURN count(n) AS c", database_=env.get("NEO4J_DATABASE") or None)


def run(env: Mapping[str, str], targets: dict[str, tuple[tuple[str, ...], Callable]] | None = None) -> list[dict]:
    targets = targets or {"supabase": (SUPABASE_KEYS, ping_supabase), "aura": (NEO4J_KEYS, ping_neo4j)}
    out = []
    for name, (keys, fn) in targets.items():
        if not all(env.get(k) for k in keys):
            out.append({"target": name, "status": "SKIPPED"})
            continue
        t = time.perf_counter()
        try:
            fn(env)
            out.append({"target": name, "status": "OK", "ms": round((time.perf_counter() - t) * 1000)})
        except Exception as e:  # noqa: BLE001 — 한 대상의 실패가 다른 대상 확인을 막지 않게 한다
            out.append({"target": name, "status": "FAILED", "error": type(e).__name__})  # 메시지에 주소가 섞일 수 있어 이름만
    return out


def main() -> int:
    results = run(os.environ)
    for r in results:
        print(r["target"], r["status"], r.get("ms", r.get("error", "")))
    return 1 if any(r["status"] == "FAILED" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
