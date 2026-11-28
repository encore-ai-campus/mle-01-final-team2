#!/usr/bin/env python3
"""API 서버 → Supabase 지연 측정(KPI P-01 보조). 읽기만 한다(GET). 서버(AWS)에서 새 Supabase(서울)까지의 왕복을 재려고 만든 도구다.

API가 요청 처리 중 Supabase에 닿는 곳은 지금 두 군데뿐이다(api/dependencies/auth.py, api/routers/me.py).
  - JWKS(`/auth/v1/.well-known/jwks.json`): 로그인 토큰 서명 키. 10분 캐시라 캐시가 빈 요청에서만 1번 왕복한다(PyJWKClient는 매번 새 연결)
  - 로그인 방법(`/auth/v1/settings`): 5분 캐시
  토큰 검증 자체는 받은 키로 같은 프로세스에서 한다(네트워크 없음). 시스템 표(review_queue 등)는 아직 API가 읽지 않는다.
그래서 이 도구는 다음을 잰다.
  jwks_cold     새 연결로 JWKS 받기(DNS·TCP·TLS 포함) = 캐시가 빈 요청이 더 내는 시간
  jwks_warm     연결을 다시 쓸 때(HTTP keep-alive)
  settings_cold 로그인 방법 받기(공개 키가 있을 때만)
  rest_warm     PostgREST 한 줄 읽기(`ingest_runs?select=id&limit=1`, secret 키). 표를 읽게 될 때의 기준 왕복. 표가 없으면 상태 코드만 적는다
  verify_local  같은 프로세스에서 ES256 토큰 검증(임시로 만든 키). 요청마다 드는 인증 비용
값(주소·키)은 출력·파일에 남기지 않는다.

사용(.env 또는 환경 변수의 SUPABASE_URL·SUPABASE_KEY·SUPABASE_SECRET_KEY):
  python tools/measure_supabase_latency.py --label local-pc
  python tools/measure_supabase_latency.py --label aws        # API 서버에서. 배포 당일 런북 10단계
결과: data/eval/supabase_latency_<label>_<날짜>.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

N = 30
WARMUP = 3


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def summarize(ms: list[float]) -> dict | None:
    if not ms:
        return None
    return {"n": len(ms), "p50_ms": round(statistics.median(ms), 1), "p95_ms": round(pct(ms, 0.95), 1), "mean_ms": round(statistics.mean(ms), 1)}


def time_calls(call, n: int, warmup: int) -> tuple[list[float], list[int]]:
    """(시간들 ms, 상태 코드들). 워밍업은 뺀다. 예외는 상태 0으로 센다."""
    times, codes = [], []
    for i in range(n + warmup):
        t = time.perf_counter()
        try:
            code = call()
        except Exception:  # 연결 실패 등: 시간은 버리고 0으로 센다
            code = 0
        ms = (time.perf_counter() - t) * 1000
        if i >= warmup:
            codes.append(code)
            if 200 <= code < 300:
                times.append(ms)
    return times, codes


def verify_local_ms(n: int = 200) -> dict:
    """임시 ES256 키로 만든 토큰을 API와 같은 옵션으로 검증하는 시간."""
    import jwt
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    iss = "https://example.invalid/auth/v1"
    token = jwt.encode({"sub": "u", "aud": "authenticated", "iss": iss, "exp": int(time.time()) + 600}, key, algorithm="ES256")
    pub = key.public_key()
    out = []
    for _ in range(n):
        t = time.perf_counter()
        jwt.decode(token, pub, algorithms=["ES256"], audience="authenticated", issuer=iss,
                   options={"require": ["exp", "sub", "iss", "aud"]}, leeway=30)
        out.append((time.perf_counter() - t) * 1000)
    s = summarize(out)
    return {**s, "p50_ms": round(statistics.median(out), 3), "p95_ms": round(pct(out, 0.95), 3)}


def measure(url: str, publishable: str | None, secret: str | None, n: int = N, warmup: int = WARMUP, client_factory=None) -> dict:
    if client_factory is None:
        import httpx

        client_factory = lambda: httpx.Client(timeout=15)  # noqa: E731
    base = url.rstrip("/")
    apikey = publishable or secret

    def cold(path, headers):
        def call():
            with client_factory() as c:
                return c.get(base + path, headers=headers).status_code
        return call

    out = {}
    jwks_h = {"apikey": apikey} if apikey else {}
    t, codes = time_calls(cold("/auth/v1/.well-known/jwks.json", jwks_h), n, warmup)
    out["jwks_cold"] = {"latency": summarize(t), "status": sorted(set(codes))}
    with client_factory() as c:
        t, codes = time_calls(lambda: c.get(base + "/auth/v1/.well-known/jwks.json", headers=jwks_h).status_code, n, warmup)
        out["jwks_warm"] = {"latency": summarize(t), "status": sorted(set(codes))}
        if secret:
            h = {"apikey": secret, "Authorization": f"Bearer {secret}"}
            t, codes = time_calls(lambda: c.get(base + "/rest/v1/ingest_runs", params={"select": "id", "limit": "1"}, headers=h).status_code,
                                  n, warmup)
            out["rest_warm"] = {"latency": summarize(t), "status": sorted(set(codes))}
        else:
            out["rest_warm"] = {"latency": None, "status": ["SKIPPED: SUPABASE_SECRET_KEY 없음"]}
    if publishable:
        t, codes = time_calls(cold("/auth/v1/settings", {"apikey": publishable}), n, warmup)
        out["settings_cold"] = {"latency": summarize(t), "status": sorted(set(codes))}
    else:
        out["settings_cold"] = {"latency": None, "status": ["SKIPPED: SUPABASE_KEY(공개 키) 없음"]}
    return out


def main(argv: list[str] | None = None) -> int:
    from api.core.config import get_settings

    ap = argparse.ArgumentParser(description="API → Supabase 지연 측정(읽기 전용)")
    ap.add_argument("--label", required=True, help="어디서 쟀는지(local-pc, aws 등)")
    ap.add_argument("--n", type=int, default=N)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    s = get_settings()
    if not s.supabase_url:
        print("SUPABASE_URL이 없습니다.")
        return 1
    pub = s.supabase_key.get_secret_value() if s.supabase_key else None
    sec = s.supabase_secret_key.get_secret_value() if s.supabase_secret_key else None
    net = measure(s.supabase_url, pub, sec, a.n)
    jwks = (net["jwks_cold"]["latency"] or {}).get("p50_ms")
    report = {
        "label": a.label, "measured_on": time.strftime("%Y-%m-%d"), "requests_per_target": a.n, "warmup": WARMUP,
        "network": net, "verify_local": verify_local_ms(),
        "per_request_note": ("토큰 검증은 요청마다 verify_local만큼 든다. JWKS는 10분에 한 번(캐시가 빈 요청) jwks_cold만큼 더 든다"
                             + (f"(이번 p50 {jwks}ms)" if jwks is not None else "")),
        "not_measured": "시스템 표 쓰기(감사 로그 등)는 API가 아직 하지 않아 재지 않았다",
    }
    out = a.out or ROOT / "data" / "eval" / f"supabase_latency_{a.label}_{time.strftime('%Y%m%d')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    for k, v in net.items():
        lat = v["latency"]
        print(f"[{a.label}] {k}: " + (f"p50 {lat['p50_ms']}ms · p95 {lat['p95_ms']}ms" if lat else "측정 없음") + f" · 상태 {v['status']}")
    print(f"[{a.label}] verify_local: p50 {report['verify_local']['p50_ms']}ms")
    print("저장:", out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
