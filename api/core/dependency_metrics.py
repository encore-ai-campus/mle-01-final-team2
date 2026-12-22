"""외부 의존(LLM·검색·Neo4j·Supabase)이 예비 경로로 내려갔는지 세는 지표(2026-12-22 장애 복구 점검).

사용자에게는 답이 나가지만 예비 경로가 대신하는 상태(9B가 죽어 OpenAI가 답함, 벡터가 죽어 BM25만 씀)를 알림으로 드러낸다.
- `jiwongak_llm_calls_total{role,provider,result}`: result = primary / fallback(자체 호스팅 예비) /
  external_fallback(자체 모델 대신 외부 유료 모델) / template(모델 없이 규칙 문구) / failed(모두 실패) / bad_output(형식이 깨진 출력)
- `jiwongak_search_total{mode,reason}`: hybrid는 reason=none, bm25는 not_ready(벡터 색인·임베딩 없음) / error(임베딩·벡터 검색 실패)
- `jiwongak_dependency_calls_total{dependency,result}`: neo4j·supabase, ok / unavailable(접속·인증·5xx·429) / query_error(질의·요청 오류)

라벨은 설정 파일의 역할·provider 이름과 위의 정해진 값만 쓴다. 질문·주소·표 이름·오류 문장은 넣지 않는다.
객체를 감싸기만 하므로 agent/ 코드와 응답은 바뀌지 않는다. 세다가 실패해도 원래 호출 결과를 그대로 돌려준다.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from functools import wraps
from typing import Any

from prometheus_client import Counter

log = logging.getLogger("jiwongak.metrics")

# registry=None: 앱(시험에서는 여러 개)마다 Metrics가 자기 registry에 등록한다
LLM_CALLS = Counter("jiwongak_llm_calls_total", "모델 호출 결과 수(예비 전환 포함)", ["role", "provider", "result"], registry=None)
SEARCHES = Counter("jiwongak_search_total", "공고 검색 수(벡터+BM25 또는 BM25만)", ["mode", "reason"], registry=None)
DEPENDENCY_CALLS = Counter("jiwongak_dependency_calls_total", "외부 저장소 호출 결과 수", ["dependency", "result"], registry=None)
COUNTERS = (LLM_CALLS, SEARCHES, DEPENDENCY_CALLS)

RESULTS = ("ok", "unavailable", "query_error")
# 질의가 틀린 것이 아니라 DB를 못 쓰는 상태인 Neo4j 오류. 드라이버를 import하지 않으려고 이름으로 본다
NEO4J_DOWN = {"ServiceUnavailable", "SessionExpired", "TransientError", "DatabaseUnavailable", "AuthError", "OSError"}


def _safe(fn: Callable[[], None]) -> None:
    try:
        fn()
    except Exception as e:  # noqa: BLE001 — 지표 때문에 요청이 실패하면 안 된다
        log.warning("metric count failed: %s", type(e).__name__)


# ---------- LLM ----------
def _classify(chain: list, provider: str) -> str:
    p = next((x for x in chain if x.name == provider), None)
    if p is None or chain[0].name == provider:
        return "primary"
    if getattr(p, "kind", None) == "template":
        return "template"
    if p.data_policy == "external" and chain[0].data_policy != "external":
        return "external_fallback"
    return "fallback"


def watch_router(router):
    """모델 라우터의 generate·open_stream을 세는 함수로 감싼다(같은 객체를 돌려준다)."""
    generate, open_stream = router.generate, router.open_stream

    def count(role: str, provider: str | None, result: str | None = None) -> None:
        role = role if role in router.roles else "other"
        LLM_CALLS.labels(role, provider or "none", result or _classify(router.chain(role), provider)).inc()

    def failed(role: str, e: Exception) -> None:
        # LLMOutputError(깨진 출력)와 AllProvidersFailed만 센다. 취소(CancelledError)는 사용자가 떠난 것이라 여기 오지 않는다
        count(role, None, "bad_output" if type(e).__name__ == "LLMOutputError" else "failed")

    @wraps(generate)
    async def _generate(role, *a, **kw):
        try:
            c = await generate(role, *a, **kw)
        except Exception as e:
            _safe(lambda e=e: failed(role, e))
            raise
        _safe(lambda: count(role, c.provider))
        return c

    @wraps(open_stream)
    async def _open_stream(role, *a, **kw):
        try:
            h = await open_stream(role, *a, **kw)
        except Exception as e:
            _safe(lambda e=e: failed(role, e))
            raise
        _safe(lambda: count(role, h.provider))
        return h

    def init() -> None:  # 0부터 보이게 미리 만든다. 처음 생긴 계열의 첫 건은 Prometheus increase()가 세지 못한다
        for role in router.roles:
            chain = router.chain(role)
            for p in chain:
                LLM_CALLS.labels(role, p.name, _classify(chain, p.name))
            LLM_CALLS.labels(role, "none", "failed")

    _safe(init)
    router.generate, router.open_stream = _generate, _open_stream
    return router


# ---------- 검색 ----------
def watch_retriever(retriever):
    """하이브리드 검색기의 search_detailed를 감싼다. search()도 이것을 거친다."""
    search = retriever.search_detailed

    def count(out: dict) -> None:
        if out.get("mode") == "hybrid":
            SEARCHES.labels("hybrid", "none").inc()
        elif not retriever.dense_ready:
            SEARCHES.labels("bm25", "not_ready").inc()
        elif retriever.last_error:
            SEARCHES.labels("bm25", "error").inc()
        # 그 밖(빈 질의·허용 공고 없음)은 벡터 장애가 아니므로 세지 않는다

    @wraps(search)
    def _search(*a, **kw):
        out = search(*a, **kw)
        _safe(lambda: count(out))
        return out

    for labels in (("hybrid", "none"), ("bm25", "not_ready"), ("bm25", "error")):
        SEARCHES.labels(*labels)
    retriever.search_detailed = _search
    return retriever


# ---------- 저장소 ----------
def _init_dependency(name: str) -> None:
    for r in RESULTS:
        DEPENDENCY_CALLS.labels(name, r)


def _neo4j_result(e: BaseException) -> str:
    cause = e.__cause__ or e
    return "unavailable" if NEO4J_DOWN & {c.__name__ for c in type(cause).__mro__} else "query_error"


def watch_graph(repo, methods: Iterable[str] = ("_read", "read_cypher")):
    """Neo4j 저장소의 읽기 두 곳(_read·read_cypher)을 감싼다. 모든 조회가 둘 중 하나를 거친다. None이면 그대로."""
    if repo is None:
        return None

    def wrap(fn):
        @wraps(fn)
        def _call(*a, **kw):
            try:
                out = fn(*a, **kw)
            except Exception as e:
                _safe(lambda e=e: DEPENDENCY_CALLS.labels("neo4j", _neo4j_result(e)).inc())
                raise
            _safe(lambda: DEPENDENCY_CALLS.labels("neo4j", "ok").inc())
            return out
        return _call

    _init_dependency("neo4j")
    for m in methods:
        setattr(repo, m, wrap(getattr(repo, m)))
    return repo


def _http_result(status: Any) -> str:
    if not isinstance(status, int) or status < 400:
        return "ok"
    return "unavailable" if status >= 500 or status in (401, 403, 429) else "query_error"


class CountedClient:
    """Supabase HTTP 클라이언트를 감싸 호출 결과를 센다. 나머지 속성은 원래 클라이언트로 넘긴다."""

    def __init__(self, client: Any):
        self._client = client
        _init_dependency("supabase")

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._client, name)
        if name not in ("get", "post", "patch", "delete"):
            return attr

        def _call(*a, **kw):
            try:
                r = attr(*a, **kw)
            except Exception:
                _safe(lambda: DEPENDENCY_CALLS.labels("supabase", "unavailable").inc())
                raise
            _safe(lambda: DEPENDENCY_CALLS.labels("supabase", _http_result(getattr(r, "status_code", None))).inc())
            return r
        return _call
