"""신청 문서 초안(FR-N20, 명세 §8). 공고 첨부 양식 기반(form_source=AUTO).

  GET  /api/notices/{notice_id}/forms   N-04 공고가 요구하는 서류와 초안을 쓸 수 있는 양식
  POST /api/applications/draft          양식 하나의 초안을 만든다(규칙 → 모델 교정 → 코드 검증, 저장하지 않음)
  POST /api/applications/draft/polish   서술 칸 하나를 모델이 다듬는다(사용자가 누를 때만, 명세 D-03)
  POST /api/applications/draft/example  칸 하나에 공고에 맞춘 작성 예시를 쓴다(사용자가 그 칸의 버튼을 누를 때만, 2026-12-16)
  POST /api/applications/draft/fill-preview  칸마다 원본 양식(HWPX)에 들어가는지 미리 본다. 본문 형식은 export와 같다(values 없이)
  POST /api/applications/draft/export   화면에서 확인한 값을 공고 원문 양식 파일에 채워 HWPX로 내려준다(PDF·DOCX는 표로 다시 만든 HWPX)
          본문 = JSON(x-json-length 바이트) + 올린 양식이면 그 파일 바이트(x-file-name). 채우지 못한 칸은 x-fill-report 헤더로 알린다
  POST /api/applications/forms/parse    사용자가 올린 양식 파일에서 항목을 뽑는다(명세 D-04, 파일은 저장하지 않음)
          본문은 파일 바이트 그대로, 파일 이름은 x-file-name 헤더(URL 인코딩), 공고 ID는 ?notice_id=. 4MB까지(BodyLimitMiddleware 경로 예외)

조건·회사 정보로 채우지 못한 빈칸은 모델이 공고 내용에 맞춘 '작성 예시'(status=EXAMPLE)로 채운다(examples, 기본 켬, 2026-12-08 사용자 결정).

초안·다듬기는 form_id(공고 첨부 양식) 대신 form(올린 양식을 parse가 돌려준 모양 그대로)을 받을 수 있다.

저장(D-01 작업 문서·D-02 조회·수정·삭제)은 아직 없다. 지금은 만든 초안을 응답으로만 돌려주고 서버에 남기지 않는다.
회사 정보(company_facts)와 초안 문장을 로그에 남기지 않는다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Literal
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator

from agent.llm import own_models_only

from ..core import cost
from ..core.errors import api_error
from ..dependencies import cleaned_raw, get_form_store, get_llm_router
from ..dependencies.auth import CurrentUser, get_current_user
from ..schemas.applications import DraftResponse, ExampleResponse, FillPreviewResponse, NoticeFormsResponse, ParseFormResponse, PolishResponse
from ..schemas.eligibility import ApplicantProfile
from ..services.application_draft import DRAFT_TYPES, FormStore, example_field, generate_draft, polish_field

router = APIRouter(tags=["applications"])

NOTICE_ID = re.compile(r"^[A-Z0-9_]+:[A-Za-z0-9_\-]{1,60}$")
MAX_FACTS = 30
MAX_FACT_CHARS = 2000
MAX_TABLE_CHARS = 8000
OWN_EXAMPLE_TRY_S = 15.0  # 우리 모델이 예시 한 번 쓰는 데 준 시간. 운영에서 잰 보통 값은 1~5초, 되풀이에 빠지면 90초 넘게 갔다(2026-12-28)
UPLOAD_PATH = "/api/applications/forms/parse"
UPLOAD_MAX_BYTES = 4 * 1024 * 1024
EXPORT_PATH = "/api/applications/draft/export"
PREVIEW_PATH = "/api/applications/draft/fill-preview"
EXPORT_MAX_JSON = 256 * 1024
EXPORT_MAX_BYTES = UPLOAD_MAX_BYTES + EXPORT_MAX_JSON


class UploadedField(BaseModel):
    id: str = Field(..., max_length=20)
    label: str = Field(..., max_length=120)
    kind: Literal["short", "choice", "narrative", "table"] = "short"
    required: bool = False
    group: str | None = Field(None, max_length=120)
    section: str | None = Field(None, max_length=120)
    unit: str | None = Field(None, max_length=20)
    hint: str | None = Field(None, max_length=400)
    options: list[str] | None = Field(None, max_length=20)
    columns: list[str] | None = Field(None, max_length=20)
    rows: list[str] | None = Field(None, max_length=30)


class UploadedForm(BaseModel):
    """올린 양식(parse 응답의 forms[] 하나). 서버에 저장하지 않으므로 초안 요청 때 다시 받는다."""
    form_id: str = Field(..., pattern=r"^UPLOAD:[0-9a-f]{12}:p\d{1,3}$")
    name: str = Field("", max_length=200)
    document_type: Literal["APPLICATION", "BUSINESS_PLAN"]
    fields: list[UploadedField] = Field(..., min_length=1, max_length=300)


class DraftRequest(BaseModel):
    notice_id: str = Field(..., max_length=80)
    form_id: str = Field("", max_length=200, description="공고 첨부 양식 ID(N-04). form을 주면 비워도 된다")
    form: UploadedForm | None = Field(None, description="올린 양식(forms/parse 결과). 주면 form_id 대신 이것을 쓴다")
    profile: ApplicantProfile = Field(default_factory=ApplicantProfile)
    company_facts: dict[str, str] = Field(default_factory=dict, description="항목 이름(또는 주제) → 사용자가 쓴 회사·사업 설명. "
                                          "예: {'주요 제품': '...', '사업 아이템': '...'}. 서술 항목은 이 내용만 근거로 쓴다")

    examples: bool = Field(True, description="조건·회사 정보로 못 채운 빈칸에 공고에 맞춘 작성 예시(EXAMPLE)를 넣는다")
    extra_fields: list[UploadedField] = Field(default_factory=list, max_length=60,
                                              description="fill-preview가 양식에서 더 찾은 칸(항목 목록이 놓친 칸, 2026-12-16)")
    own_model_only: bool = Field(False, description="우리 모델만 쓰기. 켜면 외부 모델(OpenAI)로 보내지 않는다")
    review: bool = Field(True, description="검토 모델로 규칙 결과를 고친다. 양식 화면을 처음 띄울 때는 끈다(속도)")

    @field_validator("company_facts")
    @classmethod
    def _limit(cls, v: dict[str, str]) -> dict[str, str]:
        if len(v) > MAX_FACTS:
            raise ValueError(f"company_facts는 {MAX_FACTS}개까지입니다")
        for k, t in v.items():
            if len(k) > 60 or len(t) > MAX_FACT_CHARS:
                raise ValueError(f"company_facts 키는 60자, 값은 {MAX_FACT_CHARS}자까지입니다")
        return v


class ExampleRequest(DraftRequest):
    field_id: str = Field(..., max_length=20)


class PolishRequest(DraftRequest):
    field_id: str = Field(..., max_length=20)
    current_text: str = Field("", max_length=MAX_FACT_CHARS, description="지금 칸에 있는 문장(사용자가 고친 것 포함)")
    instruction: str = Field("", max_length=200, description="문체 요청(예: '개조식으로', '더 짧게')")


def _check_notice_id(notice_id: str) -> str:
    if not NOTICE_ID.match(notice_id):
        raise api_error(422, "INVALID_NOTICE_ID", "공고 ID 형식이 올바르지 않습니다.")
    return notice_id


@router.get("/api/notices/{notice_id}/forms", responses={200: {"model": NoticeFormsResponse}})
def notice_forms(notice_id: str = Path(..., max_length=80), user: CurrentUser = Depends(get_current_user),
                 store: FormStore = Depends(get_form_store)) -> dict:
    return store.forms_response(_check_notice_id(notice_id))


def get_notice_context() -> Callable[[str], dict]:
    """공고 ID → 모델에 보낼 공고 정보(제목·기관·원문). 원문은 API 구역(지원 내용·대상)을 첨부보다 앞에 둔다."""
    def load(notice_id: str) -> dict:
        raw = cleaned_raw().get(notice_id) or {}
        out = {"title": raw.get("title"), "organization": None, "text": ""}
        try:
            from ..dependencies import get_notice_service

            d = get_notice_service().get(notice_id)
        except Exception:  # noqa: BLE001 — 원문을 못 읽어도 제목만으로 초안은 만든다
            d = None
        if d is not None:
            # 제출 서류 목록은 초안 내용의 근거가 아니다
            secs = sorted((x for x in d.sections if not x.section.startswith("att_documents")), key=lambda x: x.origin != "API")
            out.update(title=d.title, organization=d.organization, text="\n".join(x.text for x in secs))
        return out
    return load


@router.post("/api/applications/draft", responses={200: {"model": DraftResponse}})
async def draft(req: DraftRequest, request: Request, user: CurrentUser = Depends(get_current_user), store: FormStore = Depends(get_form_store),
                llm=Depends(get_llm_router), notice_context: Callable[[str], dict] = Depends(get_notice_context)) -> dict:
    form = _prepare(req, user, store, [])
    profile = req.profile.model_dump(mode="json", exclude_none=True)
    with cost.track(request.app, "draft"), own_models_only(req.own_model_only):
        return await generate_draft(notice=notice_context(req.notice_id), form=form, profile=profile, facts=req.company_facts, llm=llm,
                                    examples=req.examples, review=req.review)


@router.post("/api/applications/draft/polish", responses={200: {"model": PolishResponse}})
async def polish(req: PolishRequest, request: Request, user: CurrentUser = Depends(get_current_user), store: FormStore = Depends(get_form_store),
                 llm=Depends(get_llm_router)) -> dict:
    form = _prepare(req, user, store, [req.current_text, req.instruction])
    notice = cleaned_raw().get(req.notice_id) or {}
    profile = req.profile.model_dump(mode="json", exclude_none=True)
    try:
        with cost.track(request.app, "draft_polish"), own_models_only(req.own_model_only):
            return await polish_field(notice=notice, form=form, field_id=req.field_id, profile=profile, facts=req.company_facts,
                                      current_text=req.current_text, instruction=req.instruction, llm=llm)
    except KeyError:
        raise api_error(404, "FIELD_NOT_FOUND", "양식에 이 항목이 없습니다.") from None


@router.post("/api/applications/draft/example", responses={200: {"model": ExampleResponse}})
async def example(req: ExampleRequest, request: Request, user: CurrentUser = Depends(get_current_user), store: FormStore = Depends(get_form_store),
                  llm=Depends(get_llm_router), notice_context: Callable[[str], dict] = Depends(get_notice_context)) -> dict:
    form = _prepare(req, user, store, [])
    profile = req.profile.model_dump(mode="json", exclude_none=True)
    try:
        with cost.track(request.app, "draft_example"), own_models_only(req.own_model_only):
            return await example_field(notice=notice_context(req.notice_id), form=form, field_id=req.field_id, profile=profile,
                                       facts=req.company_facts, llm=llm, try_s=OWN_EXAMPLE_TRY_S if req.own_model_only else None)
    except KeyError:
        raise api_error(404, "FIELD_NOT_FOUND", "양식에 이 항목이 없습니다.") from None


def _prepare(req: DraftRequest, user: CurrentUser, store: FormStore, extra_texts: list[str]) -> dict:
    """공고·양식 확인, 입력 가드(지시문·개인정보), 요청 한도. 통과하면 양식을 돌려준다."""
    from agent.guards import input_guard, rail_flags

    from ..core.ratelimit import get_chat_limiter, get_limiter

    _check_notice_id(req.notice_id)
    if req.form is not None:
        form = {**req.form.model_dump(exclude_none=True), "notice_id": req.notice_id}
        form["fields"] = [f.model_dump(exclude_none=True) for f in req.form.fields]
        # 올린 파일의 글자가 모델에 간다. 지시문처럼 보이는 항목 이름·안내가 있으면 받지 않는다(파일 안 지시는 따르지 않는다).
        # 양식은 문서라 챗봇 입력 가드(ROLE_DENIED: '수정·삭제' 같은 말)가 아니라 문서용 가드(검색 레일)로 칸마다 본다
        form_texts = [f"{f.label} {f.hint or ''}" for f in req.form.fields]
    else:
        form_texts = []
        form = store.by_id.get(req.form_id)
        if not form or form["notice_id"] != req.notice_id:
            raise api_error(404, "FORM_NOT_FOUND", "이 공고의 양식을 찾지 못했습니다.")
        if form["document_type"] not in DRAFT_TYPES:
            raise api_error(409, "NOT_DRAFTABLE", "신청서·사업계획서 양식만 초안을 만들 수 있습니다.")

    if req.extra_fields:  # 저장된 양식 dict를 바꾸지 않게 복사해서 더한다
        extras = [{**f.model_dump(exclude_none=True), "extra": True} for f in req.extra_fields]
        form = {**form, "fields": [*form["fields"], *[e for e in extras if e["id"] not in {f["id"] for f in form["fields"]}]]}
        form_texts = [*form_texts, *[f.label for f in req.extra_fields]]

    limiter = get_limiter()
    limiter.check(user.user_id)
    for text in [*req.company_facts.keys(), *req.company_facts.values(), *[t for t in extra_texts if t]]:
        code = input_guard(text)
        if code in ("INJECTION_BLOCKED", "ROLE_DENIED", "PII_BLOCKED"):
            if code != "PII_BLOCKED":
                limiter.record(user.user_id)
            msg = ("회사 정보에 주민등록번호·전화번호 같은 개인정보는 넣지 마세요. 그런 칸은 직접 입력하는 칸으로 남겨 둡니다."
                   if code == "PII_BLOCKED" else "회사 정보에 모델에 대한 지시문이 들어 있어 초안을 만들지 않았습니다.")
            raise api_error(422, code, msg)
    # 양식 글자는 지시문만 본다(작성 예시의 '010-0000-0000' 같은 칸 안내를 개인정보로 막지 않게)
    if any(rail_flags(t) for t in form_texts):
        limiter.record(user.user_id)
        raise api_error(422, "INJECTION_BLOCKED", "올린 양식에 모델에 대한 지시문으로 보이는 글이 있어 초안을 만들지 않았습니다.")
    get_chat_limiter().hit(user.user_id)  # 모델 비용: 챗봇과 같은 분·하루 한도
    return form


@router.post(UPLOAD_PATH, responses={200: {"model": ParseFormResponse}})
async def parse_form(request: Request, notice_id: str = Query(..., max_length=80), user: CurrentUser = Depends(get_current_user)) -> dict:
    from ..core.ratelimit import get_chat_limiter
    from ..services.form_upload import UploadError, parse_upload

    _check_notice_id(notice_id)
    name = unquote(request.headers.get("x-file-name") or "")[:200]
    data = await request.body()
    if len(data) > UPLOAD_MAX_BYTES:
        raise api_error(413, "TOO_LARGE", "양식 파일은 4MB까지 올릴 수 있습니다.")
    get_chat_limiter().hit(user.user_id)  # 파일 읽기도 서버 자원을 쓴다: 챗봇과 같은 분·하루 한도
    try:
        return await run_in_threadpool(parse_upload, name, data, notice_id)
    except UploadError as e:
        raise api_error(503 if e.code == "READER_UNAVAILABLE" else 422, e.code, e.message) from None


EXTRA_FACT = re.compile(r"(?:일|일자|년월일|기간)$|주소|소재지|공장|사업장|홈페이지|Fax|팩스|연락처|번호", re.I)


class ExportRequest(BaseModel):
    notice_id: str = Field(..., max_length=80)
    form_id: str = Field("", max_length=200)
    form: UploadedForm | None = None
    values: dict[str, str] = Field(default_factory=dict, description="field_id → 화면에서 확인·수정한 글(예시 칸 포함)")
    extra_fields: list[UploadedField] = Field(default_factory=list, max_length=120, description="fill-preview가 더 찾은 칸")
    # 같은 파일 안의 다른 서식도 한 번에 채운다(2026-12-16): 공고 첨부는 form_id들, 올린 양식은 서식들
    more_form_ids: list[str] = Field(default_factory=list, max_length=10)
    more_forms: list[UploadedForm] = Field(default_factory=list, max_length=10)

    @field_validator("values")
    @classmethod
    def _limit(cls, v: dict[str, str]) -> dict[str, str]:
        # 표 칸은 행·열 값을 JSON 하나로 보낸다(2026-12-16) — 그래서 칸 하나는 8000자까지
        if len(v) > 300 or any(len(k) > 20 or len(t) > MAX_TABLE_CHARS for k, t in v.items()):
            raise ValueError("values는 300칸, 칸마다 8000자까지입니다")
        return v


async def _read_form_body(request: Request, user: CurrentUser, store: FormStore) -> tuple[ExportRequest, bytes, str, list, list, str]:
    """export·fill-preview 공통 본문: JSON(x-json-length 바이트) + 올린 양식이면 그 파일. → (요청, 파일, 확장자, 칸, 같은 파일 칸, 파일 이름)"""
    from ..core.ratelimit import get_limiter
    from ..services.form_export import form_files_dir
    from ..services.form_upload import UploadError, check_file

    body = await request.body()
    if len(body) > EXPORT_MAX_BYTES:
        raise api_error(413, "TOO_LARGE", "양식 파일은 4MB까지 올릴 수 있습니다.")
    try:
        n = int(request.headers.get("x-json-length") or len(body))
    except ValueError:
        n = -1
    if not 0 < n <= min(len(body), EXPORT_MAX_JSON):
        raise api_error(422, "INVALID_BODY", "요청 형식이 올바르지 않습니다.")
    try:
        req = ExportRequest.model_validate_json(body[:n])
    except ValueError:
        raise api_error(422, "INVALID_BODY", "요청 형식이 올바르지 않습니다.") from None
    _check_notice_id(req.notice_id)
    get_limiter().check(user.user_id)

    if req.form is not None:  # 올린 양식: 서버에 남기지 않았으니 파일을 다시 받는다
        name = unquote(request.headers.get("x-file-name") or "")[:200]
        data = body[n:]
        try:
            ext = check_file(name, data)
        except UploadError as e:
            raise api_error(422, e.code, e.message) from None
        fields = [f.model_dump(exclude_none=True) for uf in [req.form, *req.more_forms] for f in uf.fields]
        if len({f["id"] for f in fields}) != len(fields):
            raise api_error(422, "INVALID_BODY", "서식 항목 id가 겹칩니다.")
        return req, data, ext, [*fields, *_extras(req, fields)], [*fields, *_extras(req, fields)], name
    form = store.by_id.get(req.form_id)
    if not form or form["notice_id"] != req.notice_id:
        raise api_error(404, "FORM_NOT_FOUND", "이 공고의 양식을 찾지 못했습니다.")
    if form["document_type"] not in DRAFT_TYPES:
        raise api_error(409, "NOT_DRAFTABLE", "신청서·사업계획서 양식만 채울 수 있습니다.")
    root = form_files_dir().resolve()
    src = (root / (form.get("saved_as") or "")).resolve()
    if not form.get("saved_as") or root not in src.parents or not src.is_file():
        raise api_error(404, "FORM_FILE_MISSING", "서버에 이 양식의 원본 파일이 없습니다. 공고 원문에서 양식을 받아 '양식 넣기'로 올려 주세요.")
    file_fields = store.file_fields.get(form["saved_as"], form["fields"])
    fields = list(form["fields"])
    for fid in dict.fromkeys(req.more_form_ids):  # 같은 원본 파일의 다른 신청서·계획서만
        more = store.by_id.get(fid)
        if fid == req.form_id:
            continue
        if not more or more.get("saved_as") != form["saved_as"] or more["document_type"] not in DRAFT_TYPES:
            raise api_error(404, "FORM_NOT_FOUND", "같은 파일의 양식이 아닙니다.")
        fields += more["fields"]
    return (req, src.read_bytes(), src.suffix.lower().lstrip("."), [*fields, *_extras(req, file_fields)],
            [*file_fields, *_extras(req, file_fields)], form["file_name"])


def _extras(req: ExportRequest, known: list) -> list[dict]:
    """화면에서 더한 칸. 이미 있는 항목 id와 겹치면 뺀다."""
    ids = {f["id"] for f in known}
    return [{**f.model_dump(exclude_none=True), "extra": True} for f in req.extra_fields if f.id not in ids]


@router.post(PREVIEW_PATH, responses={200: {"model": FillPreviewResponse}})
async def fill_preview(request: Request, user: CurrentUser = Depends(get_current_user), store: FormStore = Depends(get_form_store)) -> dict:
    """칸마다 원본 양식에 들어가는지(fillable)와 못 들어가는 이유(skipped). 값은 받지 않는다."""
    from ..core.ratelimit import get_chat_limiter
    from ..services.form_export import preview_fill
    from ..services.form_upload import UploadError

    _, data, ext, fields, file_fields, _ = await _read_form_body(request, user, store)
    get_chat_limiter().hit(user.user_id)  # 파일 변환도 서버 자원을 쓴다
    from ..services.application_draft import _example_target

    try:
        out = await run_in_threadpool(preview_fill, data, ext, fields, file_fields)
    except UploadError as e:
        raise api_error(503 if e.code == "READER_UNAVAILABLE" else 422, e.code, e.message) from None
    for e in out.get("extra_fields", []):  # 개인정보 칸(대표자 등)·날짜·주소 칸은 AI 예시를 쓰지 않는다(회사마다 사실만 들어간다)
        e["can_example"] = (_example_target({**e, "field_id": e["id"], "status": "BLANK"})
                            and not EXTRA_FACT.search(re.sub(r"\s+", "", e["label"])))
    return out


@router.post(EXPORT_PATH, response_class=Response, responses={200: {
    "description": "채운 양식 파일(HWPX)",
    "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    "headers": {"x-fill-report": {"schema": {"type": "string"},
                                  "description": "URL 인코딩한 JSON: {filled: 채운 칸 수, rebuilt: 표로 다시 만들었는지, skipped: 채우지 못한 칸 id}"}}}})
async def export_draft(request: Request, user: CurrentUser = Depends(get_current_user), store: FormStore = Depends(get_form_store)) -> Response:
    from pathlib import Path as _P

    from ..core.ratelimit import get_chat_limiter
    from ..services.form_export import export_form
    from ..services.form_upload import UploadError

    req, data, ext, fields, file_fields, file_name = await _read_form_body(request, user, store)
    get_chat_limiter().hit(user.user_id)  # 파일 변환도 서버 자원을 쓴다
    try:
        out, report = await run_in_threadpool(export_form, data, ext, fields, file_fields, req.values)
    except UploadError as e:
        raise api_error(503 if e.code == "READER_UNAVAILABLE" else 422, e.code, e.message) from None
    stem = _P(file_name or "양식").stem[:80] or "양식"
    summary = {"filled": report["filled"], "rebuilt": report["rebuilt"], "skipped": [s["field_id"] for s in report["skipped"]][:300]}
    return Response(content=out, media_type="application/octet-stream", headers={
        "content-disposition": f"attachment; filename=\"draft.hwpx\"; filename*=UTF-8''{quote(stem + '_초안.hwpx')}",
        "x-fill-report": quote(json.dumps(summary, ensure_ascii=False, separators=(",", ":"))),
        "cache-control": "no-store",
    })
