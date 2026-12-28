#!/usr/bin/env python3
"""채팅 API를 끝까지(로그인·계획·검색·판정·모델·화면 전송) 거쳐 재는 도구. 운영과 같은 이미지를 서버 안에 따로 띄운 API에만 쓴다.

  python -m tools.measure_api_load load --levels 1,2,4,8        # 동시에 묻는 사람 수를 늘리며 응답 시간·실패를 잰다
  python -m tools.measure_api_load failover                      # 우리 모델을 꺼진 것·멈춘 것처럼 만들고 실제 OpenAI로 넘어가는지 본다
  python -m tools.measure_api_load answers --same 20 --fresh 40  # 같은 질문과 새 공고 질문에서 답이 사라지는지 본다
  python -m tools.measure_api_load support --fresh 12            # 공고를 지목하고 무엇을 주는지 물었을 때 지원 내용으로 답하는지 본다

API는 이 도구가 127.0.0.1에만 띄우고 끝나면 내린다. APP_ENV=local, APP_DEV_AUTH=true로 실행해야 한다(운영 환경이면 멈춘다).
failover는 실제 모델 서버를 건드리지 않는다. API와 모델 서버 사이에 작은 중계기를 두고 중계기만 끄거나 멈춘다.
질문은 이 파일에 있는 것만 쓴다. 이용자 대화는 읽지 않는다.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "http://127.0.0.1:8001"
RELAY_PORT = 9100
MIN_FREE_MB = 350  # 서버의 남은 메모리가 이보다 적으면 운영을 지키려고 멈춘다
SAME = ("KSTARTUP:178445", "이 공고 지원 내용이 뭐야?")  # 답이 사라지던 질문(2026-12-27 브라우저 점검)
FRESH = ["어떤 지원을 받을 수 있는지 설명해줘", "한 기업이 최대 얼마까지, 몇 번까지 받을 수 있어?", "선정되면 어떤 혜택이 있어?", "신청하려면 어떤 조건을 갖춰야 해?"]
PROFILE = {"region": "REGION:1144000000", "business_age_years": 4, "employees": 3}
SUPPORT = ["이 공고에서 어떤 지원을 받을 수 있나요?", "선정되면 무슨 도움을 받을 수 있어?", "뭘 받을 수 있는지 알려줘", "어떤 지원을 해 주는 사업이야?"]
MIX = ["서울 마포구 3년차 소상공인이 받을 수 있는 지원사업 찾아줘", "중소기업확인서가 뭐야?", *FRESH]
SAFE_TEXT = "아래 원문 구역과 공고 원문을 직접 확인해"  # 출력 가드가 답 전체를 바꿀 때 쓰는 문구(agent/agents/notice_qa.py)
CITE = re.compile(r"\[([A-Z]+:[^\]\s]+#[^\]\s]+)\]")


def pct(xs: list[float], q: float) -> float | None:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))], 2) if xs else None


def summarize(rows: list[dict]) -> dict:
    ok = [r for r in rows if r["ok"]]
    return {"n": len(rows), "failed": len(rows) - len(ok), "p50_s": pct([r["total_s"] for r in ok], .5), "p95_s": pct([r["total_s"] for r in ok], .95),
            "max_s": pct([r["total_s"] for r in ok], 1), "first_p95_s": pct([r["first_s"] for r in ok if r["first_s"] is not None], .95),
            "providers": dict(Counter(r["provider"] for r in ok)), "outcomes": dict(Counter(r["outcome"] for r in ok)),
            "errors": dict(Counter(r["error"] for r in rows if r["error"]))}


def unknown_citations(text: str, known: set[str], notice_id: str | None = None) -> list[str]:
    """답에 보이는데 공고 자료에 없거나 물은 공고의 것이 아닌 구역 번호. 하나라도 있으면 지어낸 출처다."""
    return sorted(c for c in set(CITE.findall(text)) if c not in known or (notice_id and not c.startswith(notice_id + "#")))


def gap(r: dict) -> str:
    """답에서 문장이 빠진 자리. replaced: 답 전체가 안내문으로 바뀜, lost: 빠진 채로 끝남, filled: 원문을 옮겨 채움, none: 빠진 문장 없음."""
    if r["reason"] != "OUTPUT_BLOCKED":
        return "none"
    if SAFE_TEXT in r["text"] and not CITE.search(r["text"]):
        return "replaced"
    return "filled" if "원문: " in r["text"] else "lost"


def known_chunks() -> set[str]:
    base = ROOT / "data" / "cleaned"
    with open(base / (base / "LATEST").read_text(encoding="utf-8").strip() / "chunks.jsonl", encoding="utf-8") as f:
        return {json.loads(x)["chunk_id"] for x in f if x.strip()}


def ask(question: str, notice_id: str | None = None, profile: dict | None = None, timeout: float = 120) -> dict:
    body = {"question": question, "notice_id": notice_id, "profile": profile or {}}
    req = urllib.request.Request(API + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    r = {"notice_id": notice_id, "question": question, "ok": False, "first_s": None, "provider": None, "outcome": None, "reason": None, "text": "", "banners": [], "error": None}
    t, done = time.monotonic(), None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as f:
            for line in f:
                if not line.startswith(b"data: "):
                    continue
                ev = json.loads(line[6:])
                if ev.get("type") == "token":
                    r["first_s"] = r["first_s"] or round(time.monotonic() - t, 2)
                    r["text"] += ev.get("text", "")
                elif ev.get("type") == "banner":
                    r["banners"].append(ev.get("code"))
                elif ev.get("type") == "done":
                    done = ev
        if done is None:
            r["error"] = "no_done"
        else:
            r.update(ok=True, provider=done.get("provider"), outcome=done.get("outcome"), reason=done.get("reason_code"))
    except Exception as e:  # noqa: BLE001 — 실패도 결과다
        r["error"] = f"{type(e).__name__}{getattr(e, 'code', '')}"
    r["total_s"] = round(time.monotonic() - t, 2)
    return r


def free_mb() -> int:
    try:
        return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) // 1024
    except (OSError, AttributeError):
        return 10**6


def guard() -> None:
    if free_mb() < MIN_FREE_MB:
        raise SystemExit(f"남은 메모리 {free_mb()}MB: 운영을 지키려고 멈춤")


class Relay:
    """API와 모델 서버 사이의 중계기. mode: ok(그대로 전달) / refused(연결 거절) / http502 / hang(받고 답하지 않음)."""

    def __init__(self, upstream: str, port: int = RELAY_PORT):
        self.upstream, self.port, self.mode, self.server, self.hits = upstream.rstrip("/"), port, "ok", None, 0
        self.start()

    def start(self) -> None:
        relay = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # 요청 내용을 남기지 않는다
                pass

            def handle_any(self):
                import httpx

                relay.hits += 1
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if relay.mode == "hang":
                    while relay.mode == "hang":
                        time.sleep(.5)
                    self.close_connection = True
                    return
                if relay.mode == "http502":
                    self.send_response(502)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                head = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length", "connection", "accept-encoding")}
                with contextlib.suppress(BrokenPipeError, ConnectionError), httpx.stream(self.command, relay.upstream + self.path.removeprefix("/v1"), content=body, headers=head, timeout=120) as up:
                    self.send_response(up.status_code)
                    self.send_header("Content-Type", up.headers.get("content-type", "application/json"))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    for x in up.iter_bytes():
                        self.wfile.write(x)
                        self.wfile.flush()
                self.close_connection = True

            do_GET = do_POST = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def set(self, mode: str) -> None:
        if self.server and mode == "refused":
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        self.mode = mode
        if self.server is None and mode != "refused":
            self.start()


@contextlib.contextmanager
def api(**env):
    if os.environ.get("APP_ENV") != "local":
        raise SystemExit("APP_ENV=local로 따로 띄운 컨테이너에서만 쓴다")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "8001", "--log-level", "error"], cwd=ROOT, env={**os.environ, **env})
    try:
        for _ in range(90):
            guard()
            time.sleep(2)
            with contextlib.suppress(Exception):
                if urllib.request.urlopen(API + "/health/ready", timeout=60).status == 200:
                    break
        else:
            raise SystemExit("API가 준비되지 않음")
        for q in ("중소기업확인서가 뭐야?", MIX[0]):  # 첫 질문에서야 올라오는 것을 미리 올린다
            ask(q)
        yield
    finally:
        p.terminate()
        p.wait(30)


def open_notices(n: int, seed: int) -> list[str]:
    ids = []
    for page in range(1, 6):
        with urllib.request.urlopen(f"{API}/api/notices?page={page}&size=100", timeout=60) as f:
            ids += [x["notice_id"] for x in json.load(f)["items"]]
    return random.Random(seed).sample(sorted(set(ids) - {SAME[0]}), n)


def many(jobs: list[tuple], workers: int) -> list[dict]:
    def one(j):
        guard()
        return ask(*j)
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, jobs))


def run_answers(a) -> dict:
    out, known = {}, known_chunks()
    for name, flag in (("고치기 전", "0"), ("고친 뒤", "1")):
        with api(NOTICE_QA_KEEP_ANSWER=flag):
            ids = open_notices(a.fresh, a.seed)
            same = many([(SAME[1], SAME[0])] * a.same, 2)
            fresh = many([(FRESH[i % len(FRESH)], nid) for i, nid in enumerate(ids)], 2)
        out[name] = {**{k: {**summarize(v), "gap": dict(Counter(map(gap, v))), "unknown_citations": sum(len(unknown_citations(x["text"], known, x["notice_id"])) for x in v)}
                        for k, v in (("same", same), ("fresh", fresh))}, "rows": same + fresh}
        print(name, json.dumps({k: out[name][k] for k in ("same", "fresh")}, ensure_ascii=False), flush=True)
    return out


def run_load(a) -> dict:
    out = {}
    with api():
        ids = open_notices(len(MIX) * 40, a.seed)
        k = 0
        for level in a.levels:
            jobs = []
            for i in range(max(a.per_level, level * 2)):
                q = MIX[i % len(MIX)]
                jobs.append((q, ids[k]) if q in FRESH else (q, None, PROFILE if q == MIX[0] else None))
                k += 1
            t, low, stop = time.monotonic(), [free_mb()], threading.Event()

            def watch(low=low, stop=stop):
                while not stop.wait(1):
                    low.append(free_mb())
            threading.Thread(target=watch, daemon=True).start()
            rows = many(jobs, level)
            stop.set()
            s = {**summarize(rows), "wall_s": round(time.monotonic() - t, 1), "min_free_mb": min(low)}
            out[str(level)] = {**s, "rows": rows}
            print("동시", level, json.dumps(s, ensure_ascii=False), flush=True)
    return out


def run_failover(a) -> dict:
    relay = Relay(os.environ["VLLM_BASE_URL"])
    out = {}
    with api(VLLM_BASE_URL=f"http://127.0.0.1:{RELAY_PORT}/v1"):
        ids = iter(open_notices(60, a.seed))
        for mode in a.modes:
            relay.set(mode)
            if mode == "ok" and out:
                time.sleep(32)  # 차단기가 다시 시도하는 시간(models.yaml circuit_breaker.cooldown_s=30)
            relay.hits = 0
            rows = [ask(q, next(ids) if q in FRESH else None) for q in [*FRESH, MIX[1]]]
            name = f"{len(out) + 1}_{mode}"
            out[name] = {**summarize(rows), "relay_hits": relay.hits, "rows": rows}
            print(name, json.dumps({**summarize(rows), "relay_hits": relay.hits, "each_s": [r["total_s"] for r in rows]}, ensure_ascii=False), flush=True)
    return out


def run_support(a) -> dict:
    with api():
        rows = many([(SUPPORT[i % len(SUPPORT)], nid) for i, nid in enumerate(open_notices(a.fresh, a.seed))], 2)
    print(json.dumps(summarize(rows), ensure_ascii=False), flush=True)
    return {"support": {**summarize(rows), "rows": rows}}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["load", "failover", "answers", "support"])
    ap.add_argument("--levels", type=lambda s: [int(x) for x in s.split(",")], default=[1, 2, 4, 8])
    ap.add_argument("--per-level", type=int, default=12)
    ap.add_argument("--modes", type=lambda s: s.split(","), default=["ok", "refused", "ok", "http502", "ok", "hang", "ok"])
    ap.add_argument("--same", type=int, default=20)
    ap.add_argument("--fresh", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20261228)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    out = {"load": run_load, "failover": run_failover, "answers": run_answers, "support": run_support}[a.what](a)
    if a.out:
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
