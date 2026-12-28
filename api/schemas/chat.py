"""POST /api/chat 요청. 응답은 SSE 이벤트 스트림이다(기초 설계서 §8 스트리밍).

이벤트 종류와 필드는 agent/events.py에 있다(문서 docs/api/CHAT_EVENTS.md).
각 이벤트는 `event: <종류>` 줄과 `data: {"type": "<종류>", ...}` 줄로 보낸다.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .eligibility import ApplicantProfile


HISTORY_TURNS = 6   # 메시지 수(사용자·도우미 한 쌍이 1턴, 최근 3턴). agent/history.py MAX_TURNS와 같다
HISTORY_TEXT = 500  # 메시지당 글자 수 상한(넘으면 자른다)

# 명세(OpenAPI)에 적는 성공 응답. JSON이 아니라 모델 대신 내용 종류를 적는다
STREAM_DOC = {"description": "SSE 이벤트 스트림. 이벤트 종류와 필드는 docs/api/CHAT_EVENTS.md",
              "content": {"text/event-stream": {"schema": {"type": "string"}}}}


class HistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(default="", description=f"메시지 본문. {HISTORY_TEXT}자를 넘으면 자른다")

    @field_validator("text", mode="before")
    @classmethod
    def _cap(cls, v):
        return str(v or "")[:HISTORY_TEXT]


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000, description="질문. 개인정보(번호·연락처)는 넣지 않는다")
    profile: ApplicantProfile = Field(default_factory=ApplicantProfile, description="조건 폼 입력(범주형)")
    notice_id: str | None = Field(default=None, max_length=80, description="특정 공고를 지목하면 검색 없이 그 공고만 판정")
    top: int = Field(default=5, ge=1, le=20)
    include_closed: bool = False
    ask_count: int = Field(default=0, ge=0, le=2, description="이미 되물은 횟수(최대 2회)")
    agent: Literal["auto", "eligibility", "notice_qa", "definition", "graph_query"] = Field(
        default="auto", description="auto면 오케스트레이터가 고른다. 아니면 그 에이전트만 실행")
    history: list[HistoryTurn] = Field(
        default_factory=list,
        description=f"앞 대화(오래된 것부터). 최근 {HISTORY_TURNS}개 메시지(3턴)만, 메시지당 {HISTORY_TEXT}자까지 쓴다. 사용자 턴에도 입력 가드를 걸어 걸린 턴은 버린다. "
                    "계획·경로 결정, 지시어 해소('그 공고'), 공고 질의 재작성에만 쓴다")
    own_model_only: bool = Field(
        default=False, description="우리 모델만 쓰기. 켜면 우리 모델이 답하지 못해도 외부 모델(OpenAI)로 보내지 않는다")
    last_notice_ids: list[str] = Field(
        default_factory=list, description="앞 답변이 가리킨 공고 id(인용·판정 순). '그 공고'·'거기' 같은 지시어를 이 공고로 푼다")

    @field_validator("history", mode="before")
    @classmethod
    def _recent(cls, v):
        return list(v or [])[-HISTORY_TURNS:]

    @field_validator("last_notice_ids", mode="before")
    @classmethod
    def _ids(cls, v):
        return [str(x)[:80] for x in (v or []) if x][:10]
