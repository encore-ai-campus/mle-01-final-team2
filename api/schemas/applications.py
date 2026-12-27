"""신청 문서 응답(/api/notices/{id}/forms, /api/applications/*). 문서용 모델이다(health.py 머리말)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DocumentType = Literal["APPLICATION", "BUSINESS_PLAN"]


class NoticeForm(BaseModel):
    form_id: str
    name: str
    file_name: str
    document_type: DocumentType
    format: str | None = Field(description="파일 확장자(HWP, HWPX, PDF 등). 모르면 null")
    source: Literal["AUTO"]
    fields_detected: int


class NoticeFormsResponse(BaseModel):
    notice_id: str
    action: Literal["APPLICATION", "BUSINESS_PLAN", "FORM_CHECK_NEEDED"] = Field(
        description="FORM_CHECK_NEEDED: 초안을 쓸 양식을 찾지 못했다. 원문 첨부를 확인한다")
    required_documents: list[str]
    forms: list[NoticeForm] = Field(description="초안을 쓸 수 있는 신청서·사업계획서")
    sign_yourself: list[str] = Field(description="직접 서명할 동의서·확인서 이름")


class FieldBase(BaseModel):
    """양식 칸의 공통 값. 비어 있는 값은 필드가 없다."""

    label: str
    kind: str | None = Field(default=None, description="short, choice, narrative, table")
    required: bool = Field(default=False, description="필수 칸")
    group: str | None = Field(default=None, description="묶음 제목")
    section: str | None = Field(default=None, description="양식 안의 구역 제목")
    unit: str | None = None
    hint: str | None = Field(default=None, description="양식에 적힌 작성 안내")
    options: list[str] | None = Field(default=None, description="보기 칸의 보기")
    columns: list[str] | None = Field(default=None, description="표 칸의 열 이름")
    rows: list[str] | None = Field(default=None, description="표 칸의 행 이름")


class FieldSource(BaseModel):
    type: Literal["profile", "company_facts", "review", "polish", "example"]
    field: str | None = Field(default=None, description="profile: 프로필 필드 이름")
    key: str | None = Field(default=None, description="company_facts: 사용자가 준 항목 이름")
    via: str | None = Field(default=None, description="company_facts: 검토 모델이 옮겼으면 review")
    basis: str | None = Field(default=None, description="review: 고른 까닭")


class FieldHistory(BaseModel):
    by: Literal["review"]
    action: str
    before: str
    reason: str


class DraftField(FieldBase):
    field_id: str
    display: str | None = Field(default=None, description="화면 이름(모델이 칸을 정리한 양식에만 있다)")
    status: Literal["AUTO", "EXAMPLE", "BLANK", "MANUAL"] = Field(
        description="AUTO: 입력에서 옮김, EXAMPLE: AI가 쓴 작성 예시, BLANK: 근거가 없어 비움, MANUAL: 직접 입력할 칸")
    text: str
    note: str | None = Field(default=None, description="AUTO에는 없다")
    sources: list[FieldSource]
    can_example: bool | None = Field(default=None, description="AI 예시를 쓸 수 있는 칸인지. draft 응답에만 있다")
    needs_confirm: bool | None = Field(default=None, description="검토 모델이 보기를 골랐으면 true")
    history: list[FieldHistory] | None = Field(default=None, description="검토 모델이 고쳤을 때만 있다")
    example_numbers: int | None = Field(default=None, description="예시에서 ○○로 바꾼 숫자 수. 있을 때만")


class DraftCheck(BaseModel):
    code: Literal["REQUIRED_BLANK", "CONFIRM_CHOICE", "UNSUPPORTED_NUMBER", "ASSERTIVE"]
    field_id: str
    message: str


class AppliedFix(BaseModel):
    field_id: str
    action: str
    reason: str


class RejectedFix(BaseModel):
    field_id: str
    action: str
    why: str


class DraftReview(BaseModel):
    status: Literal["NOT_RUN", "OK", "UNAVAILABLE"]
    applied: list[AppliedFix]
    rejected: list[RejectedFix]


class DraftExample(BaseModel):
    status: Literal["NOT_RUN", "NONE", "OK", "EMPTY", "UNAVAILABLE"]  # EMPTY = 모델이 답했지만 쓴 예시가 없음
    filled: int
    left: int = 0  # 예시를 부탁했지만 비어 있는 칸 수


class DraftCounts(BaseModel):
    AUTO: int
    EXAMPLE: int
    BLANK: int
    MANUAL: int


class DraftResponse(BaseModel):
    notice_id: str
    form_id: str
    form_name: str
    document_type: DocumentType
    status: Literal["DRAFT"]
    review: DraftReview = Field(description="검토 모델 결과. 모델이 없거나 실패해도 규칙으로 채운 초안은 준다")
    example: DraftExample
    counts: DraftCounts = Field(description="상태별 칸 수")
    fields: list[DraftField] = Field(description="양식 순서")
    checks: list[DraftCheck]
    notice: str = Field(description="안내 문구")


class PolishResponse(DraftField):
    """다듬지 못하면 규칙으로 채운 칸을 그대로 주고 polish에 까닭을 적는다."""

    polish: Literal["OK", "NOT_ALLOWED", "NO_INPUT", "UNAVAILABLE", "EMPTY"]
    removed_numbers: list[str] | None = Field(default=None, description="입력에 없어 [입력 필요]로 바꾼 숫자. 있을 때만")
    checks: list[DraftCheck] | None = Field(default=None, description="polish=OK일 때만 있다")


class ExampleResponse(DraftField):
    """예시를 쓰지 못하면 규칙으로 채운 칸을 그대로 주고 example에 까닭을 적는다."""

    example: Literal["OK", "NOT_ALLOWED", "EMPTY", "UNAVAILABLE"]
    checks: list[DraftCheck] | None = Field(default=None, description="example=OK일 때만 있다")


class ParsedField(FieldBase):
    id: str


class ParsedForm(BaseModel):
    form_id: str = Field(description="UPLOAD:<파일 해시 12자>:p<서식 번호>")
    notice_id: str
    name: str
    file_name: str
    document_type: DocumentType
    format: str
    source: Literal["USER_UPLOAD"]
    fields: list[ParsedField]
    fields_detected: int
    required_docs: list[str]


class ParseFormResponse(BaseModel):
    status: Literal["PARSED", "NO_FIELDS", "FAILED"] = Field(description="FAILED: 글자를 읽지 못함. 이때도 HTTP 200이다")
    forms: list[ParsedForm] = Field(description="신청서·사업계획서만. 초안 요청의 form으로 그대로 보낸다")
    required_documents: list[str]
    message: str | None = Field(default=None, description="PARSED가 아닐 때만 있다")


class SkippedField(BaseModel):
    field_id: str
    label: str
    reason: str


class ExtraField(BaseModel):
    id: str
    label: str
    kind: Literal["short"]
    extra: Literal[True]
    after: str | None = Field(description="바로 앞 칸 id. 맨 앞이면 null")
    can_example: bool


class TableShape(BaseModel):
    columns: list[str]
    rows: list[str] | None = Field(description="행 이름. 정해진 행이 없으면 null")
    capacity: int = Field(description="쓸 수 있는 행 수")
    skip: list[int] = Field(description="채울 수 없는 열 번호(0부터)")


class FillPreviewResponse(BaseModel):
    fillable: list[str] = Field(description="원본 양식에 들어가는 칸 id")
    skipped: list[SkippedField] = Field(description="들어가지 않는 칸과 까닭")
    rebuilt: bool = Field(description="PDF·DOCX라 표로 다시 만든 HWPX인지")
    groups: dict[str, list[str]] = Field(description="묶음 제목 칸 id → 나눠 쓰는 칸 id")
    extra_fields: list[ExtraField] = Field(description="항목 목록이 놓쳐 양식에서 더 찾은 칸")
    tickable: list[str] = Field(description="보기에 표시할 수 있는 칸 id")
    tables: dict[str, TableShape] = Field(description="채울 수 있는 표 칸 id → 모양")
