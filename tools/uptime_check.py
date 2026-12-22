#!/usr/bin/env python3
"""서버 밖에서 서비스가 열리는지 본다(.github/workflows/uptime-check.yml이 약 15분마다 부른다, 2026-12-22).

서버가 통째로 멈추거나 디스크가 차면 서버 안의 스크립트는 알리지 못한다. 그래서 밖에서 따로 본다.
- API `/health`: 응답하는지. `/health/ready`: 판정 엔진·데이터가 준비됐는지(옛 이미지라 없으면 404 → 건너뜀)
- 웹 첫 화면: 응답하는지
- API 인증서: 남은 날이 14일 밑이면 실패(Caddy가 보통 30일 전에 새로 받는다)
- 잠깐 끊긴 것은 알리지 않게 20초 간격으로 세 번까지 본다. 로그인·LLM은 부르지 않는다(비용 없음)

  API_DOMAIN=api.example.org WEB_URL=https://www.example.org python tools/uptime_check.py
"""
from __future__ import annotations

import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request

TRIES, WAIT, TIMEOUT = 3, 20, 20
CERT_MIN_DAYS = 14


def status(url: str) -> int | str:
    """HTTP 상태 코드. 연결하지 못하면 예외 이름."""
    req = urllib.request.Request(url, headers={"User-Agent": "jiwongak-uptime-check"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError) as e:
        return type(getattr(e, "reason", None) or e).__name__ if not isinstance(getattr(e, "reason", None), str) else "URLError"


def check(name: str, url: str, also_ok: tuple[int, ...] = ()) -> str | None:
    """문제면 이유, 괜찮으면 None."""
    got: int | str = ""
    for i in range(TRIES):
        if i:
            time.sleep(WAIT)
        got = status(url)
        if got == 200 or got in also_ok:
            print(f"OK   {name}: {got}")
            return None
    return f"{name}: {got}"


def cert_days(host: str) -> float:
    with socket.create_connection((host, 443), timeout=TIMEOUT) as raw, \
            ssl.create_default_context().wrap_socket(raw, server_hostname=host) as s:
        return (ssl.cert_time_to_seconds(s.getpeercert()["notAfter"]) - time.time()) / 86400


def check_cert(host: str) -> str | None:
    try:
        days = cert_days(host)
    except OSError as e:
        return f"인증서 확인 실패: {type(e).__name__}"
    if days < CERT_MIN_DAYS:
        return f"API 인증서가 {days:.0f}일 뒤 끝난다"
    print(f"OK   인증서: {days:.0f}일 남음")
    return None


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    host = os.environ.get("API_DOMAIN", "").split(",")[0].strip()
    web = os.environ.get("WEB_URL", "").strip()
    if not host and not web:
        print("API_DOMAIN·WEB_URL이 없다. 건너뜀")
        return 0
    bad = []
    if host:
        live = check("API /health", f"https://{host}/health")
        # API가 죽었으면 같은 원인을 여러 번 기다리며 확인하지 않는다
        bad += [live] if live else [check("API /health/ready", f"https://{host}/health/ready", also_ok=(404,)), check_cert(host)]
    if web:
        bad.append(check("웹", web))
    bad = [b for b in bad if b]
    for b in bad:
        print(f"::error::{b}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
