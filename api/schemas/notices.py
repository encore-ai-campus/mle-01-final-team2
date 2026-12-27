"""공고 목록 응답(GET /api/notices, 명세 §3.3 NoticeSummary).

명세의 region_names·required_documents·period.start는 지금 정리층 데이터에 없어 빠져 있다.
페이지는 뼈대대로 page/size를 쓴다(명세 §2.5의 limit/cursor는 나중에).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .common import ResponseMeta


class NoticeSummary(BaseModel):
    """목록 카드 1장."""

    notice_id: str = Field(description="공고 ID (예: BIZINFO:PBLN_000000000128083)")
    source_system: str = Field(description="출처: BIZINFO / KSTARTUP / SMES24")
    title: str
    organization: str | None = Field(default=None, description="소관 기관")
    category: str | None = Field(default=None, description="지원 분야(원천 대분류)")
    deadline: str | None = Field(default=None, description="마감일 YYYY-MM-DD. 없으면 상시·예산 소진 시 등")
    is_open: bool = Field(description="모집 중 여부(기준일 기준)")
    detail_url: str | None = Field(default=None, description="원천 상세 페이지")
    fetched_at: str | None = Field(default=None, description="수집 시각")
    region_label: str | None = Field(default=None, description="공고 지역 표시 이름: 전국 / 서울 / 대구·경북 …. 모르면 null")
    region_scope: Literal["NATIONWIDE", "SIDO", "UNKNOWN"] | None = Field(
        default=None, description="NATIONWIDE=전국(전 시도 태그), SIDO=특정 시도, UNKNOWN=지역 정보 없음")
    region_sido_ids: list[str] = Field(default=[], description="공고 시도 개념 ID(region_scope=SIDO일 때)")
    d_day: int | None = Field(default=None, description="마감까지 남은 날(기준일=판정 기준일). 0=오늘 마감, 음수=지남, 마감일 없으면 null")
    related_group_id: str | None = Field(default=None, description="비슷한 공고 묶음 ID(차수·추가 모집 등). GET /api/notices/{id}/related")
    published_at: str | None = Field(default=None, description="게시 시각(기업마당). K-Startup은 없어 null")
    target: str | None = Field(default=None, description="지원 대상 원문(기업마당 지원 대상 분류 / K-Startup 신청 대상 목록)")
    support_amount_max: int | None = Field(default=None, description="지원 내용 글에서 어림한 최대 지원 금액(원). 못 읽으면 null. 정렬·표시용, 판정에 안 씀")


class NoticeListResponse(BaseModel):
    items: list[NoticeSummary]
    page: int
    size: int
    total: int = Field(description="필터를 적용한 뒤 전체 공고 수")
    excluded_other_region: int = Field(default=0, description="region을 줬을 때 다른 시도 공고라 뺀 수")
    meta: ResponseMeta | None = Field(default=None, description="명세 §2.1 공통 meta")

class PeerCategory(BaseModel):
    name: str = Field(description="지원 분야(원천 대분류)")
    total: int
    industry_total: int | None = Field(description="그중 고른 업종이 적힌 공고 수. 업종을 고르지 않으면 null")


class PeerIndustry(BaseModel):
    key: str
    label: str


class PeerNoticesResponse(BaseModel):
    """같은 업종·지역 기업이 볼 만한 모집 중 공고. 공고 수만 센다. 신청·선정 실적이 아니다."""

    region_label: str | None = Field(description="거른 시도 이름. 지역을 주지 않으면 null")
    industries: list[PeerIndustry] = Field(description="고를 수 있는 업종")
    total: int = Field(description="지역으로 거른 모집 중 공고 수(전국·지역 모름 포함)")
    industry_total: int | None = Field(description="그중 제목이나 대상에 고른 업종이 적힌 공고 수")
    categories: list[PeerCategory]
    soon_days: int
    soon_total: int = Field(description="soon_days일 안에 마감하는 공고 수(업종을 골랐으면 그 업종만)")
    soon: list[NoticeSummary] = Field(description="그중 마감이 가까운 몇 건")


class NoticeSection(BaseModel):
    """원문 구역 1개(정리층 청크). N-03 근거 위치가 source_span을 쓴다."""

    chunk_id: str
    section: str = Field(description="구역 이름: eligibility_api, support_details, att_eligibility@f0-1612 …")
    origin: str = Field(description="API / ATTACHMENT")
    text: str
    source_span: dict | list | None = Field(default=None, description="첨부 원문 안의 위치. API 구역은 없음")


class NoticeDetail(NoticeSummary):
    """N-02 공고 상세. NoticeSummary를 물려받고 원문을 더한다."""

    meta: ResponseMeta | None = Field(default=None, description="명세 §2.1 공통 meta")

    application_start: str | None = Field(default=None, description="접수 시작일")
    period_status: str | None = Field(default=None, description="OPEN_WITH_DEADLINE 등")
    apply_url: str | None = None
    contact_text: str | None = Field(default=None, description="담당 기관·연락처(공개 정보, 가리지 않음)")
    attachments: dict | None = Field(default=None, description="첨부 상태: count, text_extracted, preview_only, note")
    requirements_status: str = Field(description="본문 요건 정규화 상태: parsed / partial / unparsed")
    related_count: int = Field(default=0, description="같은 묶음의 다른 공고 수(마감 보관 포함)")
    sections: list[NoticeSection]


class LinkedNotice(NoticeSummary):
    kind: Literal["CORRECTED", "EXTENDED", "REPOSTED", "ADDITIONAL", "DUPLICATE", "UMBRELLA"] = Field(
        description="뒤 공고 제목에 적힌 표시: 정정·변경 / 기간 연장 / 재공고 / 추가 모집. DUPLICATE=같은 공고를 다시 올림, UMBRELLA=통합 공고")


class NoticeLinksOut(BaseModel):
    """통합공고(F6.3)와 앞뒤 공고(F6.4). 포털이 준 연결이 아니라 데이터에 적힌 값으로 이은 것이다(api/services/notice_links.py)."""

    mark: str | None = Field(description="이 공고 제목에 적힌 표시(kind와 같은 값). 없으면 null")
    previous: LinkedNotice | None = Field(description="이 공고가 고치거나 이어받은 바로 앞 공고")
    following: LinkedNotice | None = Field(description="이 공고 뒤에 나온 정정·연장·재공고·추가 모집 공고")
    same_as: LinkedNotice | None = Field(description="같은 공고가 다른 번호로 다시 올라왔을 때 지금 목록에 보이는 쪽")
    is_umbrella: bool = Field(description="제목에 '통합 공고'라고 적혀 세부사업 여러 개를 담은 공고인지")
    parent: LinkedNotice | None = Field(description="제목 괄호에 이름이 적힌 상위 통합 공고")
    children: list[NoticeSummary] = Field(description="이 통합 공고 이름을 제목에 적은 모집 중 세부사업 공고")
    program_name: str | None = Field(description="K-Startup이 준 통합공고 사업 이름")
    program_total: int = Field(description="같은 통합공고 사업의 다른 공고 수(마감 포함)")
    program_open: int = Field(description="그중 모집 중인 공고 수")
    program_items: list[NoticeSummary] = Field(description="그중 모집 중인 공고. 마감 가까운 순 10건까지")
    edited_on: str | None = Field(description="포털에 올린 날보다 뒤에 고친 기록이 있으면 그 날짜(기업마당만)")


class NoticeRelatedResponse(BaseModel):
    """N-04 관련 공고. items는 이름이 비슷한 묶음(related_group_id)일 뿐이고, 근거가 있는 연결은 links에 있다."""

    notice_id: str
    related_group_id: str | None
    items: list[NoticeSummary]
    total: int
    links: NoticeLinksOut | None = Field(default=None, description="통합공고·앞뒤 공고")
    meta: ResponseMeta | None = Field(default=None, description="명세 §2.1 공통 meta")


class EvidenceSpan(BaseModel):
    """found=false면 chunk_id부터 end까지는 응답에 없다."""

    cond_id: str
    text: str = Field(description="조건 근거 문구")
    found: bool = Field(description="원문 구역에 글자 그대로 있는지")
    chunk_id: str | None = Field(default=None, description="N-02 sections의 chunk_id")
    section: str | None = None
    start: int | None = Field(default=None, description="구역 글 안의 시작 위치")
    end: int | None = None


class NoticeSpansResponse(BaseModel):
    """N-03 근거 위치. 문서용 모델이다(health.py 머리말)."""

    notice_id: str
    evaluation_id: str
    spans: list[EvidenceSpan]
