"""도구 호출 성공률(강사 피드백 4)과 에이전트 간 상태 전달 표본 점검(피드백 5)을 잰다.

질문마다 POST /api/chat(SSE)를 웹 화면과 같은 요청 모양으로 보내고, 이벤트 스트림에서 도구·에이전트 호출을 모두 모은다.

- 기본: 같은 프로세스에서 FastAPI 앱(api.main)을 띄워 부른다(TestClient, 로그인만 평가용 사용자로 바꾼다). 운영과 같은 의존성 조립이다.
- --base-url: 배포된 API를 HTTP로 부른다. 로그인 토큰은 환경변수(기본 JIWONGAK_EVAL_TOKEN)에서만 읽는다.

도구별 판정(정의는 docs/evaluation/EVAL_도구호출_E2E_측정방법_20261217.md)
- rag.retrieve: notice_qa의 retrieval 이벤트 1개 = 1회. mode=error면 실패(error 이름이 사유). mode별(hybrid·dense·bm25) 횟수를 따로 센다.
- rag.rerank / rag.chunk_check / neo4j.graph_facts / guard.*: done.tools_used 항목. ':failed'가 붙으면 실패.
- neo4j.text2cypher: graph_query 실행 1번 = 1회. outcome answered·empty = 성공, degraded·held(CYPHER_*) = 실패.
  그래프 조회기가 없어 공고 질의가 대신한 경우(fallback)도 실패(cypher_app_unconfigured)로 센다.
- eligibility.judge(SQL 후보 검색 + 규칙 평가기): search_candidates가 있으면 1회. evaluate_requirements까지 있으면 성공.
- definition.lookup: lookup_definition이 있으면 1회. 정의 에이전트가 failed로 끝나면 실패(정의가 없음 NO_DEFINITION은 성공).
- llm.<역할>: done.llm_metrics.calls 1개 = 1회. provider가 있으면 성공, 없으면(모든 provider 실패·템플릿으로 내려감) 실패.
- 에이전트 실행(agent.<이름>)은 도구 합계와 따로 보인다. outcome=failed면 실패.
- 스트림이 done 없이 끝나거나 error 이벤트가 오면 그 질문은 stream 실패로 센다.

상태 전달 점검: 계획이 [eligibility, notice_qa]이고 공고를 지목하지 않은 질문에서, 판정이 넘긴 상위 공고(불가 아님, 최대 3개)가
notice_qa 검색 범위가 됐는지 본다(범위 크기가 같고, 검색된 조각의 공고가 모두 그 안에 있음). 판정 후보가 없으면 notice_qa를 건너뛰어야 맞다.

실행 예
  uv run python tools/eval_tool_calls.py --out outputs/eval/tool_calls_local.json
  uv run python tools/eval_tool_calls.py --base-url https://api.jiwongak.site --out outputs/eval/tool_calls_prod.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

ROUTING_CASES = REPO / "data" / "eval" / "routing" / "v1" / "cases.jsonl"
DEFAULT_TOKEN_ENV = "JIWONGAK_EVAL_TOKEN"
CARRY_TOP = 3  # agent/orchestrator.py CARRY_TOP과 같다
# 웹 챗봇이 보내는 조건(web/lib/profile.ts chatProfile: 지역·업력·나이·예비창업자)
FULL_PROFILE = {"region": "REGION:1100000000", "business_age_years": 2, "pre_founder": False, "founder_age": 34}
EMPTY_PROFILE = {"region": None, "business_age_years": None, "pre_founder": None, "founder_age": None}

# 평가셋이 없을 때 쓰는 작은 질문 묶음(판정·공고 질의·정의·그래프·판정+내용)
BUILTIN_CASES: list[dict] = [
    {"rid": "B01", "cat": "FIND", "question": "서울에서 창업 2년차인데 신청할 수 있는 지원사업 찾아줘", "notice": False, "profile": True,
     "expected": ["eligibility"]},
    {"rid": "B02", "cat": "JUDGE_NOTICE", "question": "이 공고 나 신청할 수 있어?", "notice": True, "profile": True, "expected": ["eligibility"]},
    {"rid": "B03", "cat": "QA", "question": "창업 지원사업 신청 방법이 보통 어떻게 돼?", "notice": False, "profile": False, "expected": ["notice_qa"]},
    {"rid": "B04", "cat": "QA_NOTICE", "question": "이 공고 제출 서류 알려줘", "notice": True, "profile": False, "expected": ["notice_qa"]},
    {"rid": "B05", "cat": "DEF", "question": "소상공인이 뭐야?", "notice": False, "profile": False, "expected": ["definition"]},
    {"rid": "B06", "cat": "DEF", "question": "중소기업 기준이 뭐야?", "notice": False, "profile": False, "expected": ["definition"]},
    {"rid": "B07", "cat": "GRAPH", "question": "이 공고랑 같은 기관에서 낸 다른 공고 있어?", "notice": True, "profile": False,
     "expected": ["graph_query"]},
    {"rid": "B08", "cat": "GRAPH", "question": "소상공인은 어떤 법에서 정의해?", "notice": False, "profile": False, "expected": ["graph_query"]},
    {"rid": "B09", "cat": "FIND_AND_QA", "question": "내 조건으로 신청 가능한 공고 찾아주고 지원 금액도 알려줘", "notice": False, "profile": True,
     "expected": ["eligibility", "notice_qa"]},
    {"rid": "B10", "cat": "FIND_AND_QA", "question": "예비창업자 대상 사업 추천해 주고 신청 방법도 정리해줘", "notice": False, "profile": True,
     "expected": ["eligibility", "notice_qa"]},
    {"rid": "B11", "cat": "JUDGE_AND_QA", "question": "이 공고 나 신청 가능해? 마감 언제야?", "notice": True, "profile": True,
     "expected": ["eligibility", "notice_qa"]},
]
# 라우팅 평가셋에는 그래프 질문이 없어 늘 덧붙인다
GRAPH_CASES = [c for c in BUILTIN_CASES if c["cat"] == "GRAPH"]

TOOL_ORDER = ("rag.retrieve", "rag.rerank", "rag.chunk_check", "neo4j.graph_facts", "neo4j.text2cypher", "eligibility.judge",
              "definition.lookup", "guard.input_check", "guard.output_check")


# ---------------------------------------------------------------- SSE 읽기·요청 모양

def parse_sse(lines: Iterable[str]) -> Iterator[dict]:
    """'event: x' / 'data: {...}' / 빈 줄 묶음 → 이벤트 dict. data가 JSON이 아니면 {'type': 'parse_error'}."""
    data: list[str] = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            if data:
                yield _decode("\n".join(data))
                data = []
            continue
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield _decode("\n".join(data))


def _decode(payload: str) -> dict:
    try:
        ev = json.loads(payload)
    except json.JSONDecodeError:
        return {"type": "parse_error", "raw": payload[:200]}
    return ev if isinstance(ev, dict) else {"type": "parse_error", "raw": payload[:200]}


def chat_body(question: str, *, profile: dict | None = None, notice_id: str | None = None, agent: str = "auto",
              history: list[dict] | None = None, last_notice_ids: list[str] | None = None, ask_count: int = 0) -> dict:
    """web/lib/chat.ts ChatBody와 같은 모양(top=5, include_closed=false는 화면 기본값)."""
    body: dict[str, Any] = {"question": question, "profile": {**EMPTY_PROFILE, **(profile or {})}, "notice_id": notice_id,
                            "top": 5, "include_closed": False, "ask_count": ask_count, "agent": agent}
    if history:
        body["history"] = history
    if last_notice_ids:
        body["last_notice_ids"] = last_notice_ids
    return body


class ChatClient:
    """POST /api/chat 스트림과 GET 요청. transport가 httpx.Client(실제 HTTP)든 TestClient(같은 프로세스)든 같은 코드로 읽는다."""

    def __init__(self, http, token: str | None = None, pace: float = 0.0, retries_429: int = 2,
                 sleep: Callable[[float], None] = time.sleep):
        self.http, self.pace, self.retries_429, self.sleep = http, pace, retries_429, sleep
        self.headers = {"accept": "text/event-stream", "content-type": "application/json"}
        if token:
            self.headers["authorization"] = f"Bearer {token}"
        self._last = 0.0
        # TestClient(같은 프로세스)는 timeout 인자를 받지 않는다(경고). 실제 HTTP일 때만 넘긴다
        self._inproc = type(http).__name__ == "TestClient"

    def _timeout(self, seconds: float) -> dict:
        return {} if self._inproc else {"timeout": seconds}

    def _wait_pace(self) -> None:
        if self.pace and self._last:
            gap = self.pace - (time.monotonic() - self._last)
            if gap > 0:
                self.sleep(gap)
        self._last = time.monotonic()

    def chat(self, body: dict, timeout: float = 180.0) -> dict:
        """→ {status, events, latency_ms, first_event_ms, error}. 429면 Retry-After(없으면 10초)만큼 쉬고 다시 보낸다."""
        for attempt in range(self.retries_429 + 1):
            self._wait_pace()
            t0 = time.perf_counter()
            first: float | None = None
            events: list[dict] = []
            try:
                with self.http.stream("POST", "/api/chat", json=body, headers=self.headers, **self._timeout(timeout)) as r:
                    status = r.status_code
                    if status == 429 and attempt < self.retries_429:
                        self.sleep(float(r.headers.get("retry-after") or 10))
                        continue
                    if status != 200:
                        text = r.read().decode("utf-8", "replace")[:300]
                        return {"status": status, "events": [], "latency_ms": _ms(t0), "first_event_ms": None, "error": text}
                    for ev in parse_sse(r.iter_lines()):
                        if first is None:
                            first = time.perf_counter()
                        events.append(ev)
            except Exception as e:  # noqa: BLE001 - 연결 끊김·시간 초과도 결과로 남긴다
                return {"status": None, "events": events, "latency_ms": _ms(t0),
                        "first_event_ms": None if first is None else round((first - t0) * 1000), "error": type(e).__name__}
            return {"status": status, "events": events, "latency_ms": _ms(t0),
                    "first_event_ms": None if first is None else round((first - t0) * 1000), "error": None}
        return {"status": 429, "events": [], "latency_ms": None, "first_event_ms": None, "error": "rate_limited"}

    def get_json(self, path: str, params: dict | None = None, timeout: float = 30.0) -> tuple[int | None, Any]:
        h = {k: v for k, v in self.headers.items() if k == "authorization"}
        try:
            r = self.http.get(path, params=params, headers=h, **self._timeout(timeout))
        except Exception as e:  # noqa: BLE001
            return None, type(e).__name__
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


def first_open_notice(client: ChatClient) -> str | None:
    """화면 첫 목록과 같은 조회(마감 임박순)에서 공고 id 하나. 공고 지목 질문에 쓴다."""
    status, data = client.get_json("/api/notices", {"size": 5, "sort": "deadline"})
    if status == 200 and isinstance(data, dict):
        for item in data.get("items") or []:
            if item.get("notice_id"):
                return str(item["notice_id"])
    return None


def inprocess_client():
    """api.main 앱을 같은 프로세스에서 띄운다. 로그인만 평가용 사용자로 바꾸고, 질문 수 제한을 넉넉히 둔다."""
    os.environ.setdefault("APP_CHAT_LIMIT_PER_MIN", "1000")
    os.environ.setdefault("APP_CHAT_LIMIT_PER_DAY", "100000")
    from fastapi.testclient import TestClient

    from api.dependencies.auth import CurrentUser, get_current_user
    from api.main import app

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="eval-tool-calls", role="user")
    # with 블록으로 연 것처럼 한 이벤트 루프를 끝까지 쓴다(운영 uvicorn과 같게). 그냥 TestClient(app)는 요청마다 새 루프를 열어
    # 모델 클라이언트(AsyncOpenAI)의 연결 묶음이 지난 루프에 묶인 채 다시 쓰이고, 연결 오류 → 차단기 열림으로
    # 운영에 없는 장애가 측정에 섞였다(2026-12-17 운영 컨테이너 측정: 입력 점검 실패 62/91).
    client = TestClient(app)
    client.__enter__()
    return client


def http_client(base_url: str):
    import httpx

    return httpx.Client(base_url=base_url.rstrip("/"), follow_redirects=False)


def read_token(env_name: str) -> str | None:
    token = (os.environ.get(env_name) or "").strip()
    return token or None


# ---------------------------------------------------------------- 질문 묶음

def load_cases(path: Path | None, limit: int | None = None) -> tuple[list[dict], str]:
    """라우팅 평가셋(있으면) + 그래프 질문. 없으면 기본 묶음. expected=['none'](잡담)도 도구 호출은 세므로 넣는다."""
    src = path if path is not None else ROUTING_CASES
    if src.exists():
        rows = [json.loads(x) for x in src.read_text(encoding="utf-8").splitlines() if x.strip()]
        rows = [{k: r.get(k) for k in ("rid", "cat", "question", "notice", "profile", "expected")} for r in rows]
        rows += [c for c in GRAPH_CASES if c["rid"] not in {r["rid"] for r in rows}]
        name = str(src.relative_to(REPO)) if src.is_relative_to(REPO) else str(src)
    else:
        rows, name = list(BUILTIN_CASES), "builtin"
    return (rows[:limit] if limit else rows), name


def case_body(case: dict, notice_id: str | None) -> dict | None:
    """평가셋 한 줄 → 요청. 공고를 지목한 문항인데 공고 id가 없으면 None(건너뜀)."""
    if case.get("notice") and not notice_id:
        return None
    return chat_body(case["question"], profile=FULL_PROFILE if case.get("profile") else None,
                     notice_id=notice_id if case.get("notice") else None)


# ---------------------------------------------------------------- 이벤트 → 도구 호출

def _split(entry: str) -> tuple[str | None, str, bool]:
    """'notice_qa:graph_facts:failed' → ('notice_qa', 'graph_facts', True). 앞 접두가 에이전트 이름이 아니면 None."""
    parts = entry.split(":")
    failed = parts[-1] == "failed"
    if failed:
        parts = parts[:-1]
    agents = {"eligibility", "notice_qa", "definition", "graph_query"}
    if len(parts) >= 2 and parts[0] in agents:
        return parts[0], ":".join(parts[1:]), failed
    return None, ":".join(parts), failed


def tool_calls(events: list[dict]) -> list[dict]:
    """한 질문의 이벤트 → 도구 호출 목록 [{tool, ok, reason, agent, detail}]."""
    done = next((e for e in reversed(events) if e.get("type") == "done"), None) or {}
    used = [str(x) for x in done.get("tools_used") or []]
    runs = done.get("runs") or []
    calls: list[dict] = []

    def add(tool: str, ok: bool, reason: str | None = None, agent: str | None = None, **detail) -> None:
        calls.append({"tool": tool, "ok": ok, "reason": None if ok else (reason or "unknown"), "agent": agent, **detail})

    # 벡터·하이브리드 검색(notice_qa retrieval 이벤트)
    for e in events:
        if e.get("type") == "retrieval" and e.get("agent", "notice_qa") == "notice_qa" and e.get("mode") != "graph":
            mode = str(e.get("mode") or "?")
            add("rag.retrieve", mode != "error", e.get("error") or "retrieve_error", "notice_qa", mode=mode)

    simple = {"rerank": "rag.rerank", "chunk_check": "rag.chunk_check", "graph_facts": "neo4j.graph_facts",
              "input_check": "guard.input_check", "output_check": "guard.output_check"}
    for entry in used:
        agent, name, failed = _split(entry)
        if name in simple:
            add(simple[name], not failed, f"{name}:failed", agent)
        elif name == "lookup_definition":
            run = next((r for r in runs if r.get("name") == "definition"), {})
            add("definition.lookup", run.get("outcome") != "failed", run.get("reason_code") or "definition_failed", agent)

    # 자격 판정: SQL 후보 검색 + 규칙 평가기
    elig_used = {_split(x)[1] for x in used if x.startswith("eligibility:")}
    if "search_candidates" in elig_used:
        run = next((r for r in runs if r.get("name") == "eligibility"), {})
        ok = "evaluate_requirements" in elig_used
        add("eligibility.judge", ok, run.get("reason_code") or "search_candidates_failed", "eligibility",
            verdicts=sum(1 for e in events if e.get("type") == "verdict"))

    # 그래프 질의(text2cypher → Neo4j)
    for run in runs:
        if run.get("name") != "graph_query":
            continue
        if run.get("fallback"):
            add("neo4j.text2cypher", False, f"fallback:{run.get('fallback_reason') or 'unknown'}", "graph_query")
        else:
            out = run.get("outcome")
            add("neo4j.text2cypher", out in ("answered", "empty"), run.get("reason_code") or f"outcome:{out}", "graph_query",
                outcome=out)

    # 모델 역할별 호출(llm_metrics)
    for call in (done.get("llm_metrics") or {}).get("calls") or []:
        attempts = call.get("provider_attempts") or []
        last = next((a.get("status") for a in reversed(attempts) if a.get("status") not in (None, "success", "opened")), None)
        add(f"llm.{call.get('role') or '?'}", bool(call.get("provider")), last or "no_provider", None,
            provider=call.get("provider"), fallback_count=call.get("fallback_count", 0))
    return calls


def agent_runs(events: list[dict]) -> list[dict]:
    done = next((e for e in reversed(events) if e.get("type") == "done"), None) or {}
    fails = done.get("failures") or {}
    return [{"agent": r.get("name"), "ok": r.get("outcome") != "failed", "outcome": r.get("outcome"),
             "reason": fails.get(r.get("name")) or r.get("reason_code") if r.get("outcome") == "failed" else None}
            for r in done.get("runs") or []]


def stream_status(res: dict) -> tuple[bool, str | None]:
    """스트림 자체가 끝까지 왔는가: HTTP 200, error 이벤트 없음, done 정확히 한 번."""
    if res.get("status") != 200:
        return False, f"http_{res.get('status')}" if res.get("status") else (res.get("error") or "no_response")
    evs = res.get("events") or []
    errs = [e for e in evs if e.get("type") in ("error", "parse_error")]
    if errs:
        return False, f"error_event:{errs[0].get('code') or errs[0].get('type')}"
    n_done = sum(1 for e in evs if e.get("type") == "done")
    if n_done != 1:
        return False, f"done_count:{n_done}"
    return True, None


# ---------------------------------------------------------------- 상태 전달(판정 → 공고 질의)

def carry_check(events: list[dict], body: dict) -> dict | None:
    """판정+내용(공고 지목 없음) 질문만 본다. 아니면 None."""
    done = next((e for e in reversed(events) if e.get("type") == "done"), None)
    if not done or body.get("notice_id") or body.get("last_notice_ids"):
        return None
    plan = done.get("plan") or []
    route = next((e for e in events if e.get("type") == "route"), {})
    first_plan = route.get("plan") or plan
    if first_plan[:2] != ["eligibility", "notice_qa"]:
        return None
    # 판정 단계에서 나온 판정(eligibility agent start~end 사이)
    verdicts: list[dict] = []
    active = None
    qa_retrievals: list[dict] = []
    for e in events:
        if e.get("type") == "agent":
            active = e.get("name") if e.get("status") == "start" else None
        elif e.get("type") == "verdict" and active == "eligibility":
            verdicts.append(e)
        elif e.get("type") == "retrieval" and active == "notice_qa" and e.get("mode") not in ("graph", "error"):
            qa_retrievals.append(e)
    carried = list(dict.fromkeys(str(v["notice_id"]) for v in verdicts
                                 if v.get("notice_id") and v.get("verdict") and v["verdict"] != "NOT_ELIGIBLE"))[:CARRY_TOP]
    qa_ran = "notice_qa" in (done.get("agents") or [])
    out: dict[str, Any] = {"carried": carried, "qa_ran": qa_ran, "retrievals": len(qa_retrievals)}
    if not carried:
        out["matched"] = not qa_ran
        out["why"] = "판정 후보 없음 → 공고 질의 건너뜀" if not qa_ran else "판정 후보가 없는데 공고 질의가 돌았음(전체 검색 위험)"
        return out
    if not qa_ran:
        out["matched"] = None  # 판정이 되물었거나 멈춤: 전달을 잴 수 없음
        out["why"] = "공고 질의가 실행되지 않음(되묻기·멈춤)"
        return out
    if not qa_retrievals:
        out["matched"] = False
        out["why"] = "공고 질의 retrieval 이벤트 없음"
        return out
    scope_ok = all(r.get("scope") == len(carried) for r in qa_retrievals)
    seen = {str(c.get("notice_id")) for r in qa_retrievals for c in r.get("chunks") or [] if c.get("notice_id")}
    outside = sorted(seen - set(carried))
    out.update(scope_sizes=[r.get("scope") for r in qa_retrievals], retrieved_notices=sorted(seen), outside=outside,
               matched=scope_ok and not outside)
    if not out["matched"]:
        out["why"] = "검색 범위 크기가 다름" if not scope_ok else "범위 밖 공고 조각이 검색됨"
    return out


# ---------------------------------------------------------------- 집계

def summarize(rows: list[dict]) -> dict:
    per: dict[str, dict] = {}
    reasons: dict[str, Counter] = defaultdict(Counter)
    modes: Counter = Counter()
    providers: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        for c in row.get("tool_calls", []):
            t = per.setdefault(c["tool"], {"calls": 0, "success": 0, "failure": 0})
            t["calls"] += 1
            t["success" if c["ok"] else "failure"] += 1
            if not c["ok"]:
                reasons[c["tool"]][c["reason"]] += 1
            if c["tool"] == "rag.retrieve":
                modes[c.get("mode")] += 1
            if c["tool"].startswith("llm."):
                providers[c["tool"]][c.get("provider") or "none"] += 1
    for tool, t in per.items():
        t["success_rate"] = round(t["success"] / t["calls"], 4) if t["calls"] else None
        t["failure_reasons"] = dict(reasons[tool].most_common())
        if tool in providers:
            t["providers"] = dict(providers[tool].most_common())
    order = {k: i for i, k in enumerate(TOOL_ORDER)}
    per = dict(sorted(per.items(), key=lambda kv: (order.get(kv[0], 100), kv[0])))
    total = sum(t["calls"] for t in per.values())
    ok = sum(t["success"] for t in per.values())

    agents: dict[str, dict] = {}
    for row in rows:
        for a in row.get("agent_runs", []):
            x = agents.setdefault(a["agent"], {"runs": 0, "failed": 0, "failure_reasons": Counter()})
            x["runs"] += 1
            if not a["ok"]:
                x["failed"] += 1
                x["failure_reasons"][a["reason"] or "unknown"] += 1
    for x in agents.values():
        x["failure_reasons"] = dict(x["failure_reasons"])

    asked = [r for r in rows if not r.get("skipped")]
    streams_ok = sum(1 for r in asked if r.get("stream_ok"))
    carry = [r["carry"] for r in rows if r.get("carry")]
    judged = [c for c in carry if c.get("matched") is not None]
    return {
        "questions": len(rows), "asked": len(asked), "skipped": len(rows) - len(asked),
        "stream_ok": streams_ok, "stream_failure_reasons": dict(Counter(r["stream_reason"] for r in asked if not r.get("stream_ok"))),
        "tool_calls_total": total, "tool_calls_success": ok,
        "tool_call_success_rate": round(ok / total, 4) if total else None,
        "retrieve_modes": dict(modes), "per_tool": per, "agents": agents,
        "carry_check": {"checked": len(carry), "judged": len(judged), "matched": sum(1 for c in judged if c["matched"]),
                        "match_rate": round(sum(1 for c in judged if c["matched"]) / len(judged), 4) if judged else None},
    }


def run(client: ChatClient, cases: list[dict], notice_id: str | None, log: Callable[[str], None] = print) -> list[dict]:
    rows = []
    for case in cases:
        body = case_body(case, notice_id)
        if body is None:
            rows.append({"rid": case.get("rid"), "cat": case.get("cat"), "skipped": "no_notice_id"})
            continue
        res = client.chat(body)
        ok, why = stream_status(res)
        evs = res["events"]
        done = next((e for e in reversed(evs) if e.get("type") == "done"), {}) or {}
        row = {"rid": case.get("rid"), "cat": case.get("cat"), "expected": case.get("expected"), "notice": bool(case.get("notice")),
               "status": res["status"], "latency_ms": res["latency_ms"], "stream_ok": ok, "stream_reason": why,
               "agents": done.get("agents"), "plan": done.get("plan"), "route_method": done.get("route_method"),
               "outcome": done.get("outcome"), "reason_code": done.get("reason_code"), "provider": done.get("provider"),
               "fallback_depth": done.get("fallback_depth"), "tools_used": done.get("tools_used"),
               "tool_calls": tool_calls(evs), "agent_runs": agent_runs(evs), "carry": carry_check(evs, body)}
        bad = [c["tool"] for c in row["tool_calls"] if not c["ok"]]
        log(f"{row['rid']} {row['cat']}: {'ok' if ok else why} agents={row['agents']} "
            f"tools={len(row['tool_calls'])} fail={bad or '-'} {row['latency_ms']}ms")
        rows.append(row)
    return rows


def table(summary: dict) -> str:
    lines = ["| 도구 | 호출 | 성공 | 실패 | 성공률 | 실패 사유 |", "|---|---:|---:|---:|---:|---|"]
    for tool, t in summary["per_tool"].items():
        rate = "-" if t["success_rate"] is None else f"{t['success_rate']:.3f}"
        why = ", ".join(f"{k} {v}" for k, v in t["failure_reasons"].items()) or "-"
        lines.append(f"| {tool} | {t['calls']} | {t['success']} | {t['failure']} | {rate} | {why} |")
    rate = summary["tool_call_success_rate"]
    lines.append(f"| **합계** | {summary['tool_calls_total']} | {summary['tool_calls_success']} | "
                 f"{summary['tool_calls_total'] - summary['tool_calls_success']} | {'-' if rate is None else f'{rate:.3f}'} | |")
    c = summary["carry_check"]
    lines += ["", f"스트림 완료 {summary['stream_ok']}/{summary['asked']} (건너뜀 {summary['skipped']})",
              f"상태 전달(판정 → 공고 질의 범위) 일치 {c['matched']}/{c['judged']} (점검 대상 {c['checked']}, 일치율 {c['match_rate']})"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="도구 호출 성공률 + 판정→공고 질의 상태 전달 점검")
    ap.add_argument("--base-url", help="배포 API 주소(예: https://api.jiwongak.site). 없으면 같은 프로세스에서 api.main 앱을 부른다")
    ap.add_argument("--cases", type=Path, help=f"질문 jsonl(기본: {ROUTING_CASES.relative_to(REPO)}, 없으면 내장 묶음)")
    ap.add_argument("--builtin", action="store_true", help="평가셋 대신 내장 질문 묶음만 쓴다")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--notice-id", help="공고 지목 문항에 쓸 공고 id(없으면 /api/notices 첫 공고)")
    ap.add_argument("--token-env", default=DEFAULT_TOKEN_ENV, help="로그인 토큰을 읽을 환경변수 이름")
    ap.add_argument("--pace", type=float, help="질문 사이 최소 간격(초). 기본: --base-url이면 6.5(운영 분당 10회 제한), 아니면 0")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    if a.builtin:
        cases, source = list(BUILTIN_CASES)[: a.limit] if a.limit else list(BUILTIN_CASES), "builtin"
    else:
        cases, source = load_cases(a.cases, a.limit)
    if a.base_url:
        token = read_token(a.token_env)
        if not token:
            print(f"{a.token_env} 환경변수에 로그인 토큰이 없습니다(운영 /api/chat은 로그인이 필요).", file=sys.stderr)
            return 2
        client = ChatClient(http_client(a.base_url), token=token, pace=6.5 if a.pace is None else a.pace)
    else:
        client = ChatClient(inprocess_client(), pace=a.pace or 0.0)
    notice_id = a.notice_id or first_open_notice(client)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    rows = run(client, cases, notice_id)
    summary = summarize(rows)
    report = {"tool": "eval_tool_calls", "started": started, "target": a.base_url or "in-process(api.main)", "cases": source,
              "notice_id": notice_id, "summary": summary, "rows": rows}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(table(summary))
    print(f"→ {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
