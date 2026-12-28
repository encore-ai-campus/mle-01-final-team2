"""운영자 응답(/api/admin/*, POST /api/notices/{id}/reports). 문서용 모델이다(health.py 머리말)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


# ---------- 운영 현황(GET /api/admin/status) ----------
class LastRun(BaseModel):
    run_id: str | None
    status: str | None
    fetched: int | None
    new: int | None = Field(description="수집 기록(ingest_runs)이 없으면 null(changed·failed도 같다)")
    changed: int | None
    failed: int | None


class SourceStatus(BaseModel):
    source: Literal["BIZINFO", "KSTARTUP", "SMES24", "G2B"]
    in_service: bool
    last_success_at: str | None
    last_run: LastRun | None
    stale: bool


class QueueStatus(BaseModel):
    """review_*는 검수 큐가 없으면, reprocess_*는 첨부 추출 보고서가 없으면 null."""

    review_pending: int | None
    review_done: int | None
    review_total: int | None
    reprocess_pending: int | None
    reprocess_by_status: dict[str, int] | None
    unparsed: int = Field(description="본문 요건을 검수하지 않은 공고 수")


class PeriodStatus(BaseModel):
    open_with_deadline: int
    open_no_date: int
    closed: int
    other: int


class LangfuseStatus(BaseModel):
    """상태를 읽지 못하면 enabled=false만 있다."""

    enabled: bool
    host: str | None = Field(default=None, description="꺼져 있으면 null")
    sample_rate: int | float | None = None
    capture_content: bool | None = None
    month_units: int | None = None
    monthly_cap: int | None = None
    day_units: int | None = None
    daily_cap: int | None = None
    dropped: int | None = Field(default=None, description="상한에 걸려 보내지 않은 수")
    errors: int | None = None
    usage_checked_at: str | None = None
    usage_error: str | None = None


class Observability(BaseModel):
    langfuse_url: str | None
    langfuse: LangfuseStatus
    gpu_running: None = Field(description="재지 않아 늘 null. 모델 연결 상태는 GET /health/llm")


class AdminStatusResponse(BaseModel):
    checked_at: str
    notices: int
    sources: list[SourceStatus]
    queues: QueueStatus
    period_status: PeriodStatus | None = Field(description="정리층 원본이 없으면 null")
    observability: Observability
    notes: list[str]


# ---------- 재처리(POST·GET /api/admin/reprocess) ----------
class ReprocessTarget(BaseModel):
    run: str | None
    file: str | None
    notice_id: str | None
    status: str | None


class ReprocessJobResponse(BaseModel):
    job_id: str
    stage: Literal["FETCH", "EXTRACT", "NORMALIZE"]
    status: Literal["QUEUED", "RUNNING", "DONE", "FAILED", "CANCELLED"]
    created_at: str
    updated_at: str
    run_id: str | None
    notice_ids: list[str]
    target_count: int
    targets_preview: list[ReprocessTarget] = Field(description="대상 앞 20개")
    result: dict[str, int] | None = Field(default=None, description="DONE일 때만 있다. 결과별 파일 수: FIXED, STILL_FAILED, SOURCE_MISSING")
    error: str | None = Field(default=None, description="FAILED일 때만 있다")


# ---------- 모니터링(GET /api/admin/monitoring) ----------
class ProcessInfo(BaseModel):
    started_at: float = Field(description="유닉스 초")
    uptime_seconds: float


class RequestTotals(BaseModel):
    """표본이 없으면 비율·지연은 null."""

    total: int
    errors_5xx: int
    errors_4xx: int
    error_rate: float | None = Field(description="5xx 비율(0~1)")
    p50_ms: float | None
    p95_ms: float | None


class RouteStats(BaseModel):
    method: str
    route: str
    requests: int
    errors_4xx: int
    errors_5xx: int
    p50_ms: float | None
    p95_ms: float | None
    avg_ms: float | None


class NoticeQaStats(BaseModel):
    total: int
    no_evidence: int
    no_evidence_rate: float | None


class ChatStats(BaseModel):
    total: int
    by_outcome: dict[str, int]
    by_reason: dict[str, int]
    notice_qa: NoticeQaStats


class SourceAge(BaseModel):
    source: str
    age_hours: float
    stale: bool


class DataFreshness(BaseModel):
    loaded: bool = Field(description="판정 엔진이 올라왔는지")
    notices: dict[str, int] | None = Field(description="상태별 공고 수. 엔진이 없으면 null")
    snapshot: str | None = Field(description="정리층 스냅샷 날짜(YYYYMMDD)")
    stale_hours: float | None = Field(description="수집 지연 한도. 꺼져 있으면 null")
    sources: list[SourceAge]
    stale: bool


class LlmSummary(BaseModel):
    loaded: bool
    providers: list[str]
    breakers: dict[str, Literal["open", "closed"]]
    open_breakers: list[str] | None = Field(default=None, description="loaded=true일 때만 있다")
    roles: dict[str, list[str]]
    error: str | None = Field(default=None, description="요약에 실패했을 때만 있다(예외 종류)")


class GrafanaLinks(BaseModel):
    dashboard_url: str | None
    embed_url: str | None


class MonitoringResponse(BaseModel):
    """프로세스가 켜진 뒤 누적. 다시 켜면 0부터다."""

    generated_at: float = Field(description="유닉스 초")
    process: ProcessInfo
    requests: RequestTotals
    routes: list[RouteStats] = Field(description="요청이 많은 순")
    verdicts: dict[str, int]
    chat: ChatStats
    data: DataFreshness
    llm: LlmSummary
    grafana: GrafanaLinks


# ---------- 오류 제보 ----------
ReportStatus = Literal["NEW", "IN_REVIEW", "RESOLVED", "DISMISSED"]


class ReportCreatedResponse(BaseModel):
    report_id: str
    created_at: str
    note: str = Field(description="안내 문구")


class ReportHistory(BaseModel):
    from_: str = Field(alias="from", description="바꾸기 전 상태")
    to: str
    by: str = Field(description="처리한 관리자 ID")
    at: str


class ErrorReport(BaseModel):
    """admin_note부터는 처리한 적이 있는 제보에만 있다."""

    report_id: str
    created_at: str
    status: ReportStatus
    notice_id: str = Field(description="공고 없이 난 장애의 자동 전환이면 빈 글자")
    user_id: str | None = Field(description="자동 전환, 탈퇴한 사용자, 검수자가 볼 때는 null")
    kind: Literal["REQ_PARSE", "SOURCE_MISSING", "VERDICT_WRONG", "OTHER", "AUTO_HANDOFF"]
    message: str
    evaluation_id: str | None
    reason_codes: list[str]
    admin_note: str | None = None
    handled_by: str | None = None
    handled_at: str | None = None
    history: list[ReportHistory] | None = Field(default=None, description="최근 20번")


class ErrorReportItem(ErrorReport):
    notice_title: str | None = Field(description="공고 데이터에 없으면 null")


class ReportListResponse(BaseModel):
    total: int = Field(description="필터를 적용한 수")
    counts: dict[str, int] = Field(description="종류별 수. 공고 필터만 적용한다")
    status_counts: dict[str, int] = Field(description="상태별 수. 공고 필터만 적용한다")
    kinds: dict[str, str] = Field(description="종류 코드 → 화면 이름")
    statuses: dict[str, str] = Field(description="상태 코드 → 화면 이름")
    items: list[ErrorReportItem] = Field(description="최근 순")
    partial: bool = Field(description="true면 Supabase를 못 읽어 서버 파일의 제보만 있다")


class ReportUpdatedResponse(BaseModel):
    report: ErrorReport


# ---------- 감사 로그(GET /api/admin/audit-logs) ----------
class AuditLogItem(BaseModel):
    id: str
    actor_id: str | None = Field(description="사용자 ID. 개발용 가짜 사용자면 null")
    action: str
    target_type: str | None
    target_id: str | None = Field(description="공고·제보·작업 ID나 접근한 경로 틀")
    allowed: bool = Field(description="false면 권한이 없어 거절한 접근")
    created_at: str


class AuditLogResponse(BaseModel):
    total: int = Field(description="필터를 적용한 수")
    items: list[AuditLogItem] = Field(description="최근 순")
    actions: dict[str, str] = Field(description="행동 코드 → 화면 이름")
    persistent: bool = Field(description="false면 서버 메모리에만 있다(로컬 개발). 서버를 끄면 사라진다")


# ---------- 정정 공고 비교(GET /api/admin/changes) ----------
ChangeState = Literal["STORED", "REVIEW_ONLY", "NONE"]


class NoticeChangeItem(BaseModel):
    notice_id: str
    title: str | None
    source_system: str | None
    state: ChangeState = Field(description="STORED 이전 판 있음, REVIEW_ONLY 검수 당시 원문만 있음, NONE 이전 판 없음")
    detected_at: str | None = Field(description="바뀐 것을 안 시각. 모르면 null")
    versions: int = Field(description="남아 있는 이전 판 수")
    changed: list[str] = Field(description="바뀐 항목의 화면 이름. 모르면 빈 목록")
    is_open: bool


class NoticeChangeListResponse(BaseModel):
    total: int = Field(description="필터를 적용한 수")
    counts: dict[str, int] = Field(description="상태별 수. 상태 필터는 적용하지 않는다")
    states: dict[str, str] = Field(description="상태 코드 → 화면 이름")
    items: list[NoticeChangeItem]
    partial: bool = Field(description="true면 검수 큐를 읽지 못해 REVIEW_ONLY가 빠져 있다")


class ChangeVersion(BaseModel):
    version_id: str
    detected_at: str
    changed: list[str]


class ChangeField(BaseModel):
    label: str
    old: str | None
    new: str | None


class ChangeConditionCell(BaseModel):
    text: str
    evidence: str


class ChangeCondition(BaseModel):
    change: Literal["SAME", "CHANGED", "REMOVED", "ADDED", "NOT_COMPARED"]
    label: str
    layer: Literal["form", "body"] = Field(description="form 신청 양식 항목, body 본문에서 읽은 조건")
    old: ChangeConditionCell | None
    new: ChangeConditionCell | None


class ChangeTextLine(BaseModel):
    op: Literal["same", "removed", "added", "skip"]
    text: str
    count: int = Field(description="skip이면 줄인 줄 수, 아니면 1")


class ChangeVerdict(BaseModel):
    verdict: Literal["ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"]
    basic_met: bool
    reasons: list[str] = Field(description="어긋나거나 모르는 조건의 이유. 두 개까지")


class ChangeImpact(BaseModel):
    name: str = Field(description="지어낸 대표 프로필 이름")
    description: str
    old: ChangeVerdict
    new: ChangeVerdict
    changed: bool


class ChangeBasis(BaseModel):
    old: str
    new: str


class NoticeChangeDetail(BaseModel):
    notice_id: str
    title: str | None
    source_system: str | None
    detail_url: str | None
    state: ChangeState
    detected_at: str | None
    version_id: str | None
    newer: str = Field(description="새 판이 무엇인지(지금 공고 또는 그다음 판)")
    versions: list[ChangeVersion] = Field(description="최근 순")
    fields: list[ChangeField]
    conditions: list[ChangeCondition]
    text: list[ChangeTextLine]
    text_compared: bool = Field(description="false면 견줄 원문이 없다")
    impact: list[ChangeImpact] = Field(description="견줄 수 없으면 빈 목록")
    as_of: str | None = Field(description="두 판을 판정한 기준일")
    basis: ChangeBasis | None = Field(description="본문 조건의 출처")
    notes: list[str]


# ---------- 요건 검수 큐 ----------
class ReviewSummary(BaseModel):
    """목록 한 줄. 큐 행에 값이 없으면 null."""

    notice_id: str
    title: str | None
    source_system: str | None
    is_open: bool
    deadline: str | None
    priority_rank: int | None
    priority_reasons: list[str] | None
    review_status: str | None = Field(description="UNREVIEWED, NEEDS_REVIEW, VERIFIED")
    adjudication_status: str | None
    reviewer: str | None
    reviewed_at: str | None
    stale_source: bool | None
    d_day: int | None
    fetched_at: str | None
    view_count: int | None
    service_rank: int = Field(description="sort=priority 순위(1부터)")
    n_prefill: int = Field(description="사전 채움 후보 수")
    n_conditions: int
    auto_tier: str | None = Field(description="자동 분류: RED, YELLOW, GREEN")
    auto_closed: bool | None = Field(description="공고 단위 자동 처리 여부. false면 사람이 볼 공고, 처리가 돌지 않았으면 null")
    n_todo: int | None = Field(description="되풀이를 묶은 뒤 사람이 볼 조건 수. 예전 큐 행은 null")


class ReviewListResponse(BaseModel):
    total: int = Field(description="필터를 적용한 수")
    counts: dict[str, int] = Field(description="검수 상태별 수(전체)")
    stale: int = Field(description="검수 뒤 원문이 바뀐 공고 수")
    sort: Literal["priority", "rank", "effort"]
    auto_tiers: dict[str, int] = Field(description="검수 전 공고의 자동 분류별 수. 분류가 없으면 키가 'None', 자동 처리한 공고는 'CLOSED'다")
    items: list[ReviewSummary]


class ReviewRow(BaseModel):
    """큐 행 그대로. 저장소(파일·Supabase)와 큐를 만든 버전에 따라 여기 없는 키가 더 있을 수 있다(열린 객체)."""

    model_config = ConfigDict(extra="allow")

    notice_id: str
    title: str | None = None
    source_system: str | None = None
    detail_url: str | None = None
    is_open: bool | None = None
    deadline: str | None = None
    source_field: str | None = None
    source_text: str | None = Field(default=None, description="조건 근거 위치의 기준이 되는 원문")
    source_hash: str | None = None
    segments: list[dict[str, Any]] | None = Field(default=None, description="원문 구역")
    prefill_candidates: list[dict[str, Any]] | None = Field(default=None, description="규칙·모델이 뽑은 조건 후보. 추출 방법에 따라 키가 다르다")
    gold_conditions: list[dict[str, Any]] = Field(default=[], description="검수자가 정한 조건")
    gold_logic_roots: list[dict[str, Any]] = Field(default=[], description="조건 사이 AND·OR 묶음")
    whole_notice_conditions_complete: bool | None = None
    review_status: str | None = Field(default=None, description="UNREVIEWED, NEEDS_REVIEW, VERIFIED")
    adjudication_status: str | None = None
    reviewer: str | None = None
    reviewed_at: str | None = None
    review_comment: str | None = None
    stale_source: bool | None = None


class ReviewField(BaseModel):
    field: str
    label: str
    kind: Literal["number", "labels", "text"]
    unit: str | None
    evaluated: bool = Field(description="판정 규칙이 있는지. 없으면 늘 확인 필요가 된다")


class ReviewDetailResponse(BaseModel):
    review: ReviewRow
    fields: list[ReviewField] = Field(description="고를 수 있는 조건 속성")
    operators: dict[str, list[str]] = Field(description="속성 종류(kind) → 쓸 수 있는 연산자")


class ReviewSavedResponse(BaseModel):
    review: ReviewRow
    errors: list[str] = Field(description="늘 빈 목록. 문제가 있으면 422로 답한다")


class EngineReloadResponse(BaseModel):
    before: int = Field(description="다시 읽기 전 검수 요건이 붙은 공고 수")
    after: int
    reviewed: int = Field(description="공고 전체를 확인한 공고 수")


class RejectedReview(BaseModel):
    notice_id: str
    errors: list[str]


class ReviewIngestResponse(BaseModel):
    ingested_at: str
    queue_rows: int
    verified: int
    applied: int
    rejected: list[RejectedReview]
    whole_notice_complete: int
    with_logic: int
    unreviewed_logic_omitted: list[str] = Field(description="검수하지 않은 논리 묶음을 뺀 공고 ID")
    reloaded: EngineReloadResponse | None = Field(description="reload=false이거나 엔진이 없으면 null")
    note: str = Field(description="안내 문구")
