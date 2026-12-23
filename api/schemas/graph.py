"""그래프 응답(GET /api/graph/path, /api/concepts). 문서용 모델이다(health.py 머리말)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class GraphNode(BaseModel):
    """id·kind·label은 늘 있고, 나머지는 노드 종류에 따라 있거나 없다."""

    id: str
    kind: str = Field(description="Notice, Requirement, Condition, Concept, Definition, LawArticle, LawAppendix, ExternalLaw")
    label: str
    detail_url: str | None = Field(default=None, description="Notice")
    fetched_at: str | None = Field(default=None, description="Notice")
    logic: str | None = Field(default=None, description="Requirement: AND / OR")
    logic_basis: str | None = Field(default=None, description="Requirement")
    attribute: str | None = Field(default=None, description="Condition")
    operator: str | None = Field(default=None, description="Condition")
    value: Any = Field(default=None, description="Condition: 조건 값(숫자·글자·목록·객체)")
    reviewed: bool | None = Field(default=None, description="Condition")
    scheme: str | None = Field(default=None, description="Concept: region 등. 정의가 붙은 상위 개념에는 없다")
    user: bool | None = Field(default=None, description="사용자 지역이면 true. 아니면 필드가 없다")
    broken: bool | None = Field(default=None, description="사용자 지역에서 닿지 않는 조건 지역이면 true. 아니면 필드가 없다")
    needs_review: bool | None = Field(default=None, description="Definition")
    article_no: str | None = Field(default=None, description="LawArticle·LawAppendix")
    article_title: str | None = Field(default=None, description="LawArticle·LawAppendix")
    source_url: str | None = Field(default=None, description="ExternalLaw")


class GraphEdge(BaseModel):
    """highlight부터는 사용자 지역 경로의 간선에만 있다. 근거 값은 그래프에 적힌 것만 온다."""

    from_: str = Field(alias="from", description="시작 노드 id")
    to: str = Field(description="끝 노드 id")
    type: str = Field(description="HAS_REQUIREMENT, HAS_CONDITION, ABOUT, WITHIN, MEMBER_OF, IS_A, DEFINED_BY, CITES_LAW, PART_OF")
    highlight: bool | None = Field(default=None, description="사용자 지역 → 조건 지역 경로면 true")
    evidence: Any = None
    source: Any = None
    source_field: Any = None
    basis: Any = None
    article_ref: Any = None


class GraphPathResponse(BaseModel):
    notice_id: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class RegionConcept(BaseModel):
    id: str = Field(description="지역 개념 ID(예: REGION:1100000000)")
    name: str | None
    full_name: str | None = Field(description="source=local이면 null(level·parent도 같다)")
    level: Any = Field(description="그래프에 적힌 행정 단계")
    parent: str | None = Field(description="상위 지역 ID")


class ConceptListResponse(BaseModel):
    scheme: Literal["region"]
    source: Literal["neo4j", "local"] = Field(description="local이면 그래프에 닿지 않아 내장 지역 사전을 썼다")
    items: list[RegionConcept]
