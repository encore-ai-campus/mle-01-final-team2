"""요건 검수 큐 API(B-3 ②, 설계 docs/architecture/DESIGN_요건검수큐_v0.1.md). 목록·보기·저장은 검수자와 관리자(`require_reviewer`), 판정 반영(ingest·reload)은 관리자만(`require_admin`) 쓴다.

  GET  /api/admin/reviews                 큐 목록(상태·출처·모집 중·검색어 필터). sort=priority(기본: 모집 중·마감 임박 →
                                          조회수 → 최근 수집) 또는 rank(큐를 만들 때 정한 priority_rank)
  GET  /api/admin/reviews/{notice_id}     한 공고: 원문·구역·사전 채움·작성한 조건과 입력 목록
  PUT  /api/admin/reviews/{notice_id}     저장(action=save: 작업 중, verify: 검수 완료, reopen: 다시 작업)
  POST /api/admin/reviews/ingest          VERIFIED 공고를 판정 입력(gold_bridge)으로 내보내고 판정 엔진이 바로 다시 읽는다
  POST /api/admin/reviews/reload          반영 파일을 판정 엔진이 다시 읽기만 한다

- 조건의 근거 문장은 서버가 원문[시작:끝]에서 잘라 쓰고, id도 서버가 만든다(검수자가 적은 근거·id는 믿지 않는다).
- 검수 완료는 ingest와 같은 검사(check_row)를 통과해야 저장된다. 통과하지 못하면 422와 문제 목록을 돌려주고 작업 중으로 남긴다.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator

from ..core.errors import api_error, storage_error
from ..dependencies import get_audit_log, get_eligibility_service, get_review_store
from ..dependencies.auth import CurrentUser, require_admin, require_reviewer
from ..repositories.review_queue import ReviewQueueStore  # 같은 모양: review_queue_supabase.SupabaseReviewQueueStore
from ..schemas.admin import EngineReloadResponse, ReviewDetailResponse, ReviewIngestResponse, ReviewListResponse, ReviewSavedResponse

router = APIRouter(prefix="/api/admin/reviews", tags=["admin"])

# 검수자가 고를 수 있는 속성. 판정 규칙이 있는 것은 업력·대표자 나이·소재지·기업 유형뿐이고, 나머지는 평가기에서 UNKNOWN(확인 필요)이다
FIELDS = [
    {"field": "BUSINESS_AGE", "label": "업력", "kind": "number", "unit": "YEAR", "evaluated": True},
    {"field": "REPRESENTATIVE_AGE", "label": "대표자 나이", "kind": "number", "unit": "YEAR", "evaluated": True},
    {"field": "BUSINESS_LOCATION", "label": "사업장 소재지", "kind": "labels", "unit": None, "evaluated": True},
    {"field": "BUSINESS_TYPE", "label": "기업 유형(중소기업 등)", "kind": "labels", "unit": None, "evaluated": True},
    {"field": "CERTIFICATION", "label": "인증·확인서", "kind": "labels", "unit": None, "evaluated": True},
    {"field": "INDUSTRY", "label": "업종", "kind": "labels", "unit": None, "evaluated": False},
    {"field": "APPLICANT_TYPE", "label": "신청자 유형(예비창업자·대학 등)", "kind": "labels", "unit": None, "evaluated": False},
    {"field": "EMPLOYEE_COUNT", "label": "상시 근로자 수", "kind": "number", "unit": "PERSON", "evaluated": True},
    {"field": "REVENUE_FINANCIAL", "label": "매출·재무", "kind": "number", "unit": None, "evaluated": False},
    {"field": "QUALITATIVE_QUALIFICATION", "label": "정성 자격(초격차 기업 등)", "kind": "text", "unit": None, "evaluated": False},
    {"field": "OTHER", "label": "기타(평가 규칙 없음)", "kind": "text", "unit": None, "evaluated": False},
]
FIELD = {f["field"]: f for f in FIELDS}
OPERATORS = {"number": ["LT", "LTE", "GT", "GTE", "EQ"], "labels": ["IN", "EQ"], "text": ["EQ", "EXISTS"]}


class ConditionIn(BaseModel):
    condition_type: Literal["ELIGIBILITY", "EXCLUSION", "PREFERENCE"]
    field: str
    operator: str
    value: float | list[str] | str | None = None
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)
    review_comment: str | None = None
    strength: Literal["hard", "soft"] | None = None
    strength_evidence: str | None = None

    @field_validator("value", mode="before")
    @classmethod
    def reject_boolean_value(cls, value):
        if isinstance(value, bool):
            raise ValueError("조건 값에는 참·거짓 대신 숫자 또는 표기를 입력해 주세요")
        if isinstance(value, dict) or (isinstance(value, list) and not all(isinstance(x, str) for x in value)):
            # Avoid putting non-finite raw input into the default validation error JSON.
            raise api_error(422, "INVALID_CONDITIONS", "조건 값을 확인해 주세요.",
                            errors=["조건 값은 숫자·문자열 또는 문자열 목록이어야 합니다"])
        return value


class ReviewIn(BaseModel):
    action: Literal["save", "verify", "reopen"]
    conditions: list[ConditionIn] = []
    logic: Literal["AND", "OR"] = Field("AND", description="자격(ELIGIBILITY) 조건 사이 논리. 제외 조건은 따로 AND")
    whole_notice_conditions_complete: bool = False
    none_in_text: bool = Field(False, description="원문에 판정할 자격 조건이 없음(CONFIRMED_NONE_IN_PROVIDED_TEXT)")
    review_comment: str = ""


def _tier_ok(r: dict, tier: str | None) -> bool:
    if not tier:
        return True
    auto = r.get("auto_review") or {}
    t = auto.get("tier")
    if tier == "closed":
        return auto.get("closed") is True
    if tier == "human" and auto.get("closed") is not None:  # 자동 처리가 돌았으면 닫지 못한 공고만 사람 몫이다
        return auto["closed"] is False
    return t in ("RED", "YELLOW") if tier == "human" else t == tier


def _summary(r: dict) -> dict:
    return {k: r.get(k) for k in ("notice_id", "title", "source_system", "is_open", "deadline", "priority_rank", "priority_reasons",
                                  "review_status", "adjudication_status", "reviewer", "reviewed_at", "stale_source", "d_day",
                                  "fetched_at", "view_count", "service_rank")} | {
        "n_prefill": r.get("n_prefill", len(r.get("prefill_candidates") or [])), "n_conditions": len(r.get("gold_conditions", [])),
        # 자동 분류(tools/auto_review.py): GREEN이면 사람이 보지 않아도 자동 확인으로 판정에 반영된다
        "auto_tier": (r.get("auto_review") or {}).get("tier"),
        # 공고 단위 자동 처리(tools/auto_close.py). 돌지 않은 행은 None
        "auto_closed": (r.get("auto_review") or {}).get("closed"),
        # 되풀이를 묶은 뒤 사람이 볼 조건 수. 예전에 만든 큐 행에는 없다(None)
        "n_todo": ((r.get("auto_review") or {}).get("todo") or {}).get("total")}


def _notice_info(service) -> dict[str, dict] | None:
    """엔진 공고의 최신 모집 여부·마감일·수집 시각·조회수(있으면). 엔진이 없으면 None(큐 행의 값만 쓴다)."""
    engine = getattr(service, "_engine", None)
    notices = getattr(engine, "notices", None)
    if not isinstance(notices, list):
        return None
    is_open = getattr(engine, "is_open", None)
    out = {}
    for n in notices:
        try:
            open_ = bool(is_open(n)) if callable(is_open) else bool(n.get("is_open"))
        except (KeyError, TypeError):
            open_ = bool(n.get("is_open"))
        out[n["notice_id"]] = {"is_open": open_, "deadline": n.get("deadline"), "fetched_at": n.get("fetched_at"),
                               **({"view_count": n["view_count"]} if n.get("view_count") is not None else {})}
    return out


def _today() -> str:
    from ..services.meta import KST

    return datetime.now(KST).date().isoformat()


def _store(store: ReviewQueueStore) -> ReviewQueueStore:
    if not store.available():
        down = getattr(store, "last_error", None)
        if down is not None:  # 큐가 없는 것이 아니라 저장소에 닿지 않는다
            raise storage_error(down)
        raise api_error(503, "QUEUE_NOT_BUILT", "검수 큐가 없습니다. python tools/requirement_review_queue.py build로 먼저 만드세요.")
    return store


@router.get("", responses={200: {"model": ReviewListResponse}})
def list_reviews(status: str | None = Query(None, max_length=20, description="UNREVIEWED·NEEDS_REVIEW·VERIFIED"),
                 source: str | None = Query(None, max_length=20), open_only: bool = False, q: str | None = Query(None, max_length=100),
                 offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=200),
                 tier: str | None = Query(None, max_length=10, description="자동 분류 단계(RED·YELLOW·GREEN). human=사람이 볼 것, closed=자동 처리한 것"),
                 sort: Literal["priority", "rank", "effort"] = Query("priority", description="priority: 모집 중·마감 임박 → 조회수 → 최근 수집 순(기본). "
                                                                                     "rank: 큐를 만들 때 정한 순위(priority_rank). "
                                                                                     "effort: 사람이 볼 조건이 적은 공고부터(같으면 기본 순서)"),
                 user: CurrentUser = Depends(require_reviewer), store: ReviewQueueStore = Depends(get_review_store),
                 service=Depends(get_eligibility_service)) -> dict:
    from tools.requirement_review_queue import service_order

    rows = _store(store).rows()
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.get("review_status", "UNREVIEWED")] = counts.get(r.get("review_status", "UNREVIEWED"), 0) + 1
    ordered = service_order(rows, _notice_info(service), _today())
    for i, r in enumerate(ordered, 1):
        r["service_rank"] = i
    if sort == "rank":
        ordered.sort(key=lambda r: (r.get("priority_rank") is None, r.get("priority_rank") or 0, r["notice_id"]))
    elif sort == "effort":
        def todo(r: dict) -> int:
            t = ((r.get("auto_review") or {}).get("todo") or {}).get("total")
            return t or 1_000_000  # 예전 행이거나 후보가 없으면(원문을 처음부터 읽어야 한다) 뒤로
        ordered.sort(key=todo)
    sel = [r for r in ordered if (not status or r.get("review_status") == status) and (not source or r.get("source_system") == source)
           and (not open_only or r.get("is_open")) and (not q or q in (r.get("title") or "") or q in r["notice_id"])
           and _tier_ok(r, tier)]
    tiers: dict[str, int] = {}
    for r in rows:
        if r.get("review_status", "UNREVIEWED") == "UNREVIEWED":
            auto = r.get("auto_review") or {}
            t = "CLOSED" if auto.get("closed") else str(auto.get("tier"))
            tiers[t] = tiers.get(t, 0) + 1
    return {"total": len(sel), "counts": counts, "stale": sum(1 for r in rows if r.get("stale_source")), "sort": sort, "auto_tiers": tiers,
            "items": [_summary(r) for r in sel[offset:offset + limit]]}


@router.get("/{notice_id}", responses={200: {"model": ReviewDetailResponse}})
def get_review(notice_id: str, user: CurrentUser = Depends(require_reviewer), store: ReviewQueueStore = Depends(get_review_store)) -> dict:
    r = _store(store).get(notice_id)
    if r is None:
        raise api_error(404, "NOT_FOUND", "검수 큐에 없는 공고입니다.")
    r.pop("_sort", None)
    return {"review": r, "fields": FIELDS, "operators": OPERATORS}


def _value(c: ConditionIn) -> tuple[object, str | None]:
    f = FIELD.get(c.field)
    if f is None:
        raise ValueError(f"알 수 없는 속성 {c.field}")
    if c.operator not in OPERATORS[f["kind"]]:
        raise ValueError(f"{f['label']}에 쓸 수 없는 연산자 {c.operator}")
    if isinstance(c.value, float) and not math.isfinite(c.value):
        raise ValueError(f"{f['label']} 값에 무한대나 NaN을 쓸 수 없습니다")
    if f["kind"] == "number":
        if not isinstance(c.value, (int, float)):
            raise ValueError(f"{f['label']} 값은 숫자여야 합니다")
        return (int(c.value) if float(c.value).is_integer() else float(c.value)), f["unit"]
    if f["kind"] == "labels":
        if c.value is not None and not isinstance(c.value, (str, list)):
            raise ValueError(f"{f['label']} 값은 표기 또는 표기 목록이어야 합니다")
        vals = c.value if isinstance(c.value, list) else [x.strip() for x in str(c.value or "").split(",")]
        vals = [str(x).strip() for x in vals if str(x).strip()]
        if not vals:
            raise ValueError(f"{f['label']} 값을 하나 이상 적어 주세요")
        if c.operator == "EQ" and len(vals) != 1:
            raise ValueError(f"{f['label']}의 '같음'에는 값 하나만 적어 주세요. 여러 값은 '중 하나'를 사용하세요")
        return (vals if c.operator == "IN" else vals[0]), None
    return (str(c.value or "").strip() or None), None


def build_conditions(row: dict, items: list[ConditionIn], verified: bool) -> list[dict]:
    from tools.requirement_review_queue import make_id
    from tools.graphrag.reviewed_strength import strength_error

    text = row["source_text"]
    out, errs = [], []
    for i, c in enumerate(items, 1):
        if not c.start_char < c.end_char <= len(text):
            errs.append(f"{i}번 조건: 근거 위치가 원문 밖입니다")
            continue
        try:
            value, unit = _value(c)
        except ValueError as e:
            errs.append(f"{i}번 조건: {e}")
            continue
        raw = text[c.start_char:c.end_char]
        annotation = {}
        if c.strength is not None or c.strength_evidence is not None:
            annotation = {"strength": c.strength, "strength_evidence": c.strength_evidence}
            issue = strength_error({**annotation, "raw_text": raw, "condition_type": c.condition_type})
            if issue:
                errs.append(f"{i}번 조건: {issue}")
                continue
        out.append({"gold_condition_id": make_id(row["notice_id"], c.condition_type, c.start_char, c.end_char, raw),
                    "condition_type": c.condition_type, "field": c.field, "category": c.field, "operator": c.operator,
                    "value": value, "unit": unit, "raw_text": raw, "source_field": row["source_field"],
                    "evidence_reference": {"start_char": c.start_char, "end_char": c.end_char}, "reference_date_type": "UNKNOWN",
                    "review_status": "VERIFIED" if verified else "UNREVIEWED", "review_comment": c.review_comment, **annotation})
    if errs:
        raise api_error(422, "INVALID_CONDITIONS", "조건을 확인해 주세요.", errors=errs)
    ids = [c["gold_condition_id"] for c in out]
    if len(ids) != len(set(ids)):
        raise api_error(422, "INVALID_CONDITIONS", "같은 근거·종류의 조건이 두 번 있습니다.", errors=["중복 조건"])
    return out


def logic_roots(notice_id: str, conds: list[dict], op: str) -> list[dict]:
    """자격 조건이 2개 이상이면 명시한 AND/OR 묶음을 보존한다. 논리 미입력은 호출부에서 가정으로 남긴다."""
    elig = [c["gold_condition_id"] for c in conds if c["condition_type"] == "ELIGIBILITY"]
    if len(elig) < 2:
        return []
    return [{"node_type": "LOGICAL_GROUP", "group_id": f"{notice_id}#R1", "operator": op, "review_status": "VERIFIED",
             "children": [{"node_type": "CONDITION_REF", "condition_id": x} for x in elig]}]


@router.put("/{notice_id}", responses={200: {"model": ReviewSavedResponse}})
def save_review(notice_id: str, body: ReviewIn, user: CurrentUser = Depends(require_reviewer),
                store: ReviewQueueStore = Depends(get_review_store), audit=Depends(get_audit_log)) -> dict:
    from tools.requirement_review_queue import check_row

    row = _store(store).get(notice_id)
    if row is None:
        raise api_error(404, "NOT_FOUND", "검수 큐에 없는 공고입니다.")
    if body.action == "reopen":
        def reopen(r: dict) -> dict:
            return {**r, "review_status": "NEEDS_REVIEW", "adjudication_status": "PENDING", "reviewed_at": None,
                    "gold_conditions": [{**c, "review_status": "UNREVIEWED"} for c in r.get("gold_conditions", [])]}
        saved = store.update(notice_id, reopen)
        audit.record(user.user_id, "review.reopen", "notice", notice_id)
        saved.pop("_sort", None)
        return {"review": saved, "errors": []}

    verified = body.action == "verify"
    if body.none_in_text and body.conditions:
        raise api_error(422, "INVALID_CONDITIONS", "'원문에 자격 조건 없음'과 조건을 함께 둘 수 없습니다.", errors=["조건 없음 표시와 조건이 함께 있음"])
    conds = build_conditions(row, body.conditions, verified)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new = {**row, "gold_conditions": conds, "missed_condition_candidates": [],
           "gold_logic_roots": logic_roots(notice_id, conds, body.logic) if "logic" in body.model_fields_set else [],
           "logic_operator": body.logic, "whole_notice_conditions_complete": body.whole_notice_conditions_complete,
           "review_comment": body.review_comment, "reviewer": user.user_id,
           "review_status": "VERIFIED" if verified else "NEEDS_REVIEW",
           "adjudication_status": ("CONFIRMED_NONE_IN_PROVIDED_TEXT" if body.none_in_text else "REVIEWED_COMPLETE") if verified else "PENDING",
           "reviewed_at": now if verified else None, "updated_at": now}
    if verified:
        if not conds and not body.none_in_text:
            raise api_error(422, "INVALID_CONDITIONS", "조건이 없으면 '원문에 자격 조건 없음'을 표시해 주세요.", errors=["조건 없음"])
        errs = check_row(new)
        if errs:  # 검사에 걸리면 작업 중으로만 저장한다
            draft = {**new, "review_status": "NEEDS_REVIEW", "adjudication_status": "PENDING", "reviewed_at": None,
                     "gold_conditions": [{**c, "review_status": "UNREVIEWED"} for c in conds]}
            store.update(notice_id, lambda r: {**draft, "_sort": r.get("_sort")})
            audit.record(user.user_id, "review.save", "notice", notice_id)  # 완료가 아니라 작업 중으로 저장됐다
            raise api_error(422, "REVIEW_CHECK_FAILED", "검수 완료 검사를 통과하지 못해 작업 중으로 저장했습니다.", errors=errs)
    saved = store.update(notice_id, lambda r: {**new, "_sort": r.get("_sort")})
    audit.record(user.user_id, "review.verify" if verified else "review.save", "notice", notice_id)
    saved.pop("_sort", None)
    return {"review": saved, "errors": []}


def _reload(service) -> dict | None:
    engine = getattr(service, "_engine", None)
    return engine.reload_reviews() if engine is not None and hasattr(engine, "reload_reviews") else None


@router.post("/ingest", responses={200: {"model": ReviewIngestResponse}})
def ingest_reviews(reload: bool = Query(True, description="반영 뒤 판정 엔진이 검수 결과를 다시 읽는다(API 재시작 불필요)"),
                   user: CurrentUser = Depends(require_admin), store: ReviewQueueStore = Depends(get_review_store),
                   service=Depends(get_eligibility_service), audit=Depends(get_audit_log)) -> dict:
    from tools.requirement_review_queue import ingest

    try:
        rep = ingest(rows=_store(store).export_rows(), out_dir=store.service_dir)
    except OSError as e:
        # 2026-12-09 운영: 반영 폴더를 컨테이너 사용자가 못 써서 500이 났다. 원인을 알 수 있게 돌려준다(경로는 내보내지 않는다)
        raise api_error(503, "REVIEW_DIR_NOT_WRITABLE",
                        f"판정 반영 파일을 쓰지 못했습니다({type(e).__name__}). 서버의 data/reviews 쓰기 권한을 확인하세요.") from e
    audit.record(user.user_id, "review.ingest", "review_queue")
    loaded = _reload(service) if reload else None
    note = (f"판정에 반영했습니다. 검수 요건이 붙은 공고 {loaded['after']}건(공고 전체 확인 {loaded['reviewed']}건)." if loaded
            else "판정 엔진이 없어 다시 읽지 않았습니다. API를 다시 띄우면 반영됩니다.")
    return {**rep, "reloaded": loaded, "note": note}


@router.post("/reload", responses={200: {"model": EngineReloadResponse}})
def reload_reviews(user: CurrentUser = Depends(require_admin), service=Depends(get_eligibility_service), audit=Depends(get_audit_log)) -> dict:
    """반영 파일(service/reviewed_*.jsonl)을 판정 엔진이 다시 읽는다. ingest 없이 파일을 바꿨을 때 쓴다."""
    loaded = _reload(service)
    if loaded is None:
        raise api_error(503, "ENGINE_UNAVAILABLE", "판정 엔진이 없습니다.")
    audit.record(user.user_id, "engine.reload", "engine")
    return loaded
