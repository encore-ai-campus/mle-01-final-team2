"""Supabase REST(PostgREST)를 서비스 키로 부르는 작은 클라이언트. 서버·도구 전용이다(서비스 키는 RLS를 건너뛴다).

- 키·주소를 로그에 남기지 않는다. 오류는 상태 코드와 PostgREST 오류 코드만 올린다(본문에 값이 섞일 수 있다).
- 전송 오류(연결 실패·시간 초과·끊김)와 깨진 본문도 SupabaseError의 한 종류(SupabaseUnavailable)로 올린다. httpx 오류는 OSError가 아니라서
  부르는 쪽이 따로 잡지 않으면 500이 됐다(2026-12-22). 어떤 요청도 자동으로 다시 보내지 않는다(중복 쓰기 방지).
- 쓰기가 됐는지 알 수 없는 실패(보낸 뒤 시간 초과·끊김, 앞단 502·504 등)는 `uncertain=True`다. 부르는 쪽은 성공으로 답하지 않는다.
- 1,000행 상한(PostgREST 기본 max-rows)을 넘는 표는 Range 헤더로 나눠 읽는다.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

PAGE = 1000
# 앞단(Cloudflare·게이트웨이)이 뒤쪽 답을 못 받았을 때의 상태 코드. 쓰기가 뒤에서 끝났을 수 있다
GATEWAY_STATUS = {502, 504, 520, 522, 524}


class SupabaseError(RuntimeError):
    def __init__(self, status: int, code: str | None, table: str, uncertain: bool = False):
        super().__init__(f"supabase {table}: HTTP {status} {code or ''}".strip())
        self.status, self.code, self.table, self.uncertain = status, code, table, uncertain


class SupabaseUnavailable(SupabaseError):
    """답을 받지 못했거나 읽을 수 없다. status는 0(받지 못함) 또는 받은 상태 코드, code는 오류 종류 이름(주소·값은 넣지 않는다)."""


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

    def _send(self, method: str, table: str, **kw):
        """요청 한 번. 전송 오류를 SupabaseUnavailable로 바꾼다."""
        import httpx

        write = method != "get"
        try:
            r = getattr(self._c, method)(self._base + table, **kw)
        except (httpx.RequestError, OSError) as e:
            # 연결 전에 실패한 것만 "쓰지 않았다"고 확신할 수 있다
            not_sent = isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, ConnectionRefusedError))
            raise SupabaseUnavailable(0, type(e).__name__, table, uncertain=write and not not_sent) from e
        return self._check(r, table, write)

    @staticmethod
    def _json(r, table: str, write: bool = False):
        try:
            return r.json()
        except ValueError as e:  # 200으로 온 점검 화면(HTML)이나 잘린 본문
            raise SupabaseUnavailable(r.status_code, type(e).__name__, table, uncertain=write) from e

    def _check(self, r, table: str, write: bool = False):
        if r.status_code >= 300:
            code = None
            try:
                code = (r.json() or {}).get("code")
            except (ValueError, AttributeError):  # JSON이 아니거나 객체가 아닌 오류 본문
                pass
            raise SupabaseError(r.status_code, code, table, uncertain=write and r.status_code in GATEWAY_STATUS)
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
            r = self._send("get", table, params=params, headers={**self._h, "Range": f"{start}-{end}"})
            rows = self._json(r, table)
            out.extend(rows)
            if len(rows) < end - start + 1 or (limit is not None and len(out) >= limit):
                return out
            start = end + 1

    def page(self, table: str, columns: str = "*", filters: Mapping[str, str] | None = None, order: str | None = None,
             offset: int = 0, limit: int = 50) -> tuple[list[dict], int]:
        """한 쪽과 전체 건수. 필요한 만큼만 받는다(건수는 Content-Range로 온다)."""
        params = {"select": columns, **(filters or {}), "offset": str(offset), "limit": str(limit)}
        if order:
            params["order"] = order
        try:
            r = self._send("get", table, params=params, headers={**self._h, "Prefer": "count=exact"})
        except SupabaseError as e:
            if e.status != 416 or offset == 0:
                raise
            return [], self.page(table, columns, filters, offset=0, limit=1)[1]  # 끝을 넘긴 쪽. 건수만 다시 받는다
        rows = self._json(r, table)
        total = (r.headers.get("content-range") or "").rpartition("/")[2]
        return rows, int(total) if total.isdigit() else offset + len(rows)

    def insert(self, table: str, rows: list[dict], returning: bool = False) -> list[dict]:
        if not rows:
            return []
        h = {**self._h, "Prefer": "return=representation" if returning else "return=minimal"}
        r = self._send("post", table, json=rows, headers=h)
        return self._json(r, table, True) if returning else []

    def update(self, table: str, filters: Mapping[str, str], values: dict, returning: bool = True) -> list[dict]:
        h = {**self._h, "Prefer": "return=representation" if returning else "return=minimal"}
        r = self._send("patch", table, params=dict(filters), json=values, headers=h)
        return self._json(r, table, True) if returning else []

    def upsert(self, table: str, rows: list[dict], on_conflict: str, ignore_duplicates: bool = False,
               returning: bool = False) -> list[dict]:
        """기본 키·고유 키(on_conflict)가 같으면 덮어쓴다(ignore_duplicates면 그대로 둔다)."""
        if not rows:
            return []
        res = "ignore-duplicates" if ignore_duplicates else "merge-duplicates"
        h = {**self._h, "Prefer": f"resolution={res},return={'representation' if returning else 'minimal'}"}
        r = self._send("post", table, params={"on_conflict": on_conflict}, json=rows, headers=h)
        return self._json(r, table, True) if returning else []

    def delete(self, table: str, filters: Mapping[str, str]) -> None:
        """조건 없는 삭제(표 전체)는 막는다."""
        if not filters:
            raise ValueError("delete needs filters")
        self._send("delete", table, params=dict(filters), headers={**self._h, "Prefer": "return=minimal"})


def chunks(rows: list[dict], n: int) -> list[list[dict]]:
    return [rows[i:i + n] for i in range(0, len(rows), n)]


def quiet(fn: Callable[[], Any], default: Any = None) -> Any:
    """읽기 전용 화면용: Supabase가 없거나 실패하면 기본값(화면은 그 칸만 비운다)."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default
