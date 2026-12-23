"""상태 확인·공개 정보 응답(GET /health*, /api/meta, /api/auth/config).

여기 모델은 문서용이다(라우터의 responses=). 서버가 나가는 값을 거르거나 검사하지 않는다. 실제 응답과 맞는지는 tests/test_api_response_docs.py가 본다.
기본값이 있는 필드는 경우에 따라 응답에 아예 없을 수 있다(설명에 적었다). 이 폴더의 다른 문서용 모델도 같다.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .common import ResponseMeta


class ConfiguredStores(BaseModel):
    neo4j: bool
    supabase: bool
    llm: bool


class HealthResponse(BaseModel):
    status: Literal["ok"]
    environment: str = Field(description="APP_ENV 값(local, prod 등)")
    configured: ConfiguredStores = Field(description="설정이 있는지만 본다. 실제 연결은 확인하지 않는다")


class LiveResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"] = Field(description="ready면 HTTP 200, not_ready면 503")
    reason: str | None = Field(description="준비되지 않은 까닭 코드(LOADING, ENGINE_LOAD_FAILED, NO_NOTICES 등). 준비됐으면 null")


class LlmHealthResponse(BaseModel):
    providers: dict[str, bool] = Field(description="provider 이름 → 연결됨. 30초 동안 기억한 값")
    breakers: dict[str, Literal["open", "closed"]] = Field(description="provider 이름 → 차단기 상태. open이면 지금 부르지 않는다")
    roles: dict[str, list[str]] = Field(description="역할 → 시도할 provider 이름(순서대로)")


class GraphHealthResponse(BaseModel):
    configured: bool
    reachable: bool


class RrfWeights(BaseModel):
    k: int | float
    w_bm25: int | float
    w_dense: int | float


class GraphBoostStatus(BaseModel):
    weight: int | float
    index: str = Field(description="색인 출처: neo4j / file")


class IndexHealthResponse(BaseModel):
    """검색기가 없으면 dense=false이고 dim부터 graph_boost까지는 응답에 없다."""

    dense: bool = Field(description="벡터 검색을 쓸 수 있는지")
    chunks: int
    indexed: int = Field(description="벡터가 있는 청크 수")
    model: str | None = Field(description="임베딩 모델. 벡터 색인이 없으면 null")
    dim: int | None = Field(default=None, description="벡터 차원. 벡터 색인이 없으면 null")
    rrf: RrfWeights | None = Field(default=None, description="BM25·벡터 순위를 섞는 값")
    source: str | None = Field(default=None, description="벡터 출처: supabase / file. 벡터 색인이 없으면 null")
    last_error: str | None = Field(default=None, description="마지막 벡터 검색 오류. 없으면 null")
    graph_boost: GraphBoostStatus | None = Field(default=None, description="그래프 신호. 꺼져 있으면 null")


class SourceTerms(BaseModel):
    source: str
    name: str
    terms_url: str


class Band(BaseModel):
    code: str
    label: str
    min: int | float
    max: int | float | None = Field(description="위쪽 끝. 끝이 없으면 null")
    max_exclusive: bool | None = Field(default=None, description="true면 max는 '미만' 값. 매출(REV)·업력(BAGE)에만 있다")


class MetaResponse(ResponseMeta):
    sources: list[SourceTerms] = Field(description="출처별 이용 조건 안내")
    bands: dict[str, list[Band]] = Field(description="입력 구간 코드표: EMP(직원 수), REV(매출), AGE(대표자 나이), BAGE(업력)")
    bands_status: str


class AuthConfigResponse(BaseModel):
    enabled: bool
    url: str | None = Field(description="Supabase 주소. enabled=false면 null")
    publishable_key: str | None = Field(description="브라우저에 내보내도 되는 공개 키. enabled=false면 null")
    providers: list[str] = Field(description="켜 둔 로그인 방법(email, google 등). enabled=false면 빈 목록")
