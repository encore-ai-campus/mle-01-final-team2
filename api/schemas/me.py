"""로그인 사용자 응답(/api/me/*, POST /api/alerts/unsubscribe). 문서용 모델이다(health.py 머리말)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Stage = Literal["saved", "preparing", "submitted", "selected", "rejected"]


class MeResponse(BaseModel):
    user_id: str
    role: Literal["user", "reviewer", "admin"]
    dev: bool = Field(description="개발용 가짜 사용자인지")
    email: str | None


class ConsentResponse(BaseModel):
    """동의한 적이 없으면 모두 false, agreed_version은 null."""

    required: bool = Field(description="필수 동의를 받아야 하는지(동의 전이거나 안내 글이 바뀜)")
    current_version: str = Field(description="지금 안내 글의 판")
    agreed_version: str | None = Field(description="마지막으로 동의한 글의 판")
    terms: bool
    privacy: bool
    store_conditions: bool
    store_conversations: bool = Field(description="상담 이력을 계정에 저장할지")
    store_documents: bool


class AccountDeletedResponse(BaseModel):
    deleted: Literal[True]
    documents_deleted: int = Field(description="서류 보관함에서 지운 파일 수")


class SavedNotice(BaseModel):
    notice_id: str
    saved_at: str | None
    title: str | None = Field(description="공고 데이터에 없으면 null(deadline·source·organization도 같다)")
    deadline: str | None
    source: str | None
    organization: str | None
    apply_url: str | None = Field(default=None, description="공고 메타데이터의 직접 신청 주소")
    detail_url: str | None = Field(default=None, description="공고 원문 상세 주소")
    known: bool = Field(description="공고 데이터에 있는 공고인지")
    stage: Stage
    memo: str = Field(description="없으면 빈 글자")


class SavedNoticeListResponse(BaseModel):
    items: list[SavedNotice] = Field(description="저장한 순서")
    total: int


class SavedToggleResponse(BaseModel):
    notice_id: str
    saved: bool = Field(description="넣었으면 true, 뺐으면 false")


class SavedPatchResponse(BaseModel):
    notice_id: str
    stage: Stage
    memo: str


class SavedCondition(BaseModel):
    id: str
    name: str | None
    kind: str | None


class AlertSettingsResponse(BaseModel):
    """저장한 설정이 없으면 기본값을 준다."""

    email_enabled: bool
    deadline_days: int
    new_notices: bool
    new_notice_frequency: Literal["daily", "weekly"] | None = Field(description="새 공고 알림 주기: 매일 / 주 1회(월요일). null이면 아직 고를 수 없다(매일 보낸다)")
    doc_reminder: bool | None = Field(description="보관함 서류 반년 갱신 알림. null이면 아직 고를 수 없다")
    condition_id: str | None
    consent_at: str | None = Field(description="메일 수신 동의 시각. 꺼져 있으면 null")
    updated_at: str | None
    conditions: list[SavedCondition] = Field(description="고를 수 있는 내 저장 조건")


class AlertDelivery(BaseModel):
    kind: Literal["DEADLINE", "NEW_NOTICE", "DOC_RENEW"] = Field(description="관심 공고 마감 / 새 공고 추천 / 서류 갱신")
    notice_id: str | None = Field(description="서류 갱신이면 null")
    title: str | None = Field(description="공고 제목이나 서류 이름. 공고 데이터에 없으면 null")
    deadline: str | None
    sent_at: str = Field(description="보낸 시각. 같은 메일이면 같다")
    status: Literal["SENT", "FAILED"]


class AlertDeliveryListResponse(BaseModel):
    items: list[AlertDelivery] = Field(description="최근 200건, 새것부터")
    total: int


class MyConditionResponse(BaseModel):
    """저장한 조건이 없거나 지웠으면 세 값 모두 null."""

    id: str | None
    form: dict[str, Any] | None = Field(description="웹 조건 폼 그대로(web/lib/profile.ts ProfileForm). 사용자가 채운 칸만 있다")
    updated_at: str | None


class ChatThread(BaseModel):
    id: str
    title: str
    notice_title: str | None
    turns: list[dict[str, Any]] = Field(description="웹이 보낸 대화 그대로. 서버가 모양을 정하지 않는다")
    updated_at: str | None


class ChatThreadListResponse(BaseModel):
    items: list[ChatThread] = Field(description="최근 10개, 새것부터")
    total: int


class ThreadDeletedResponse(BaseModel):
    id: str
    deleted: Literal[True]


class ThreadsClearedResponse(BaseModel):
    deleted: Literal[True]


class UnsubscribedResponse(BaseModel):
    """이미 꺼져 있어도 같은 응답이다."""

    unsubscribed: Literal[True]
