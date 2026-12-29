"""Run each mode in a fresh process against a loopback API and existing data.

Run from the worktree with its Python environment:
  python tools/measure_chat_warmup.py --project ../.. --warmup off
  python tools/measure_chat_warmup.py --project ../.. --warmup on

Uses the configured LLM and read-only retrieval. Only structured timings
and verdict/event metadata are written to stdout.
"""
from __future__ import annotations

import argparse
import asyncio
import contextvars
import functools
import inspect
import json
import logging
import os
import socket
import sys
import threading
import time
from contextlib import aclosing, contextmanager
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    ("search-first", {"question": "수출 바우처 지원사업을 찾아줘"}),
    ("search-repeat", {"question": "수출 바우처 지원사업을 찾아줘"}),
    ("eligibility", {"question": "이 공고에 제가 신청할 수 있나요?", "notice_id": "KSTARTUP:179740",
                     "include_closed": True}),
)


async def measure(project: Path, warmup: bool) -> dict:
    import httpx
    import uvicorn
    from dotenv import load_dotenv

    start = time.perf_counter()
    load_dotenv(project / ".env")
    os.environ.update(APP_ENV="local", APP_WARMUP="1" if warmup else "0",
                      APP_WARMUP_QUESTION="1", REQUEST_COST_LOG="0",
                      LANGFUSE_ENABLED="0", LLM_CALL_TRACE_ENABLED="1")
    sys.path.insert(0, str(ROOT))

    from tools.graphrag import cleaned, regions

    for module, names in ((cleaned, ("CLEANED",)), (regions, ("TABLE", "REF"))):
        for name in names:
            setattr(module, name, project / getattr(module, name).relative_to(ROOT))
    if not cleaned.available() or not regions.TABLE.is_file():
        raise FileNotFoundError("cleaned snapshot or region table")

    from agent import orchestrator
    from agent.llm import providers
    from agent.rag.hybrid import HybridRetriever
    from api import dependencies as deps
    from api import main
    from api.core import cost
    from api.dependencies.auth import CurrentUser, get_current_user
    from api.routers import chat
    from tools.graphrag.engine import Engine

    scope = contextvars.ContextVar("warmup_benchmark_scope", default="startup")
    spans: list[dict] = []
    llm: list[dict] = []

    def elapsed():
        return round((time.perf_counter() - start) * 1000, 2)

    @contextmanager
    def span(stage):
        began = elapsed()
        try:
            yield
        finally:
            spans.append({"phase": scope.get(), "stage": stage, "start_ms": began, "end_ms": elapsed()})

    def watch(fn, stage):
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def timed_async(*args, **kwargs):
                with span(stage):
                    return await fn(*args, **kwargs)
            return timed_async

        @functools.wraps(fn)
        def timed(*args, **kwargs):
            with span(stage):
                return fn(*args, **kwargs)
        return timed

    for obj, attr, name in (
        (Engine, "__init__", "engine_init"),
        (deps, "get_retriever", "retriever_dependency"),
        (deps, "_orchestrator_for_retriever", "orchestrator_init"),
        (HybridRetriever, "search_detailed", "retrieval"),
        (chat, "_hand_off", "handoff"),
    ):
        setattr(obj, attr, watch(getattr(obj, attr), name))

    provider_init = providers.OpenAICompatProvider.__init__

    def init_provider(self, *args, **kwargs):
        with span("provider_client_init"):
            provider_init(self, *args, **kwargs)

        async def set_trace(request):
            begun = {}

            async def trace(event, _info):
                name, _, status = event.rpartition(".")
                if not name.endswith(("connect_tcp", "start_tls", "receive_response_headers")):
                    return
                if status == "started":
                    begun[name] = elapsed()
                elif status in ("complete", "failed") and name in begun:
                    spans.append({"phase": scope.get(), "stage": f"{self.name}.{name}.{status}",
                                      "start_ms": begun.pop(name), "end_ms": elapsed()})

            request.extensions["trace"] = trace

        self._client._client.event_hooks["request"].append(set_trace)

    providers.OpenAICompatProvider.__init__ = init_provider

    make_runners = orchestrator.make_runners

    def timed_runners(*args, **kwargs):
        def wrap(name, runner):
            async def run(request):
                with span(f"agent.{name}"):
                    async with aclosing(runner(request)) as events:
                        async for event in events:
                            yield event
            return run
        return {name: wrap(name, runner) for name, runner in make_runners(*args, **kwargs).items()}

    orchestrator.make_runners = timed_runners

    class TraceHandler(logging.Handler):
        def emit(self, record):
            _, _, payload = record.getMessage().partition(" ")
            llm.append(dict(phase=scope.get(), at_ms=elapsed(), **json.loads(payload)))

    logger = logging.getLogger("jiwongak.llm.call_trace")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(TraceHandler())

    ready = threading.Event()
    warm_finished = threading.Event()
    warm_up = main.warm_up
    warm_question = main.warm_question
    ask_once = main._ask_once
    warm_outcome = None

    async def measured_ask_once(graph, body):
        nonlocal warm_outcome
        warm_outcome = await ask_once(graph, body)
        return warm_outcome

    def measured_question(loop):
        with span("warmup_question"):
            warm_question(loop)
        ready.set()

    def measured_warmup(loop):
        token = scope.set("warmup")
        try:
            with span("warmup_total"):
                warm_up(loop)
        finally:
            scope.reset(token)
            warm_finished.set()

    main.warm_up, main.warm_question = measured_warmup, measured_question
    main._ask_once = measured_ask_once
    deps.get_review_store = lambda: SimpleNamespace(available=lambda: False)
    deps.get_report_store = lambda: SimpleNamespace()
    cost.append = lambda *_args, **_kwargs: None
    main.app.dependency_overrides[chat.get_report_store] = lambda: SimpleNamespace(
        rows=list, add=lambda **_kwargs: None)
    main.app.dependency_overrides[get_current_user] = lambda: CurrentUser("warmup-benchmark", "user")

    async def application(asgi_scope, receive, send):
        if asgi_scope["type"] != "http" or asgi_scope["path"] != "/api/chat":
            return await main.app(asgi_scope, receive, send)
        headers = dict(asgi_scope["headers"])
        label = headers.get(b"x-benchmark-case", b"unlabelled").decode("ascii")
        token = scope.set(label)
        began = elapsed()
        first = True

        async def timed_send(message):
            nonlocal first
            if first and message["type"] == "http.response.body" and message.get("body"):
                spans.append({"phase": label, "stage": "asgi_first_body", "start_ms": began, "end_ms": elapsed()})
                first = False
            await send(message)

        try:
            with span("asgi_request"):
                await main.app(asgi_scope, receive, timed_send)
        finally:
            scope.reset(token)

    results = []
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(application, access_log=False, log_level="critical", lifespan="on"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(90):
                while not server.started:
                    if task.done():
                        raise RuntimeError("local server did not start")
                    await asyncio.sleep(0.01)
                listening_ms = elapsed()
                if warmup:
                    while not warm_finished.is_set():
                        await asyncio.sleep(0.01)
                    if not ready.is_set():
                        raise RuntimeError("warmup did not reach its question")
                    warm_ready_ms = elapsed()
                else:
                    warm_ready_ms = None
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=150, trust_env=False) as client:
                for name, body in CASES:
                    began = elapsed()
                    first_sse = first_token = None
                    event_types = []
                    milestones = {}
                    verdicts = []
                    outcome = None
                    async with client.stream("POST", "/api/chat", json=body, headers={"X-Benchmark-Case": name}) as response:
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line.startswith("data: "):
                                continue
                            event = json.loads(line[6:])
                            now = elapsed()
                            kind = event["type"]
                            event_types.append(kind)
                            milestones.setdefault(kind, now)
                            if first_sse is None:
                                first_sse = now
                            if kind == "token" and first_token is None:
                                first_token = now
                            if kind == "verdict":
                                verdicts.append({key: event.get(key) for key in ("notice_id", "verdict")})
                            if kind == "done":
                                outcome = event.get("outcome")
                    results.append({"case": name, "start_ms": began, "end_ms": elapsed(), "first_sse_ms": first_sse,
                                        "first_token_ms": first_token, "outcome": outcome, "events": event_types,
                                        "milestones": milestones, "verdicts": verdicts})
                    if outcome in (None, "failed", "degraded"):
                        break
                async with client.stream("GET", "/health/ready") as response:
                    readiness = response.status_code
        finally:
            server.should_exit = True
            await task
    return {"warmup": warmup, "snapshot": (cleaned.CLEANED / "LATEST").read_text().strip(),
                "listening_ms": listening_ms, "warm_ready_ms": warm_ready_ms, "warm_outcome": warm_outcome,
                "ready_status": readiness,
                "cases": results, "spans": spans, "llm": llm}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--warmup", choices=("on", "off"), required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(measure(args.project.resolve(), args.warmup == "on"))))


if __name__ == "__main__":
    main()
