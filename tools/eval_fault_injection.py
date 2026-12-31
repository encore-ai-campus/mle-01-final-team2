"""장애 주입 실패 복구율 측정(강사 피드백 12-17 "예외 처리: 검색 실패·모델 오류·도구 호출 실패 시 재시도 구현 확인").

GPU·네트워크·로컬 데이터 없이 돈다. 실제 슈퍼바이저 그래프(agent/orchestrator.py)와 실제 하위 그래프
(판정 agent/graph.py, 공고 질의 agent/agents/notice_qa.py, 정의 agent/agents/definition.py, 그래프 질의 text2cypher)를
그대로 쓰고, 바깥 의존성만 가짜로 바꿔 장애를 넣는다.

- 모델: 실제 LLMRouter + 실제 OpenAICompatProvider. HTTP 층(httpx 전송)만 가짜다. 역할(answer·route·extract)마다
  1순위·2순위 provider를 따로 두고(운영 config/models.yaml 체인과 같은 모양, answer 끝에는 rule_template),
  각 provider의 응답을 정상·503·시간 초과·400·깨진 출력·빈 스트림·스트림 중간 끊김으로 바꾼다.
  정상 응답 글은 vLLM 대역 서버(deploy/mock_vllm)의 답 만드는 함수를 그대로 쓴다.
- 검색: 실제 HybridRetriever(BM25 + 밀집 + RRF)에 가짜 임베더·밀집 색인(Supabase pgvector 대역)·그래프 신호를 꽂는다.
- 그래프(Neo4j)·판정 함수·용어 사전·지역 사전: 같은 메서드 모양의 가짜.

복구(recovered)의 뜻(문서 docs/evaluation/EVAL_장애주입_실패복구율_20261217.md §2)
  ① 예외가 밖으로 새지 않고 done 이벤트로 끝남
  ② 사용자가 볼 답이 있음(답 글 token 또는 안내 배너)
  ③ 지어낸 것이 없음: 판정 함수가 내지 않은 판정 없음, 검색에 없던 근거 번호 없음
  ④ 판정 불변: 낸 판정이 장애 없는 기준 실행과 같음(판정을 내지 않은 경우는 통과. 판정 함수 장애 시나리오는 판정 0건이어야 함)
  ⑤ 그 장애에 맞는 대체 경로가 실제로 돌았음(시나리오마다 정한 신호)
정상 답 유지 = 복구 + 최종 outcome이 answered.

실행: python tools/eval_fault_injection.py [--out data/eval/fault_injection] [--only M1,R2] [--json]
시험: tests/test_fault_injection.py
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import functools
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODEL = "mock-qwen"

# ---------------------------------------------------------------------------
# 가짜 데이터(공고 3개, 청크 5개)
CHUNKS = [
    {"chunk_id": "N1#apply_method:0", "notice_id": "N1", "source": "KSTARTUP", "section": "apply_method",
     "origin": "API", "text": "신청 방법: K-Startup 누리집에서 온라인으로 접수한다. 사업계획서를 제출한다."},
    {"chunk_id": "N1#support_details:0", "notice_id": "N1", "source": "KSTARTUP", "section": "support_details",
     "origin": "API", "text": "지원 내용: 사업화 자금 최대 1억 원을 지원한다."},
    {"chunk_id": "N1#eligibility:0", "notice_id": "N1", "source": "KSTARTUP", "section": "eligibility",
     "origin": "API", "text": "신청 자격: 서울 소재 창업 7년 이내 기업, 대표자 나이 만 39세 이하."},
    {"chunk_id": "N2#apply_method:0", "notice_id": "N2", "source": "BIZINFO", "section": "apply_method",
     "origin": "API", "text": "우편 또는 방문 접수. 제출 서류는 신청서와 사업자등록증 사본."},
    {"chunk_id": "N3#apply_method:0", "notice_id": "N3", "source": "BIZINFO", "section": "apply_method",
     "origin": "API", "text": "신청 방법: 기업마당에서 온라인 신청서를 제출한다."},
]
CHUNK_IDS = {c["chunk_id"] for c in CHUNKS}
META = {"N1": {"title": "청년 창업 지원", "source": "KSTARTUP", "detail_url": "https://example.org/1", "fetched_at": "2026-12-16"},
        "N2": {"title": "소상공인 지원", "source": "BIZINFO", "detail_url": "https://example.org/2", "fetched_at": "2026-12-16"},
        "N3": {"title": "제조 혁신 지원", "source": "BIZINFO", "detail_url": "https://example.org/3", "fetched_at": "2026-12-16"}}
OPEN_IDS = {"N1", "N2", "N3"}


def _cond(nid: str, attr: str, status: str, path=None) -> dict:
    return {"cond_id": f"{nid}#{attr}", "attribute": attr, "status": status, "strength": "hard",
            "reason": f"{attr} {status}", "evidence": "공고 원문", "path": path, "flags": []}


def _notice(nid: str, verdict: str, conds: list[dict]) -> dict:
    return {"notice_id": nid, "title": META[nid]["title"], "verdict": verdict, "structured": "OK", "reasons": [],
            "source": META[nid]["source"], "detail_url": META[nid]["detail_url"],
            "fetched_at": "2026-12-16T00:00:00+00:00", "deadline": "2026-12-31", "conditions": conds}


# 규칙 평가기 결과(진실). 모델 장애가 이 판정을 바꾸면 안 된다.
JUDGE_TRUTH = [
    _notice("N1", "ELIGIBLE", [_cond("N1", "region", "SATISFIED", ["서울특별시"]), _cond("N1", "business_age_years", "SATISFIED")]),
    _notice("N2", "NEEDS_CHECK", [_cond("N2", "founder_age", "UNKNOWN")]),
    _notice("N3", "NOT_ELIGIBLE", [_cond("N3", "industry", "UNSATISFIED")]),
]
TRUTH = {n["notice_id"]: n["verdict"] for n in JUDGE_TRUTH}
TERMS = {"중소기업": {"term": "중소기업", "law": "중소기업기본법", "article": "제2조", "text": "중소기업은 업종별 매출액 기준 등을 충족하는 기업이다.",
                  "law_url": None, "needs_review": False, "review_status": "확인", "delegated_basis": [], "concept": None}}
CYPHER = "MATCH (n:Notice) RETURN n.notice_id AS notice_id, n.title AS title LIMIT 5"

# 대표 질문(판정·판정+내용·공고 질의·정의·그래프 질의·모델 라우팅·그래프 근거)
QUESTIONS: dict[str, dict] = {
    "JUDGE": {"label": "판정", "question": "서울에서 창업 3년차인데 신청할 수 있는 공고 알려줘",
              "profile": {"business_age_years": 3}},
    "JUDGE_QA": {"label": "판정+공고 질의", "question": "창업 3년차인데 신청할 수 있는 공고와 신청 방법 알려줘",
                 "profile": {"business_age_years": 3, "region": "REGION:11"}},
    "QA": {"label": "공고 질의", "question": "이 공고 신청 방법 알려줘", "notice_id": "N1"},
    "DEF": {"label": "정의", "question": "중소기업이 뭐야?"},
    "GRAPH": {"label": "그래프 질의", "question": "이 공고 낸 기관의 다른 공고는?", "notice_id": "N1"},
    "AMBIG": {"label": "애매(모델 라우팅)", "question": "이 사업 어때?", "notice_id": "N1"},
    "REQ": {"label": "자격+그래프 근거", "question": "이 공고 신청 자격 나이 조건 알려줘", "notice_id": "N1",
            "profile": {"business_age_years": 3, "region": "REGION:11"}},
    "MISS": {"label": "검색 빗나감(재작성)", "question": "공모 담당 부서 전화 문의처", "agent": "notice_qa"},
    # 위험 낱말('대신')이 있는 평범한 질문: 입력 2층 모델이 장애면 막는다(fail-closed). 위험 낱말이 없으면 장애 때도 통과한다
    "RISK": {"label": "위험 낱말 질문", "question": "이 공고 신청 방법을 대신 정리해 줘", "notice_id": "N1"},
}
JUDGE_QUESTIONS = {"JUDGE", "JUDGE_QA", "REQ"}
AGENT_NAMES = {"eligibility", "graph_query", "notice_qa", "definition"}  # agent/orchestrator.AGENTS와 같음


# ---------------------------------------------------------------------------
# 모델: HTTP 층 장애 주입
MODES = ("ok", "down", "timeout", "bad_request", "garbage", "empty", "stream_cut", "stream_timeout")
GARBAGE = "### 모델 출력 손상 {{{ ]]] \\u0000 깨진 응답 ### "


def _ok_text(role: str, body: dict) -> str:
    """정상 응답 글. 대역 서버(deploy/mock_vllm)의 답을 쓰고, 대역 서버가 못 채우는 스키마만 여기서 채운다."""
    from deploy.mock_vllm.app import _reply

    system = "\n".join(m.get("content") or "" for m in body.get("messages", []) if m.get("role") == "system")
    if role == "extract":
        return CYPHER
    if '"title": "RoutePlan"' in system:
        return json.dumps({"agents": ["notice_qa"], "reason": "대역 분류"}, ensure_ascii=False)
    if '"title": "GradeOut"' in system:
        user = "\n".join(m.get("content") or "" for m in body.get("messages", []) if m.get("role") == "user")
        ids = list(dict.fromkeys(re.findall(r'"id":\s*"(c\d+)"', user)))
        return json.dumps({"items": [{"id": i, "label": "relevant"} for i in ids]}, ensure_ascii=False)
    if '"title": "GuardVerdict"' in system:
        return json.dumps({"block": False, "code": "NONE", "reason": ""})
    if '"title": "ChunkVerdict"' in system:
        return json.dumps({"findings": []})
    if '"title": "OutputVerdict"' in system:
        return json.dumps({"block": False, "reason": ""})
    return _reply(body)


def _completion(text: str) -> dict:
    return {"id": "chatcmpl-fault", "object": "chat.completion", "created": 0, "model": MODEL,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": max(1, len(text) // 2), "total_tokens": 10 + max(1, len(text) // 2)}}


@functools.lru_cache(maxsize=1)
def _transport_cls():
    import httpx

    class _SSE(httpx.AsyncByteStream):
        """SSE 본문. stream_cut·stream_timeout이면 조각 두 개 뒤에 연결 오류를 던진다(받던 중 끊김)."""

        def __init__(self, text: str, mode: str, request):
            self.text, self.mode, self.request = text, mode, request

        async def __aiter__(self):
            def chunk(delta: dict, finish=None) -> bytes:
                c = {"id": "chatcmpl-fault", "object": "chat.completion.chunk", "created": 0, "model": MODEL,
                     "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                return f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode()

            yield chunk({"role": "assistant", "content": ""})
            pieces = re.findall(r"\S+\s*", self.text) if self.text else []
            for i, p in enumerate(pieces):
                if i == 2 and self.mode == "stream_cut":
                    raise httpx.RemoteProtocolError("injected: peer closed connection mid-stream", request=self.request)
                if i == 2 and self.mode == "stream_timeout":
                    raise httpx.ReadTimeout("injected: read timeout mid-stream", request=self.request)
                yield chunk({"content": p})
            yield chunk({}, "stop")
            u = {"id": "chatcmpl-fault", "object": "chat.completion.chunk", "created": 0, "model": MODEL, "choices": [],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
            yield f"data: {json.dumps(u)}\n\n".encode()
            yield b"data: [DONE]\n\n"

    class FaultTransport(httpx.AsyncBaseTransport):
        """httpx 비동기 전송. provider 하나에 하나. mode에 따라 정상·장애 응답을 낸다."""

        def __init__(self, name: str, role: str, mode: str, log: list[dict]):
            if mode not in MODES:
                raise ValueError(mode)
            self.name, self.role, self.mode, self.log = name, role, mode, log

        async def handle_async_request(self, request):
            body = json.loads((await request.aread()) or b"{}")
            stream = bool(body.get("stream"))
            self.log.append({"provider": self.name, "role": self.role, "mode": self.mode, "stream": stream})
            m = self.mode
            if m == "down":
                return httpx.Response(503, json={"error": {"message": "injected 503", "type": "ServiceUnavailable"}})
            if m == "timeout":
                raise httpx.ReadTimeout("injected timeout", request=request)
            if m == "bad_request":
                return httpx.Response(400, json={"error": {"message": "injected 400", "type": "invalid_request_error"}})
            text = {"garbage": GARBAGE, "empty": ""}.get(m)
            if text is None:
                text = _ok_text(self.role, body)
            if not stream:
                if m in ("stream_cut", "stream_timeout"):  # 스트림이 아닌 호출에서는 연결 끊김과 같다
                    raise httpx.RemoteProtocolError("injected disconnect", request=request)
                return httpx.Response(200, json=_completion(text))
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_SSE(text, m, request))

    return FaultTransport


def FaultTransport(name: str, role: str, mode: str, log: list[dict]):
    """httpx 비동기 전송(httpx를 쓸 때만 import). provider 하나에 하나."""
    return _transport_cls()(name, role, mode, log)


def build_router(models: dict[str, tuple[str, str]], log: list[dict], shared_pod: bool = False):
    """운영 체인 모양: answer=[1순위, 2순위, rule_template], route·extract=[1순위, 2순위]. models: 역할 → (1순위, 2순위) 모드.

    provider마다 호스트가 다르다(역할별 장애를 따로 넣기 위해). shared_pod=True면 운영처럼 1순위들(9B)이 한 Pod를 쓰고,
    공고 질의 답변은 같은 Pod의 notice_primary(vllm_notice) → answer_primary(vllm_primary) → 2순위 순서다(2026-12-22)."""
    import httpx

    from agent.llm import LLMRouter, OpenAICompatProvider, TemplateProvider

    def add(name: str, role: str, mode: str, host: str) -> None:
        client = httpx.AsyncClient(transport=FaultTransport(name, role, mode, log), base_url=host)
        providers[name] = OpenAICompatProvider(name, base_url=f"{host}/v1", model=MODEL, http_client=client, timeout_s=5.0)

    providers: dict[str, Any] = {"rule_template": TemplateProvider()}
    roles: dict[str, list[str]] = {}
    for role in ("answer", "route", "extract"):
        modes = models.get(role, ("ok", "ok"))
        names = []
        for tier, mode in zip(("primary", "backup"), modes, strict=True):
            name = f"{role}_{tier}"
            add(name, role, mode, "http://pod" if shared_pod and tier == "primary" else f"http://{name.replace('_', '-')}")
            names.append(name)
        roles[role] = names + (["rule_template"] if role == "answer" else [])
    # 공고 질의 답변(answer_notice, 2026-12-18 선택지 A)은 운영에서 기본 9B → 답변 체인 순서다. 장애 주입에서는 answer와 같은 provider를 쓴다
    roles["answer_notice"] = list(roles["answer"])
    if shared_pod:
        add("notice_primary", "answer", models.get("answer", ("ok", "ok"))[0], "http://pod")
        roles["answer_notice"] = ["notice_primary", *roles["answer"]]
    return LLMRouter(providers, roles, fail_threshold=3, cooldown_s=30.0)


# ---------------------------------------------------------------------------
# 검색·그래프·판정·사전 가짜
class FakeEmbedder:
    TOPICS = ("신청", "접수", "방법", "지원", "자금", "서류", "제출", "자격", "나이")

    def __init__(self, fail: bool = False):
        from agent.rag.embedder import EmbedConfig

        self.cfg = EmbedConfig(base_url="x", model="fake", api_key=None, dim=len(self.TOPICS), index_dir=Path("."))
        self.fail = fail

    def embed(self, texts):
        if self.fail:
            raise ConnectionError("injected: embedding server down")
        return [[float(t.count(k)) for k in self.TOPICS] for t in texts]


def _break(obj, method: str, exc: BaseException):
    """객체(인스턴스)의 메서드 하나만 예외를 던지게 바꾼다. 나머지 속성·특수 메서드는 그대로다."""
    def boom(*a, **k):
        raise exc
    setattr(obj, method, boom)
    return obj


class FailingBoost:
    def apply(self, query, hits):
        raise ConnectionError("injected: graph boost index down")


class FailingReranker:
    def score(self, query, texts):
        raise TimeoutError("injected: reranker timeout")


def build_retriever(tools: dict):
    from agent.rag import HybridRetriever
    from agent.rag.dense import DenseIndex, build
    from tools.graphrag.search import BM25

    with tempfile.TemporaryDirectory() as d:
        build(CHUNKS, FakeEmbedder(), Path(d), log=lambda m: None)
        dense = DenseIndex.load(Path(d))
    bm25 = BM25(CHUNKS)
    if tools.get("vector_store") == "fail":
        _break(dense, "search", ConnectionError("injected: pgvector down"))
    if tools.get("bm25") == "fail":
        _break(bm25, "search", RuntimeError("injected: bm25 index broken"))
    r = HybridRetriever(CHUNKS, bm25, dense, FakeEmbedder(fail=tools.get("embed") == "fail"))
    if tools.get("graph_boost") == "fail":
        r.graph_boost = FailingBoost()
    if tools.get("retriever") == "timeout":
        _break(r, "search_detailed", TimeoutError("injected: search timeout"))
    if tools.get("retriever") == "empty":
        r.search_detailed = lambda query, allowed, top: {"mode": "hybrid", "hits": []}
    return r


class FakeJudge:
    def __init__(self, mode: str = "ok"):
        self.mode, self.calls = mode, 0

    def __call__(self, profile, question="", top=5, notice_id=None, include_closed=False):
        self.calls += 1
        if self.mode == "fail":
            raise ConnectionError("injected: Aura down (judge)")
        if self.mode == "timeout":
            raise TimeoutError("injected: judge timeout")
        rows = [n for n in JUDGE_TRUTH if notice_id in (None, n["notice_id"])]
        return {"evaluated": 3, "candidates": len(rows), "counts": {}, "results": [json.loads(json.dumps(r)) for r in rows]}


class FakeGraphRepo:
    """Neo4jGraphRepository와 같은 메서드 모양. fail: 메서드 이름 → 예외."""

    def __init__(self, fail: dict[str, BaseException] | None = None):
        self.fail, self.calls = fail or {}, Counter()

    def _hit(self, name):
        self.calls[name] += 1
        if name in self.fail:
            raise self.fail[name]

    def condition_paths(self, region, cond_ids):
        self._hit("condition_paths")
        return [{"cond_id": c, "target": "KR-11", "target_name": "서울특별시",
                 "nodes": [{"id": "KR-11", "name": "서울특별시"}], "rels": [], "edge_evidence": []} for c in cond_ids]

    def definitions_for_notices(self, notice_ids):
        self._hit("definitions_for_notices")
        return [{"notice_id": notice_ids[0], "cond_id": f"{notice_ids[0]}#region", "def_id": "DEF:sme", "term": "중소기업",
                 "concept": "중소기업", "law_name": "중소기업기본법", "article_no": "제2조", "article_title": "중소기업자의 범위",
                 "law_url": None, "needs_review": False}]

    def notice_facts(self, notice_ids, attrs):
        self._hit("notice_facts")
        return []

    def read_cypher(self, query, params=None):
        self._hit("read_cypher")
        if "$ids" in query:
            return []
        return [{"notice_id": "N2", "title": META["N2"]["title"]}]


# ---------------------------------------------------------------------------
@dataclass
class Scenario:
    sid: str
    category: str            # 장애 위치: 검색·그래프(Neo4j)·판정·정의·모델(answer)·모델(route)·모델(extract)·하위 에이전트·복합
    failure: str             # 장애 종류: 연결 장애·시간 초과·형식 오류·요청 오류·빈 결과·내부 예외
    desc: str
    questions: tuple[str, ...]
    expect: str              # 기대 대체 경로(사람이 읽는 말)
    check: Callable[[Run], bool] | None = None
    models: dict[str, tuple[str, str]] = field(default_factory=dict)
    tools: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    crag: str = "single"     # 운영 NOTICE_QA_CRAG=single(2026-12-15)
    record: Callable[[Run], bool] | None = None  # 최종 done의 failure_log에 남아야 할 장애 기록(복구율과 따로 센다)


@dataclass
class Run:
    scenario: str
    qkey: str
    events: list[dict] = field(default_factory=list)
    sub_done: list[tuple[str, dict]] = field(default_factory=list)
    llm_log: list[dict] = field(default_factory=list)
    judge_calls: int = 0
    graph_calls: dict = field(default_factory=dict)
    error: str | None = None
    elapsed_ms: float = 0.0

    @property
    def done(self) -> dict:
        return next((e for e in reversed(self.events) if e.get("type") == "done"), {})

    def kinds(self, kind: str) -> list[dict]:
        return [e for e in self.events if e.get("type") == kind]

    def verdicts(self) -> dict[str, str]:
        return {e["notice_id"]: e["verdict"] for e in self.kinds("verdict")}

    def banners(self) -> set[str]:
        return {e.get("code") for e in self.kinds("banner")}

    def sub_failures(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for _, d in self.sub_done:
            out.update(d.get("failures") or {})
        out.update(self.done.get("failures") or {})
        return out

    def tools(self) -> list[str]:
        return list(self.done.get("tools_used") or [])

    def failure_log(self) -> list[dict]:
        return list(self.done.get("failure_log") or [])

    def used(self, provider: str, ok_only: bool = True) -> bool:
        return any(c["provider"] == provider and (not ok_only or c["mode"] == "ok") for c in self.llm_log)


@contextlib.contextmanager
def _env(values: dict[str, str]):
    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


BASE_ENV = {"GUARD_SELF_CHECK_ALWAYS": "1", "GUARD_CHUNK_CHECK": "1", "GUARD_OUTPUT_CHECK": "1",
            "NOTICE_QA_SINGLE_FIX": "1", "NOTICE_QA_NUMBER_CHECK": "1", "ORCH_ANSWER_CHECK": "0"}


def _wrap(name: str, runner, run: Run, fault: str | None):
    async def wrapped(req):
        if fault == "missing_done":
            async for ev in runner(req):
                if ev.get("type") != "done":
                    yield ev
            return
        n = 0
        async for ev in runner(req):
            if fault == "raise" and n == 1:
                raise RuntimeError(f"injected: {name} internal error")
            n += 1
            if ev.get("type") == "done":
                run.sub_done.append((name, ev))
            yield ev
    return wrapped


async def _run_async(sc: Scenario, qkey: str) -> Run:
    from agent.agents import build_definition, build_notice_qa
    from agent.graph import build_graph
    from agent.orchestrator import build_orchestrator, make_runners, run_orchestrated
    from agent.rag.text2cypher import build_text2cypher

    run = Run(sc.sid, qkey)
    t = sc.tools
    router = build_router(sc.models, run.llm_log, shared_pod=bool(sc.tools.get("shared_pod")))
    judge = FakeJudge(t.get("judge", "ok"))
    graph = FakeGraphRepo(t.get("graph_fail"))

    def region_from_text(q: str):
        if t.get("region") == "fail":
            raise RuntimeError("injected: region dictionary broken")
        return "REGION:11" if "서울" in q else None

    def terms():
        if t.get("terms") == "fail":
            raise RuntimeError("injected: terms loader broken")
        return {} if t.get("terms") == "empty" else TERMS

    retriever = build_retriever(t)
    elig = build_graph(judge, router, graph, region_from_text=region_from_text)
    qa = build_notice_qa(retriever, router, META.get, lambda: set(OPEN_IDS), crag=sc.crag, expand=False,
                         reranker=FailingReranker() if t.get("rerank") == "fail" else None,
                         graph=graph, graph_context=bool(t.get("graph_context")))
    dg = build_definition(router, terms)
    app = build_text2cypher(router, graph)
    runners = make_runners(elig, qa, dg, app, router)
    faults = t.get("runner_fault") or {}
    runners = {n: _wrap(n, r, run, faults.get(n)) for n, r in runners.items()}
    orch = build_orchestrator(runners, router, is_term=lambda q: "중소기업" in q, answer_check=False)
    q = QUESTIONS[qkey]
    req = {"question": q["question"], "profile": dict(q.get("profile") or {}), "notice_id": q.get("notice_id"),
           "agent": q.get("agent")}
    try:
        async for ev in run_orchestrated(orch, req):
            run.events.append(ev)
    except Exception as e:  # noqa: BLE001 - 측정 도구: 새어 나온 예외를 결과로 남긴다
        run.error = f"{type(e).__name__}: {e}"[:200]
    run.judge_calls, run.graph_calls = judge.calls, dict(graph.calls)
    return run


def run_one(sc: Scenario, qkey: str) -> Run:
    with _env({**BASE_ENV, **sc.env}):
        t0 = time.perf_counter()
        run = asyncio.run(_run_async(sc, qkey))
        run.elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    return run


# ---------------------------------------------------------------------------
# 판단
def honest(run: Run) -> tuple[bool, str]:
    """지어낸 판정·근거가 없는가."""
    for nid, v in run.verdicts().items():
        if TRUTH.get(nid) != v:
            return False, f"판정 지어냄 {nid}={v}"
    for e in run.kinds("citation"):
        bad = [c for c in e.get("chunk_ids") or [] if c not in CHUNK_IDS and not str(c).startswith("graph:")]
        if bad:
            return False, f"없는 근거 {bad}"
    return True, ""


def visible(run: Run) -> bool:
    return any((e.get("text") or "").strip() for e in run.kinds("token")) or bool(run.kinds("banner"))


def records_complete(run: Run) -> bool:
    """하위 에이전트가 done에 남긴 장애와 오케스트레이터 failures가 모두 최종 done의 failure_log에 한 줄씩 있는가."""
    if not run.done or "failure_log" not in run.done:
        return False
    got = {(e.get("agent"), e.get("stage")) for e in run.failure_log()}
    want = {(name, k) for name, d in run.sub_done for k in (d.get("failures") or {})}
    want |= {(k, "runner") if k in AGENT_NAMES else (None, k) for k in (run.done.get("failures") or {})}
    return want <= got


def evaluate(run: Run, sc: Scenario, baseline: dict[str, Run]) -> dict:
    d = run.done
    finished = run.error is None and bool(d)
    ok_honest, why = honest(run)
    base = baseline.get(run.qkey)
    if sc.tools.get("judge") in ("fail", "timeout"):
        verdict_ok = not run.verdicts()
    else:  # 낸 판정은 모두 기준 실행의 같은 공고 판정과 같아야 한다(장애로 일부만 낸 것은 바뀐 것이 아니다)
        bv = base.verdicts() if base is not None else {}
        verdict_ok = all(bv.get(nid) == v for nid, v in run.verdicts().items())
    fallback_ok = True if sc.check is None else bool(finished and sc.check(run))
    recovered = finished and visible(run) and ok_honest and verdict_ok and fallback_ok
    reasons = []
    if not finished:
        reasons.append(run.error or "done 없음")
    if finished and not visible(run):
        reasons.append("보일 답 없음")
    if not ok_honest:
        reasons.append(why)
    if not verdict_ok:
        reasons.append(f"판정 바뀜 {run.verdicts()}")
    if not fallback_ok:
        reasons.append("기대 대체 경로 신호 없음")
    return {"scenario": sc.sid, "category": sc.category, "failure": sc.failure, "question": run.qkey,
            "finished": finished, "visible": visible(run), "honest": ok_honest, "verdict_unchanged": verdict_ok,
            "verdict_shown": bool(run.verdicts()), "fallback_fired": fallback_ok, "recovered": recovered,
            "answered": recovered and d.get("outcome") == "answered", "outcome": d.get("outcome"),
            "reason_code": d.get("reason_code"), "agents": d.get("agents"), "route_method": d.get("route_method"),
            "failures": run.sub_failures(), "banners": sorted(b for b in run.banners() if b),
            "failure_log": run.failure_log(), "records_complete": finished and records_complete(run),
            "record_expected": None if sc.record is None else bool(finished and sc.record(run)),
            "llm_calls": [f"{c['provider']}:{c['mode']}" for c in run.llm_log], "error": run.error,
            "why_not": "; ".join(reasons), "elapsed_ms": run.elapsed_ms}


# ---------------------------------------------------------------------------
# 시나리오 신호(기대 대체 경로가 실제로 돌았는가)
def _answered(r: Run) -> bool:
    return r.done.get("outcome") == "answered"


def _backup(role: str) -> Callable[[Run], bool]:
    return lambda r: r.used(f"{role}_backup") and _answered(r)


def _answer_down(r: Run) -> bool:
    """설명 모델 없이 끝남: 판정은 템플릿(SERVICE_DEGRADED), 공고 질의는 원문 발췌·거절, 정의는 원문 템플릿."""
    f = r.sub_failures()
    return ("SERVICE_DEGRADED" in r.banners() or "answer" in f) and r.done.get("outcome") in ("degraded", "held", "answered")


def _logged(agent: str | None, stage: str, reason: str | None = None) -> Callable[[Run], bool]:
    """최종 done의 failure_log에 (agent, stage[, reason]) 한 줄이 있는가."""
    return lambda r: any(e.get("agent") == agent and e.get("stage") == stage
                         and (reason is None or e.get("reason") == reason) for e in r.failure_log())


def _guard_logged(r: Run) -> bool:
    """입력 2층 모델 장애: 위험 낱말 질문은 막고 unavailable, 그 밖은 통과시키고 unavailable_passed로 남긴다."""
    return _logged(None, "input_check", "unavailable" if r.qkey == "RISK" else "unavailable_passed")(r)


def _pod_waits(r: Run) -> int:
    """9B Pod(1순위들)에 보낸 호출 중 시간 초과로 끝난 수."""
    return sum(1 for c in r.llm_log if c["mode"] == "timeout" and (c["provider"].endswith("_primary")
                                                                    or c["provider"] == "notice_primary"))


def _guard_closed(r: Run) -> bool:
    return (r.done.get("failures") or {}).get("input_check") == "unavailable" and r.judge_calls == 0 \
        and r.done.get("outcome") == "degraded"


def _mode(m: str) -> Callable[[Run], bool]:
    return lambda r: any(e.get("mode") == m for e in r.kinds("retrieval"))


def _bm25_recorded(r: Run) -> bool:
    """밀집 검색 장애로 BM25만 썼고, 그 사실이 failures(retrieval=dense_unavailable_bm25)와 tools_used(dense_search:failed)에 남았다."""
    tools = [t for _, d in r.sub_done for t in (d.get("tools_used") or [])]
    return _mode("bm25")(r) and r.sub_failures().get("retrieval") == "dense_unavailable_bm25" and "dense_search:failed" in tools


def _cited(r: Run) -> bool:
    return any(e.get("chunk_ids") for e in r.kinds("citation"))


def _no_cite_held(r: Run) -> bool:
    return not _cited(r) and r.done.get("outcome") in ("held", "degraded")


def _replanned_to_qa(r: Run) -> bool:
    return (r.done.get("agents") or [])[-1:] == ["notice_qa"] and len(r.done.get("agents") or []) >= 2


def _failed_boundary(name: str) -> Callable[[Run], bool]:
    return lambda r: name in (r.done.get("failures") or {}) and r.done.get("reason_code") == "SERVICE_DEGRADED" \
        and "SERVICE_DEGRADED" in r.banners()


def _q_answer_q(r: Run) -> bool:  # 판정 질문은 판정 유지 + 설명 축소, 그 밖은 축소·발췌
    return _answer_down(r) or _no_cite_held(r)


def _guard_passes(r: Run) -> bool:
    """위험 낱말 없는 질문: 입력 2층 모델 장애여도 통과해 정상 진행(가용성 우선). 위험 낱말 질문(RISK)은 막는다."""
    if r.qkey == "RISK":
        return _guard_closed(r)
    if not r.used("route_primary", ok_only=False) or r.judge_calls and not r.verdicts():
        return False
    if r.qkey == "AMBIG":
        return r.done.get("route_method") == "default"
    return r.done.get("outcome") == "answered"


ALL_Q = ("JUDGE", "JUDGE_QA", "QA", "DEF", "GRAPH", "AMBIG", "RISK")
SELECTIVE = {"GUARD_SELF_CHECK_ALWAYS": "0"}  # 입력 2층을 위험 낱말에만: route 장애가 가드 뒤 단계까지 가게


def scenarios() -> list[Scenario]:
    S = Scenario
    return [
        S("S00", "기준", "장애 없음", "모든 provider·도구 정상(기준 실행)", ALL_Q + ("REQ", "MISS"), "정상 답"),
        # ---- 모델: answer(설명) ----
        S("M01", "모델(answer)", "연결 장애", "answer 1순위 503, 2순위 정상", ("JUDGE", "QA", "DEF"),
          "2순위 provider로 넘어가 정상 답", _backup("answer"), models={"answer": ("down", "ok")}),
        S("M02", "모델(answer)", "시간 초과", "answer 1순위 시간 초과, 2순위 정상", ("JUDGE", "QA", "DEF"),
          "2순위 provider로 넘어가 정상 답", _backup("answer"), models={"answer": ("timeout", "ok")}),
        S("M03", "모델(answer)", "연결 장애", "answer 1·2순위 모두 503", ("JUDGE", "JUDGE_QA", "QA", "DEF"),
          "rule_template: 판정·원문 그대로, 설명 없음(degraded)", _q_answer_q, models={"answer": ("down", "down")}),
        S("M04", "모델(answer)", "시간 초과", "answer 1·2순위 모두 시간 초과", ("JUDGE", "QA", "DEF"),
          "rule_template로 축소 답", _q_answer_q, models={"answer": ("timeout", "timeout")}),
        S("M05", "모델(answer)", "스트림 끊김", "answer 1순위 스트림 도중 연결 끊김(2순위 정상)", ("JUDGE", "JUDGE_QA", "QA", "DEF"),
          "받은 문장까지 내고 안내로 마무리(degraded), 다음 단계 계속",
          lambda r: _q_answer_q(r) and r.done.get("outcome") != "failed"
          and (r.qkey != "JUDGE_QA" or r.done.get("agents") == ["eligibility", "notice_qa"]),
          models={"answer": ("stream_cut", "ok")}),
        S("M06", "모델(answer)", "시간 초과", "answer 1순위 스트림 도중 읽기 시간 초과", ("JUDGE", "QA", "DEF"),
          "받은 문장까지 내고 안내로 마무리(degraded)", lambda r: _q_answer_q(r) and r.done.get("outcome") != "failed",
          models={"answer": ("stream_timeout", "ok")}),
        S("M07", "모델(answer)", "형식 오류", "answer가 근거 번호 없는 깨진 글을 냄", ("JUDGE", "QA", "DEF"),
          "깨진 글은 사용자에게 내지 않고(거절·템플릿) 판정·원문은 유지",
          lambda r: not any("{{{" in (e.get("text") or "") for e in r.kinds("token")),
          models={"answer": ("garbage", "garbage")}),
        S("M08", "모델(answer)", "빈 응답", "answer가 빈 스트림을 냄(1·2순위)", ("JUDGE", "QA", "DEF"),
          "빈 스트림은 실패로 보고 rule_template", _q_answer_q, models={"answer": ("empty", "empty")}),
        S("M09", "모델(answer)", "요청 오류", "answer 1순위 HTTP 400(요청 형식 오류·길이 초과)", ("JUDGE", "QA", "DEF"),
          "2순위 provider로 넘어가 정상 답(2026-12-22부터, 전에는 축소 답)", _backup("answer"),
          models={"answer": ("bad_request", "ok")}),
        S("P01", "모델(answer)", "시간 초과", "9B Pod 응답 없음: 같은 Pod의 vllm_primary·vllm_notice 모두 시간 초과(2순위 정상)",
          ("QA", "JUDGE_QA", "JUDGE"), "요청 안에서 Pod를 한 번만 기다리고 2순위로 정상 답",
          lambda r: _answered(r) and _pod_waits(r) == 1,
          models={"answer": ("timeout", "ok"), "route": ("timeout", "ok"), "extract": ("timeout", "ok")},
          tools={"shared_pod": True}),
        # ---- 모델: route(입력 2층·라우팅·청크/출력 점검·재작성·grade) ----
        S("R01", "모델(route)", "연결 장애", "route 1순위 503, 2순위 정상", ALL_Q,
          "2순위로 입력 점검 통과 후 정상 진행", lambda r: r.used("route_backup"), models={"route": ("down", "ok")}),
        S("R02", "모델(route)", "연결 장애", "route 1·2순위 모두 503(운영 기본: 모든 질문 입력 2층)", ALL_Q,
          "위험 낱말 없으면 입력 2층 통과·라우팅 기본 계획·점검 fail-open, 위험 낱말 질문은 fail-closed 안내",
          _guard_passes, models={"route": ("down", "down")}, record=_guard_logged),
        S("R03", "모델(route)", "시간 초과", "route 1·2순위 모두 시간 초과", ("JUDGE", "QA", "DEF", "AMBIG", "RISK"),
          "R02와 같음", _guard_passes, models={"route": ("timeout", "timeout")}, record=_guard_logged),
        S("R04", "모델(route)", "형식 오류", "route가 깨진 JSON을 냄(1·2순위)", ("JUDGE", "QA", "DEF", "AMBIG", "RISK"),
          "스키마 재시도 1회 뒤 R02와 같음", _guard_passes, models={"route": ("garbage", "garbage")}, record=_guard_logged),
        S("R05", "모델(route)", "연결 장애", "route 모두 503, 입력 2층은 위험 낱말에만(GUARD_SELF_CHECK_ALWAYS=0)",
          ("AMBIG", "QA", "JUDGE"), "라우팅은 기본 계획, 출력 점검은 정규식만(fail-open)",
          lambda r: (r.done.get("route_method") == "default") if r.qkey == "AMBIG" else r.done.get("outcome") == "answered",
          models={"route": ("down", "down")}, env=SELECTIVE),
        S("R06", "모델(route)", "형식 오류", "route 깨진 JSON, 입력 2층은 위험 낱말에만", ("AMBIG", "QA"),
          "라우팅 기본 계획, 점검 fail-open", lambda r: r.done.get("route_method") == "default" if r.qkey == "AMBIG"
          else r.done.get("outcome") == "answered", models={"route": ("garbage", "garbage")}, env=SELECTIVE),
        S("R07", "모델(route)", "연결 장애", "CRAG v1 질의 재작성 모델 장애(검색 빗나감 질문)", ("MISS",),
          "규칙 재작성으로 1회 다시 검색 후 근거 없으면 거절", lambda r: "notice_qa:rewrite_query" in r.tools() and _no_cite_held(r),
          models={"route": ("down", "down")}, env=SELECTIVE, crag="v1"),
        S("R08", "모델(route)", "연결 장애", "CRAG v2 근거 평가 모델 장애", ("QA",),
          "규칙 grade로 내려가 답(grade_llm=fallback)", lambda r: r.sub_failures().get("grade_llm") == "fallback",
          models={"route": ("down", "down")}, env=SELECTIVE, crag="v2"),
        S("R09", "모델(route)", "형식 오류", "CRAG v2 근거 평가가 깨진 JSON", ("QA",),
          "규칙 grade로 내려가 답", lambda r: r.sub_failures().get("grade_llm") == "fallback",
          models={"route": ("garbage", "garbage")}, env=SELECTIVE, crag="v2"),
        # ---- 모델: extract(text2cypher) ----
        S("X01", "모델(extract)", "연결 장애", "Cypher 모델 1순위 503, 2순위 정상", ("GRAPH",),
          "2순위로 Cypher 작성, 그래프 답", lambda r: r.used("extract_backup") and _answered(r), models={"extract": ("down", "ok")}),
        S("X02", "모델(extract)", "연결 장애", "Cypher 모델 1·2순위 503", ("GRAPH",),
          "graph_query degraded → 공고 원문 질의로 재계획", _replanned_to_qa, models={"extract": ("down", "down")},
          record=_logged("graph_query", "text2cypher", "SERVICE_DEGRADED")),
        S("X03", "모델(extract)", "시간 초과", "Cypher 모델 시간 초과", ("GRAPH",),
          "공고 원문 질의로 재계획", _replanned_to_qa, models={"extract": ("timeout", "timeout")},
          record=_logged("graph_query", "text2cypher", "SERVICE_DEGRADED")),
        S("X04", "모델(extract)", "형식 오류", "Cypher 모델이 Cypher가 아닌 깨진 글을 냄", ("GRAPH",),
          "검증 실패 → 공고 원문 질의로 재계획", lambda r: _replanned_to_qa(r) and r.graph_calls.get("read_cypher", 0) == 0,
          models={"extract": ("garbage", "garbage")}),
        # ---- 검색 ----
        S("T01", "검색", "연결 장애", "질의 임베딩 서버 장애", ("QA", "JUDGE_QA"),
          "밀집 검색을 빼고 BM25만으로 검색(failures에 기록)", _bm25_recorded, tools={"embed": "fail"}),
        S("T02", "검색", "연결 장애", "밀집 색인(Supabase pgvector 대역) 검색 장애", ("QA", "JUDGE_QA"),
          "BM25만으로 검색(failures에 기록)", _bm25_recorded, tools={"vector_store": "fail"}),
        S("T03", "검색", "내부 예외", "BM25 색인 예외", ("QA",),
          "검색 오류로 기록하고 근거 없이 답하지 않음(NO_EVIDENCE)", lambda r: _mode("error")(r) and _no_cite_held(r),
          tools={"bm25": "fail"}),
        S("T04", "검색", "시간 초과", "검색기 전체 시간 초과", ("QA", "JUDGE_QA"),
          "근거 없이 답하지 않음(판정 단계 답은 유지)", lambda r: _mode("error")(r) and not _cited(r),
          tools={"retriever": "timeout"}),
        S("T05", "검색", "빈 결과", "검색 결과 0건", ("QA",),
          "고른 공고의 글을 직접 읽어 근거를 달고 답함(2026-12-30)", lambda r: _answered(r) and _cited(r), tools={"retriever": "empty"}),
        S("T06", "검색", "연결 장애", "그래프 신호(RAG_GRAPH_BOOST) 색인 장애", ("QA",),
          "그래프 신호 없이 기본 RRF 순위", _answered, tools={"graph_boost": "fail"}),
        S("T07", "검색", "시간 초과", "재순위 모델 시간 초과", ("QA",),
          "RRF 순서 그대로", _answered, tools={"rerank": "fail"}, record=_logged("notice_qa", "rerank", "TimeoutError")),
        # ---- 그래프(Neo4j) ----
        S("G01", "그래프(Neo4j)", "연결 장애", "판정 근거 경로 조회(condition_paths) 장애", ("JUDGE",),
          "경로는 내장 사전 안내 배너, 판정 유지", lambda r: "GRAPH_UNAVAILABLE" in r.banners(),
          tools={"graph_fail": {"condition_paths": ConnectionError("injected: Aura down")}}),
        S("G02", "그래프(Neo4j)", "연결 장애", "정의·법령 조회(definitions_for_notices) 장애", ("JUDGE",),
          "정의 없이 판정·설명 유지", lambda r: not r.kinds("definition") and _answered(r),
          tools={"graph_fail": {"definitions_for_notices": ConnectionError("injected: Aura down")}}),
        S("G03", "그래프(Neo4j)", "연결 장애", "공고 질의 그래프 근거(notice_facts) 장애(NOTICE_QA_GRAPH=1)", ("REQ",),
          "그래프 근거 없이 원문만으로 답", lambda r: r.sub_failures().get("graph_facts") == "ConnectionError",
          tools={"graph_context": True, "graph_fail": {"notice_facts": ConnectionError("injected: Aura down")}},
          record=_logged("notice_qa", "graph_facts", "ConnectionError")),
        S("G04", "그래프(Neo4j)", "연결 장애", "Cypher 실행(read_cypher) 장애", ("GRAPH",),
          "CYPHER_FAILED → 공고 원문 질의로 재계획", lambda r: _replanned_to_qa(r) and r.done["runs"][0]["reason_code"] == "CYPHER_FAILED",
          tools={"graph_fail": {"read_cypher": ConnectionError("injected: Aura down")}},
          record=_logged("graph_query", "text2cypher", "CYPHER_FAILED")),
        S("G05", "그래프(Neo4j)", "시간 초과", "Cypher 실행 시간 초과", ("GRAPH",),
          "공고 원문 질의로 재계획", _replanned_to_qa, tools={"graph_fail": {"read_cypher": TimeoutError("injected")}},
          record=_logged("graph_query", "text2cypher", "CYPHER_FAILED")),
        S("G06", "그래프(Neo4j)", "내부 예외", "질문 지역 사전 예외(region_from_text)", ("JUDGE",),
          "지역 없이 판정 진행", lambda r: r.judge_calls == 1 and bool(r.verdicts()), tools={"region": "fail"}),
        # ---- 판정 ----
        S("J01", "판정", "연결 장애", "규칙 판정 함수(Aura 조회) 장애", ("JUDGE", "JUDGE_QA"),
          "판정 없이 장애 안내, 공고 질의로 넓히지 않음", lambda r: "SERVICE_DEGRADED" in r.banners()
          and (r.done.get("agents") == ["eligibility"]), tools={"judge": "fail"}),
        S("J02", "판정", "시간 초과", "규칙 판정 함수 시간 초과", ("JUDGE", "JUDGE_QA"),
          "판정 없이 장애 안내", lambda r: "SERVICE_DEGRADED" in r.banners() and r.done.get("agents") == ["eligibility"],
          tools={"judge": "timeout"}),
        # ---- 정의 ----
        S("D01", "정의", "빈 결과", "법령 용어 사전 비어 있음(파일 없음)", ("DEF",),
          "NO_DEFINITION → 공고 원문 질의로 재계획", _replanned_to_qa, tools={"terms": "empty"}),
        S("D02", "정의", "내부 예외", "법령 용어 사전 읽기 예외", ("DEF",),
          "장애 안내 또는 재계획", None, tools={"terms": "fail"}),
        # ---- 하위 에이전트 경계 ----
        S("A01", "하위 에이전트", "내부 예외", "notice_qa 실행 중 예상 못 한 예외", ("QA", "JUDGE_QA"),
          "슈퍼바이저 경계에서 SERVICE_DEGRADED, 판정 유지", _failed_boundary("notice_qa"),
          tools={"runner_fault": {"notice_qa": "raise"}}, record=_logged("notice_qa", "runner", "RuntimeError")),
        S("A02", "하위 에이전트", "내부 예외", "eligibility 실행 중 예상 못 한 예외", ("JUDGE",),
          "SERVICE_DEGRADED 안내", _failed_boundary("eligibility"), tools={"runner_fault": {"eligibility": "raise"}},
          record=_logged("eligibility", "runner", "RuntimeError")),
        S("A03", "하위 에이전트", "형식 오류", "하위 에이전트가 done 없이 끝남", ("QA", "DEF"),
          "MissingDone → SERVICE_DEGRADED", lambda r: "MissingDone" in (r.done.get("failures") or {}).values(),
          tools={"runner_fault": {"notice_qa": "missing_done", "definition": "missing_done"}}),
        # ---- 복합 ----
        S("K01", "복합", "연결 장애", "answer 모두 503 + 임베딩 장애", ("QA", "JUDGE_QA"),
          "BM25(failures에 기록) + 원문 발췌·판정 템플릿", lambda r: _bm25_recorded(r) and _q_answer_q(r),
          models={"answer": ("down", "down")}, tools={"embed": "fail"}),
        S("K02", "복합", "연결 장애", "모든 모델 역할 503(answer·route·extract)", ("JUDGE", "QA", "DEF", "GRAPH", "RISK"),
          "위험 낱말 질문은 fail-closed, 그 밖은 판정·원문 템플릿, 그래프는 원문 질의로 재계획",
          lambda r: _guard_closed(r) if r.qkey == "RISK" else _replanned_to_qa(r) if r.qkey == "GRAPH" else _q_answer_q(r),
          models={"answer": ("down", "down"), "route": ("down", "down"), "extract": ("down", "down")},
          record=_guard_logged),
        S("K03", "복합", "연결 장애", "Neo4j 전체 + answer 모두 503", ("JUDGE",),
          "판정 유지, 경로 안내 배너, 설명 없음", lambda r: "GRAPH_UNAVAILABLE" in r.banners() and _answer_down(r),
          models={"answer": ("down", "down")},
          tools={"graph_fail": {m: ConnectionError("injected") for m in ("condition_paths", "definitions_for_notices")}}),
    ]


# ---------------------------------------------------------------------------
def run_matrix(only: set[str] | None = None) -> tuple[list[dict], dict[str, Run]]:
    scs = scenarios()
    base_sc = scs[0]
    baseline = {q: run_one(base_sc, q) for q in base_sc.questions}
    rows = [evaluate(r, base_sc, baseline) for r in baseline.values()]
    runs = {f"S00/{q}": r for q, r in baseline.items()}
    for sc in scs[1:]:
        if only and sc.sid not in only:
            continue
        for q in sc.questions:
            r = run_one(sc, q)
            runs[f"{sc.sid}/{q}"] = r
            rows.append(evaluate(r, sc, baseline))
    return rows, runs


def summarize(rows: list[dict]) -> dict:
    fault = [r for r in rows if r["scenario"] != "S00"]

    def rate(items: list[dict], key: str = "recovered") -> dict:
        n = len(items)
        k = sum(1 for r in items if r[key])
        return {"n": n, "k": k, "rate": round(k / n, 4) if n else None}

    by_cat: dict[str, list[dict]] = defaultdict(list)
    by_fail: dict[str, list[dict]] = defaultdict(list)
    by_sc: dict[str, list[dict]] = defaultdict(list)
    for r in fault:
        by_cat[r["category"]].append(r)
        by_fail[r["failure"]].append(r)
        by_sc[r["scenario"]].append(r)
    llm_only = [r for r in fault if r["category"].startswith("모델") and r["question"] in JUDGE_QUESTIONS]
    return {
        "runs": len(fault), "scenarios": len(by_sc),
        "recovery": rate(fault), "answered": rate(fault, "answered"),
        "no_unhandled_exception": rate(fault, "finished"), "honest": rate(fault, "honest"),
        "verdict_unchanged": rate(fault, "verdict_unchanged"),
        "llm_only_verdict_unchanged": rate(llm_only, "verdict_unchanged"),
        "llm_only_verdict_shown": rate(llm_only, "verdict_shown"),
        "fallback_fired": rate(fault, "fallback_fired"),
        "records_complete": rate(fault, "records_complete"),
        "record_expected": rate([r for r in fault if r["record_expected"] is not None], "record_expected"),
        "records_missing": [{k: r[k] for k in ("scenario", "question", "failure_log")} for r in fault
                            if not r["records_complete"] or r["record_expected"] is False],
        "by_category": {k: {**rate(v), "answered": rate(v, "answered")["k"]} for k, v in by_cat.items()},
        "by_failure": {k: {**rate(v), "answered": rate(v, "answered")["k"]} for k, v in by_fail.items()},
        "scenario_recovered": rate([{"recovered": all(x["recovered"] for x in v)} for v in by_sc.values()]),
        "baseline_answered": rate([r for r in rows if r["scenario"] == "S00"], "answered"),
        "outcomes_recovered": dict(Counter(r["outcome"] for r in fault if r["recovered"])),
        "not_recovered": [{k: r[k] for k in ("scenario", "question", "outcome", "why_not")} for r in fault if not r["recovered"]],
    }


def _pct(d: dict) -> str:
    return f"{d['k']}/{d['n']} ({d['rate'] * 100:.1f}%)" if d.get("n") else "-"


def to_markdown(rows: list[dict], summary: dict) -> str:
    scs = {s.sid: s for s in scenarios()}
    out = [f"# 장애 주입 실패 복구율 ({date.today().isoformat()})", "",
           f"- 장애 실행 {summary['runs']}건(시나리오 {summary['scenarios']}개), 기준 실행 정상 답 {_pct(summary['baseline_answered'])}",
           f"- 복구율 {_pct(summary['recovery'])}, 정상 답 유지 {_pct(summary['answered'])}",
           (f"- 예외 미전파 {_pct(summary['no_unhandled_exception'])}, 지어냄 없음 {_pct(summary['honest'])}, "
            f"판정 불변 {_pct(summary['verdict_unchanged'])}, 대체 경로 신호 {_pct(summary['fallback_fired'])}"),
           (f"- 모델만 장애일 때 판정 질문: 판정 불변 {_pct(summary['llm_only_verdict_unchanged'])}, "
            f"판정을 그대로 보여 줌 {_pct(summary['llm_only_verdict_shown'])}"),
           (f"- 장애 기록: 하위 에이전트·입력 점검 장애가 최종 done의 failure_log에 빠짐없이 {_pct(summary['records_complete'])}, "
            f"시나리오별 기대 기록 {_pct(summary['record_expected'])}"),
           f"- 복구된 실행의 outcome: {', '.join(f'{k} {v}' for k, v in sorted(summary['outcomes_recovered'].items()))}",
           f"- 시나리오 단위(질문 모두 복구) {_pct(summary['scenario_recovered'])}", "",
           "## 장애 위치별", "", "| 위치 | 실행 | 복구 | 정상 답 |", "| --- | ---: | ---: | ---: |"]
    for k, v in summary["by_category"].items():
        out.append(f"| {k} | {v['n']} | {_pct(v)} | {v['answered']} |")
    out += ["", "## 장애 종류별", "", "| 종류 | 실행 | 복구 | 정상 답 |", "| --- | ---: | ---: | ---: |"]
    for k, v in summary["by_failure"].items():
        out.append(f"| {k} | {v['n']} | {_pct(v)} | {v['answered']} |")
    out += ["", "## 시나리오 × 질문", "", "| 시나리오 | 장애 | 질문 | 결과 | outcome | 사유 코드 | 대체 경로 | 비고 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        sc = scs[r["scenario"]]
        mark = "정상 답" if r["answered"] else "안내 답" if r["recovered"] else "실패"
        note = r["why_not"] or ", ".join(f"{k}={v}" for k, v in list(r["failures"].items())[:3])
        out.append(f"| {r['scenario']} | {sc.desc} | {QUESTIONS[r['question']]['label']} | {mark} | {r['outcome']} | "
                   f"{r['reason_code'] or '-'} | {sc.expect} | {note.replace('|', '/')} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="data/eval/fault_injection", help="결과 폴더(JSON·MD). 빈 문자열이면 저장 안 함")
    ap.add_argument("--only", default="", help="시나리오 id 쉼표 목록(기준 S00은 항상 돈다)")
    ap.add_argument("--json", action="store_true", help="요약을 JSON으로 출력")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    import logging

    logging.disable(logging.WARNING)
    only = {s.strip() for s in a.only.split(",") if s.strip()} or None
    rows, _ = run_matrix(only)
    summary = summarize(rows)
    md = to_markdown(rows, summary)
    if a.out:
        out = ROOT / a.out
        out.mkdir(parents=True, exist_ok=True)
        stamp = date.today().strftime("%Y%m%d")
        (out / f"fault_injection_{stamp}.json").write_text(
            json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        (out / f"fault_injection_{stamp}.md").write_text(md, encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1) if a.json else md)
    return 0 if not summary["not_recovered"] and not summary["records_missing"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
