"""FastAPI 의존성. 시험에서는 app.dependency_overrides로 가짜 서비스·라우터·그래프를 넣는다."""
from __future__ import annotations

import threading
from copy import copy
from functools import lru_cache, wraps

from fastapi import Depends

from ..core import dependency_metrics as watch
from ..core.config import get_settings
from ..core.readiness import Readiness
from ..services.eligibility import (
    EligibilityService,
    EngineEligibilityService,
    judge_for_agent,
    region_from_question,
    region_label,
)
from ..services.notices import NoticeService


def _once(fn):
    """인자 없는 의존성을 한 번만 만든다(lru_cache + 잠금).

    lru_cache만 쓰면 첫 요청 여러 개가 동시에 들어올 때 캐시가 차기 전에 저마다 만든다. 화면 첫 로드가 요청 5~6개를
    한꺼번에 보내 판정 엔진(약 300MB)이 6번 올라가 메모리가 2GB를 넘던 문제(2026-12-05, 운영 1.25GB·스왑의 원인)."""
    cached = lru_cache(fn)
    lock = threading.RLock()

    @wraps(fn)
    def wrapper():
        if cached.cache_info().currsize:
            return cached()
        with lock:
            return cached()

    wrapper.cache_info = cached.cache_info
    wrapper.cache_clear = cached.cache_clear
    return wrapper


@_once
def get_eligibility_service() -> EligibilityService:
    return EngineEligibilityService(use_cleaned=get_settings().use_cleaned)


# 준비 상태(/health/ready·지표). 이름을 부를 때 찾아 시험에서 바꿔 끼울 수 있게 한다
readiness = Readiness(lambda: get_eligibility_service(), lambda: bool(get_eligibility_service.cache_info().currsize))


@_once
def data_snapshot() -> str | None:
    """정리층 스냅샷 이름(data/cleaned/LATEST). 없으면 None."""
    from tools.graphrag import cleaned

    if not cleaned.available():
        return None
    return (cleaned.CLEANED / "LATEST").read_text().strip()


@_once
def cleaned_raw() -> dict[str, dict]:
    """정리층 원본 공고(ID별). 운영 현황(M-01)의 기간 상태용. 한 번만 읽는다."""
    from ..services.notices import load_cleaned_raw

    return load_cleaned_raw()


def get_response_meta(service: EligibilityService = Depends(get_eligibility_service)):
    """응답 공통 meta(명세 §2.1). 판정·공고 응답에 붙인다."""
    from ..schemas.common import ResponseMeta
    from ..services.meta import response_meta

    settings = get_settings()
    engine = getattr(service, "_engine", None)
    return ResponseMeta(**response_meta(engine.notices if engine is not None else [], stale_hours=settings.stale_hours,
                                        model=settings.llm_model, data_snapshot=data_snapshot()))


@_once
def get_notice_service() -> NoticeService:
    """공고 목록(N-01). 판정 서비스와 같은 엔진을 써서 데이터를 한 번만 읽는다."""
    return NoticeService(get_eligibility_service()._engine, raw_loader=cleaned_raw, documents=get_document_chunks)  # 정리층 원본은 운영 현황·알림과 한 벌을 같이 쓴다


@_once
def get_llm_router():
    """config/models.yaml + 환경변수로 만든 모델 라우터. VLLM_BASE_URL이 없으면 템플릿 단계만 남는다(설명 없이 판정만)."""
    from agent.llm import load_router

    return watch.watch_router(load_router())


@_once
def get_form_store():
    """공고 첨부 양식의 항목(tools/extract_form_fields.py 결과). 파일이 없으면 비어 있다(N-04 → FORM_CHECK_NEEDED)."""
    from ..services.application_draft import FormStore

    return FormStore.load()


@_once
def get_form_file_names() -> dict[str, list[str]]:
    """공고 ID → 신청 양식 파일 이름. 파일이 없으면 비어 있다."""
    from ..services.application_draft import form_file_names

    return form_file_names()


@_once
def get_document_chunks() -> dict[str, list[dict]]:
    """공고 ID → 첨부의 제출 서류 구역과 어느 구역에도 들지 못한 글(정리층 documents.jsonl). 파일이 없는 스냅샷이면 비어 있다."""
    import json

    from tools.graphrag import cleaned

    out: dict[str, list[dict]] = {}
    path = cleaned.CLEANED / (data_snapshot() or "") / "documents.jsonl"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                c = json.loads(line)
                out.setdefault(c["notice_id"], []).append(c)
    return out


@_once
def get_graph_repo():
    """Neo4j 읽기 전용 저장소. NEO4J_* 설정이 없으면 None(경로는 평가기 결과로, 정의는 생략)."""
    from ..repositories.graph import from_settings

    return watch.watch_graph(from_settings(get_settings()))


_GRAPHS: dict[tuple[int, int, int], object] = {}


def get_agent_graph(service: EligibilityService = Depends(get_eligibility_service), router=Depends(get_llm_router),
                    graph=Depends(get_graph_repo)):
    """판정 서비스·모델 라우터·그래프 저장소를 묶은 에이전트 그래프. 같은 조합이면 한 번만 만든다."""
    key = (id(service), id(router), id(graph))
    if key not in _GRAPHS:
        from agent.graph import build_graph

        _GRAPHS[key] = build_graph(judge_for_agent(service), router, graph, region_from_text=region_from_question)
    return _GRAPHS[key]


@_once
def get_retriever():
    """하이브리드 검색기(BM25 + 벡터 RRF, agent/rag). 엔진 청크를 쓰므로 실제 엔진이 있을 때만 만든다.
    판정 서비스의 후보 검색에도 붙인다(설계서 §7 "후보 검색(하이브리드)"). 벡터 색인이 없으면 BM25만."""
    service = get_eligibility_service()
    engine = getattr(service, "_engine", None)
    if engine is None:
        return None
    # 그래프 신호(RAG_GRAPH_BOOST)가 켜져 있을 때만 Neo4j 저장소를 넘겨 색인을 Neo4j에서 만든다(끔이면 예전 호출 그대로)
    from agent.llm.router import _env_map
    from agent.rag import from_env
    from agent.rag.embedder import REPO

    env = _env_map(REPO / ".env")
    try:
        graph_enabled = float(env.get("RAG_GRAPH_BOOST", "0") or 0) > 0
    except (TypeError, ValueError):
        graph_enabled = False
    kw = {"graph_repo": get_graph_repo()} if graph_enabled else {}
    r = watch.watch_retriever(from_env(engine.chunks, engine.bm25, **kw))
    if hasattr(service, "attach_retriever"):
        service.attach_retriever(r)
    return r


_ORCH: dict[tuple[int, int, int], object] = {}


def prepare_search_dependencies(service, *, discovery_metadata: list[dict], qa_metadata: list[dict]) -> dict:
    """Prepare an explicit offline eligibility context; never change startup DI.

    The caller owns this context's lifetime. Recreate it on source, metadata or
    search configuration changes; do not mutate its chunk lists. Only fixed
    default BM25/Hybrid settings are supported here, with no Dense path lookup.
    Separate Hybrid instances isolate purpose-local errors and query caches;
    identical filtered data shares the read-only BM25 index.
    """
    from agent.rag.hybrid import HybridRetriever

    source = service._engine
    discovery = source.with_search_eligibility(discovery_metadata)
    qa = source.with_search_eligibility(qa_metadata, reuse=discovery)
    discovery_retriever = HybridRetriever(discovery.chunks, discovery.bm25)
    qa_retriever = HybridRetriever(qa.chunks, qa.bm25)
    staged_service = copy(service)
    staged_service._engine = discovery
    staged_service._chunks_by = None  # Never retain excerpts from the source service.
    staged_service.attach_retriever(discovery_retriever)
    return {"service": staged_service, "discovery_engine": discovery, "notice_qa_engine": qa,
            "discovery_retriever": discovery_retriever, "notice_qa_retriever": qa_retriever,
            "orchestrators": {}}


def get_search_orchestrator(prepared: dict, router=None, graph=None):
    """Build runners from an explicit eligibility context, cached only within it."""
    from agent.graph import build_graph

    key = (id(router), id(graph))
    cache = prepared["orchestrators"]
    if key not in cache:
        service = prepared["service"]
        agent_graph = build_graph(judge_for_agent(service), router, graph, region_from_text=region_from_question)
        app = _orchestrator_for_retriever(agent_graph, router, service, graph, prepared["notice_qa_retriever"])
        # Strong references prevent identity reuse during the context lifetime.
        cache[key] = (router, graph, app)
    return cache[key][2]


def get_orchestrator(agent_graph=Depends(get_agent_graph), router=Depends(get_llm_router),
                     service: EligibilityService = Depends(get_eligibility_service),
                     graph=Depends(get_graph_repo)):
    """슈퍼바이저 오케스트레이터: 자격 판정(agent_graph) + 공고 질의(RAG) + 용어 정의 + 그래프 조회(text2cypher).
    같은 조합이면 한 번만 만든다. 그래프 저장소나 모델 라우터가 없으면 그래프 조회는 공고 질의가 대신한다."""
    engine = getattr(service, "_engine", None)
    retriever = get_retriever() if engine is not None else None
    key = (id(agent_graph), id(router), id(retriever), id(graph))
    if key not in _ORCH:
        _ORCH[key] = _orchestrator_for_retriever(agent_graph, router, service, graph, retriever)
    return _ORCH[key]


def _orchestrator_for_retriever(agent_graph, router, service, graph, retriever):
    """Keep runner construction identical for startup and staged search contexts."""
    engine = getattr(service, "_engine", None)
    from agent.agents import build_definition, build_notice_qa, find_term, load_terms
    from agent.orchestrator import build_orchestrator, make_runners
    from agent.rag.text2cypher import build_text2cypher

    qa = None
    if retriever is not None:
        def meta(nid):
            return engine.by_id.get(nid)

        # graph: 자격 질문의 그래프 근거(NOTICE_QA_GRAPH=1일 때만 쓴다. 기본 끔)
        qa = build_notice_qa(retriever, router, meta, lambda: {n["notice_id"] for n in engine.notices if engine.is_open(n)},
                             graph=graph, form_files=lambda nid: get_form_file_names().get(nid, []),
                             documents=lambda nid: get_document_chunks().get(nid, []))
    terms_cache: dict = {}

    def terms() -> dict:
        if not terms_cache:
            try:
                terms_cache.update(load_terms())
            except (OSError, KeyError, ValueError) as e:  # 법령 파일이 없는 환경(시험·CI): 정의 없음
                import logging

                logging.getLogger("jiwongak.definition").warning("definition terms unavailable: %s", type(e).__name__)
                terms_cache["__empty__"] = None
        return {k: v for k, v in terms_cache.items() if v is not None}

    dg = build_definition(router, terms)
    # 읽기 전용 실행(read_cypher: READ_ACCESS·시간 제한·50행). 없으면 None → graph_query는 notice_qa가 대신한다
    cypher_app = build_text2cypher(router, graph) if graph is not None and router is not None else None
    return build_orchestrator(make_runners(agent_graph, qa, dg, cypher_app, router), router, is_term=lambda q: find_term(q, terms()) is not None,
                              region_name=region_label, region_from_text=region_from_question,
                              find_title=_title_finder(engine) if qa is not None else None)


def _title_finder(engine):
    """질문에 적힌 공고 이름 찾기. 공고 목록은 엔진 것을 쓰고, 모집 중인지는 물을 때마다 본다."""
    from agent.named_notice import NoticeTitles

    def is_open(nid: str) -> bool:
        n = engine.by_id.get(nid)
        return n is not None and engine.is_open(n)

    return NoticeTitles(lambda: ((n["notice_id"], n.get("title") or "") for n in engine.notices), is_open).find


@_once
def get_review_store():
    """요건 검수 큐(B-3 ②). 기본은 로컬 jsonl(data/reviews/requirements/queue.jsonl).
    `REVIEW_STORE=supabase`면 Supabase `review_queue` 표(서비스 키). 판정 반영 파일은 둘 다 같은 폴더에 쓴다."""
    from tools.requirement_review_queue import QUEUE, SERVICE_SPLIT

    from ..core.config import get_settings
    from ..core.errors import api_error
    from ..repositories.review_queue import ReviewQueueStore

    s = get_settings()
    if s.review_store == "supabase":
        from ..repositories.review_queue_supabase import SupabaseReviewQueueStore
        from ..repositories.supabase_rest import SupabaseRest

        if not (s.supabase_url and s.supabase_secret_key):
            raise api_error(503, "REVIEW_STORE_NOT_CONFIGURED", "서버 저장(Supabase) 설정이 없어 검수 큐를 열 수 없습니다.")
        return SupabaseReviewQueueStore(SupabaseRest(s.supabase_url, s.supabase_secret_key.get_secret_value()), QUEUE.parent / SERVICE_SPLIT)
    return ReviewQueueStore(QUEUE)


@_once
def get_audit_log():
    """감사 로그(FR-N12). 배포 환경에서만 Supabase `audit_logs`에 쓴다. 로컬·시험은 메모리에만 둔다(운영 표에 줄을 남기지 않게).

    서버 저장 설정이 없어도 예외를 올리지 않는다. 감사 로그 때문에 관리자 화면이 막히면 안 된다."""
    from ..repositories.audit_logs import MemoryAuditStore, SupabaseAuditStore
    from ..services.audit import AuditLog, log

    s = get_settings()
    if s.environment == "local":
        return AuditLog(MemoryAuditStore())
    if not (s.supabase_url and s.supabase_secret_key):
        log.error("SUPABASE_URL/SUPABASE_SECRET_KEY missing; audit log is kept in memory only")
        return AuditLog(MemoryAuditStore())
    from ..repositories.supabase_rest import SupabaseRest

    return AuditLog(SupabaseAuditStore(SupabaseRest(s.supabase_url, s.supabase_secret_key.get_secret_value(), timeout=5)))


@_once
def get_report_store():
    """오류 제보(EX-03). 임시 기본값 R-1: 로컬 jsonl(data/reviews/error_reports.jsonl). 팀이 받을 곳을 정하면 바꾼다.
    `REPORT_STORE=supabase`면 파일에 쓴 뒤 Supabase `error_reports` 표에도 복사한다. 키가 없으면 파일만 쓴다(제보를 막지 않는다)."""
    from ..repositories.error_reports import ErrorReportStore

    s, file = get_settings(), ErrorReportStore()
    if s.report_store != "supabase":
        return file
    if not (s.supabase_url and s.supabase_secret_key):
        import logging

        logging.getLogger("jiwongak.reports").error("REPORT_STORE=supabase but SUPABASE_URL/SUPABASE_SECRET_KEY missing; file only")
        return file
    from ..repositories.error_reports_supabase import SupabaseReportStore
    from ..repositories.supabase_rest import SupabaseRest

    return SupabaseReportStore(SupabaseRest(s.supabase_url, s.supabase_secret_key.get_secret_value(), timeout=5), file)
