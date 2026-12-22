"""Supabase REST(PostgREST)를 서비스 키로 부르는 작은 클라이언트. 서버·도구 전용이다(서비스 키는 RLS를 건너뛴다).

- 키·주소를 로그에 남기지 않는다. 오류는 상태 코드와 PostgREST 오류 코드만 올린다(본문에 값이 섞일 수 있다).
- 1,000행 상한(PostgREST 기본 max-rows)을 넘는 표는 Range 헤더로 나눠 읽는다.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

PAGE = 1000


class SupabaseError(RuntimeError):
    def __init__(self, status: int, code: str | None, table: str):
        super().__init__(f"supabase {table}: HTTP {status} {code or ''}".strip())
        self.status, self.code, self.table = status, code, table


def base_url(url: str) -> str:
    """대시보드의 REST 주소(…/rest/v1/)를 넣어도 기본 주소만 쓴다(api/core/config.py와 같은 규칙)."""
    return re.sub(r"/(rest|auth)/v1/?$", "", url.strip()).rstrip("/")


class SupabaseRest:
    def __init__(self, url: str, key: str, client: Any = None, timeout: float = 30):
        if client is None:
            import httpx

            client = httpx.Client(timeout=timeout)
        try:
            from ..core.dependency_metrics import CountedClient  # 실패 지표(jiwongak_dependency_calls_total). 결과·예외는 그대로다

            client = CountedClient(client)
        except ImportError:  # prometheus-client가 없는 도구 환경
            pass
        self._c = client
        self._base = base_url(url) + "/rest/v1/"
        self._h = {"apikey": key, "Authorization": f"Bearer {key}"}

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> SupabaseRest | None:
        url, key = (env.get("SUPABASE_URL") or "").strip(), (env.get("SUPABASE_SECRET_KEY") or "").strip()
        return cls(url, key) if url and key else None

    def _check(self, r, table: str):
        if r.status_code >= 300:
            code = None
            try:
                code = (r.json() or {}).get("code")
            except ValueError:
                pass
            raise SupabaseError(r.status_code, code, table)
        return r

    def select(self, table: str, columns: str = "*", filters: Mapping[str, str] | None = None, order: str | None = None,
               limit: int | None = None) -> list[dict]:
        params = {"select": columns, **(filters or {})}
        if order:
            params["order"] = order
        out: list[dict] = []
        start = 0
        while True:
            end = start + PAGE - 1 if limit is None else min(start + PAGE, limit) - 1
            r = self._check(self._c.get(self._base + table, params=params, headers={**self._h, "Range": f"{start}-{end}"}), table)
            rows = r.json()
            out.extend(rows)
            if len(rows) < end - start + 1 or (limit is not None and len(out) >= limit):
                return out
            start = end + 1

    def insert(self, table: str, rows: list[dict], returning: bool = False) -> list[dict]:
        if not rows:
            return []
        h = {**self._h, "Prefer": "return=representation" if returning else "return=minimal"}
        r = self._check(self._c.post(self._base + table, json=rows, headers=h), table)
        return r.json() if returning else []

    def update(self, table: str, filters: Mapping[str, str], values: dict, returning: bool = True) -> list[dict]:
        h = {**self._h, "Prefer": "return=representation" if returning else "return=minimal"}
        r = self._check(self._c.patch(self._base + table, params=dict(filters), json=values, headers=h), table)
        return r.json() if returning else []

    def upsert(self, table: str, rows: list[dict], on_conflict: str, ignore_duplicates: bool = False,
               returning: bool = False) -> list[dict]:
        """기본 키·고유 키(on_conflict)가 같으면 덮어쓴다(ignore_duplicates면 그대로 둔다)."""
        if not rows:
            return []
        res = "ignore-duplicates" if ignore_duplicates else "merge-duplicates"
        h = {**self._h, "Prefer": f"resolution={res},return={'representation' if returning else 'minimal'}"}
        r = self._check(self._c.post(self._base + table, params={"on_conflict": on_conflict}, json=rows, headers=h), table)
        return r.json() if returning else []

    def delete(self, table: str, filters: Mapping[str, str]) -> None:
        """조건 없는 삭제(표 전체)는 막는다."""
        if not filters:
            raise ValueError("delete needs filters")
        self._check(self._c.delete(self._base + table, params=dict(filters), headers={**self._h, "Prefer": "return=minimal"}), table)


def chunks(rows: list[dict], n: int) -> list[list[dict]]:
    return [rows[i:i + n] for i in range(0, len(rows), n)]


def quiet(fn: Callable[[], Any], default: Any = None) -> Any:
    """읽기 전용 화면용: Supabase가 없거나 실패하면 기본값(화면은 그 칸만 비운다)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default
