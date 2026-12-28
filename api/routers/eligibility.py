"""판정 API(명세 §5). 모두 규칙 평가기만 쓴다(모델 없음).

- E-01 `POST /api/eligibility`: 조건 폼 입력 → 판정 목록 + `evaluation_id`. 후보 0건이면 NO_MATCH와 searched·relax_hints
- E-02 `POST /api/eligibility/{notice_id}`(본문 = profile) / `GET ...?evaluation_id=`: 조건별 검증표(§3.6)
- E-03 `GET /api/eligibility/{notice_id}/path?evaluation_id=`: 추론 과정 5단계(§3.7). 그래프 서브그래프는 `GET /api/graph/path`
- E-01 보조 `POST /api/eligibility/next-question`: 답하면 '확인 필요'가 가장 많이 줄어드는 질문 하나
- E-04 `POST /api/eligibility/clarify`: 되묻기 답을 더해 다시 판정(최대 2회)
`evaluation_id`는 저장 없는 결정적 ID + 30분 메모리 캐시(api/services/evaluations.py, 사용자 결정 X-5).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, ValidationError

from ..core.errors import api_error, guard_text
from ..dependencies import get_eligibility_service, get_response_meta
from ..dependencies.auth import CurrentUser, get_current_user
from ..schemas.common import ResponseMeta
from ..schemas.eligibility import (
    ApplicantProfile,
    ClarifyResponse,
    EligibilityChecksResponse,
    EligibilityRequest,
    EligibilityResponse,
    KeyQuestionResponse,
    ReasoningPathResponse,
)
from ..services.eligibility import EligibilityService, NoticeNotFound
from ..services.evaluations import Evaluation, data_version, get_cache

router = APIRouter(prefix="/api", tags=["eligibility"])
MAX_CLARIFY = 2  # 되묻기 최대 2회(명세 E-04)


@router.post("/eligibility", response_model=EligibilityResponse)
def eligibility(req: EligibilityRequest, request: Request, service: EligibilityService = Depends(get_eligibility_service),
                user: CurrentUser = Depends(get_current_user), meta: ResponseMeta = Depends(get_response_meta)) -> EligibilityResponse:
    guard_text(req.question, user.user_id)
    ev = get_cache().put(req.profile.model_dump(mode="json"), data_version(meta), owner=user.user_id)
    from collections import Counter

    from agent.observability import get_observer

    with get_observer().trace("eligibility", input={"question": req.question},
                              metadata={"top": req.top, "include_closed": req.include_closed, "source": req.source,
                                        "data_version": data_version(meta)}) as t:
        res = service.judge(req)
        t.update(metadata={"evaluated": res.evaluated, "candidates": res.candidates, "results": len(res.results),
                           "verdicts": dict(Counter(str(r.verdict) for r in res.results))})
    metrics = getattr(request.app.state, "metrics", None)
    if metrics is not None:
        metrics.count_verdicts("BASIC_MET" if r.verdict == "NEEDS_CHECK" and r.basic_met else r.verdict for r in res.results)
    return res.model_copy(update={"meta": meta, "evaluation_id": ev.evaluation_id})


class ClarifyRequest(BaseModel):
    evaluation_id: str = Field(max_length=80)
    notice_id: str = Field(max_length=80)
    answers: dict = Field(default={}, description="ApplicantProfile 필드 이름 → 값. 이번 판정에만 쓰고 저장하지 않는다")


class NoticeCheckRequest(BaseModel):
    profile: ApplicantProfile


def _expired(eid: str | None):
    return api_error(410, "EVALUATION_EXPIRED", "판정 기록이 만료되었습니다. 조건과 함께 다시 판정해 주세요.", evaluation_id=eid)


def _evaluation(eid: str | None, user: CurrentUser) -> Evaluation:
    """내가 만든 판정만 꺼낸다. 남의 evaluation_id는 모르는 ID와 같이 410(있는지 없는지도 알리지 않는다)."""
    ev = get_cache().get(eid, owner=user.user_id)
    if ev is None:
        raise _expired(eid)
    return ev


def _judge(service: EligibilityService, notice_id: str, profile: dict) -> dict:
    try:
        return service.judge_notice(notice_id, ApplicantProfile(**profile)).results[0].model_dump()
    except NoticeNotFound:
        raise api_error(404, "NOT_FOUND", "공고를 찾을 수 없습니다.", notice_id=notice_id) from None


@router.post("/eligibility/clarify", responses={200: {"model": ClarifyResponse}})
def eligibility_clarify(req: ClarifyRequest, service: EligibilityService = Depends(get_eligibility_service),
                        user: CurrentUser = Depends(get_current_user), meta: ResponseMeta = Depends(get_response_meta)) -> dict:
    """E-04 되묻기 답을 프로필에 더해 그 공고를 다시 판정한다. 새 evaluation_id(부모·바뀐 필드 포함). 최대 2회."""
    from ..services.condition_checks import next_questions

    parent = _evaluation(req.evaluation_id, user)
    allowed = set(ApplicantProfile.model_fields)
    bad = sorted(set(req.answers) - allowed)
    if bad:
        raise api_error(422, "INVALID_FIELD", "알 수 없는 조건 이름입니다.", fields=bad)
    if parent.ask_count >= MAX_CLARIFY:
        raise api_error(409, "CLARIFY_LIMIT", "되묻기는 두 번까지입니다. 공고 원문과 주관 기관에 확인해 주세요.",
                        reason_codes=["INSUFFICIENT_PROFILE"])
    try:
        merged = ApplicantProfile(**{**parent.profile, **req.answers}).model_dump(mode="json")
    except ValidationError as exc:
        # Return field names only: raw answers and validation contexts may contain private data.
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e.get("loc")})
        raise api_error(422, "INVALID_PROFILE", "추가 답변의 값과 형식을 확인해 주세요.", fields=fields) from None
    changed = sorted(k for k in req.answers if merged.get(k) != parent.profile.get(k))
    before = _judge(service, req.notice_id, parent.profile)
    after = _judge(service, req.notice_id, merged)
    remaining = next_questions(after, merged)
    # Publish a child only after both judgments and question generation succeed.
    child = get_cache().put(merged, data_version(meta), owner=user.user_id, parent=parent, changed_fields=changed)
    qs = remaining if child.ask_count < MAX_CLARIFY else []
    reasons = ["INSUFFICIENT_PROFILE"] if remaining and not qs else []  # 2회 뒤에도 모르는 값이 남음(EX-02)
    return {"evaluation_id": child.evaluation_id, "parent_evaluation_id": parent.evaluation_id, "changed_fields": changed,
            "before": before, "after": after, "next_questions": qs, "ask_count": child.ask_count, "reason_codes": reasons,
            "meta": meta.model_dump()}


@router.post("/eligibility/next-question", response_model=KeyQuestionResponse)
def eligibility_next_question(req: EligibilityRequest, service: EligibilityService = Depends(get_eligibility_service),
                              user: CurrentUser = Depends(get_current_user)) -> dict:
    """E-01 결과에서 하나만 더 답하면 '기본 조건 확인 필요'가 가장 많이 줄어드는 질문. 본문은 E-01과 같다(question·top·full_list는 쓰지 않는다).
    답을 실제로 넣어 다시 판정해 센다. 결과를 늦추지 않도록 화면이 E-01 뒤에 따로 부른다. 아무것도 저장하지 않는다."""
    return {"question": service.next_question(req)}


@router.post("/eligibility/{notice_id}", responses={200: {"model": EligibilityChecksResponse}})
def eligibility_checks(notice_id: str, req: NoticeCheckRequest, service: EligibilityService = Depends(get_eligibility_service),
                       user: CurrentUser = Depends(get_current_user), meta: ResponseMeta = Depends(get_response_meta)) -> dict:
    """E-02 한 공고의 조건별 검증표(명세 §3.6). 조건마다 내 값·값 출처(입력·도출·미입력)·결과·근거. 마감 여부와 관계없이 판정한다."""
    from ..services.condition_checks import checks

    profile = req.profile.model_dump(mode="json")
    ev = get_cache().put(profile, data_version(meta), owner=user.user_id)
    out = checks(_judge(service, notice_id, profile), profile)
    return {**out, "evaluation_id": ev.evaluation_id, "meta": meta.model_dump()}


@router.get("/eligibility/{notice_id}", responses={200: {"model": EligibilityChecksResponse}})
def eligibility_detail(notice_id: str, evaluation_id: str = Query(max_length=80),
                       service: EligibilityService = Depends(get_eligibility_service),
                       user: CurrentUser = Depends(get_current_user), meta: ResponseMeta = Depends(get_response_meta)) -> dict:
    """E-02 GET: evaluation_id의 조건으로 한 공고의 조건별 검증표. 만료면 410(그때는 POST로)."""
    from ..services.condition_checks import checks

    ev = _evaluation(evaluation_id, user)
    return {**checks(_judge(service, notice_id, ev.profile), ev.profile), "evaluation_id": ev.evaluation_id,
            "meta": meta.model_dump()}


@router.get("/eligibility/{notice_id}/path", responses={200: {"model": ReasoningPathResponse}})
def eligibility_path(notice_id: str, evaluation_id: str = Query(max_length=80),
                     service: EligibilityService = Depends(get_eligibility_service),
                     user: CurrentUser = Depends(get_current_user), meta: ResponseMeta = Depends(get_response_meta)) -> dict:
    """E-03 추론 과정(명세 §3.7): INPUT → CONCEPT → DEFINITION_LAW → EVALUATE → COMBINE. 같은 입력이면 같은 결과.
    시각화용 노드·간선은 `GET /api/graph/path?notice_id=&region=`(Neo4j)가 준다(graph_url)."""
    from ..services.condition_checks import reasoning_path

    ev = _evaluation(evaluation_id, user)
    out = reasoning_path(_judge(service, notice_id, ev.profile), ev.profile)
    return {**out, "evaluation_id": ev.evaluation_id, "meta": meta.model_dump()}
