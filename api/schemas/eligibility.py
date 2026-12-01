"""조건 입력과 규칙 판정 응답(POST /api/eligibility). 모델 없이 규칙 평가기 결과만 담는다."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from .common import ResponseMeta

Verdict = Literal["ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"]
CondStatus = Literal["SATISFIED", "UNSATISFIED", "UNKNOWN"]


class ApplicantProfile(BaseModel):
    """신청자 조건. 비워 둔 값(None)은 '모름'이며 '제한 없음'으로 보지 않는다."""

    region: str | None = Field(default=None, description="사업장 소재지 개념 ID (예: REGION:1127000000)")
    business_age_years: float | None = Field(default=None, ge=0, description="업력(년)")
    pre_founder: bool | None = Field(default=None, description="사업자등록 전 예비창업자")
    founder_age: int | None = Field(default=None, ge=0, le=120, description="대표자 만 나이")
    applicant_type: str | list[str] | None = Field(default=None, description="신청 대상 유형. 여러 개면 하나라도 맞으면 충족(A-5)")
    business_start_date: date | None = Field(default=None, description="사업 개시일. 넣으면 업력을 기준일로 정확히 계산(A-2)")
    birth_date: date | None = Field(default=None, description="대표자 생년월일. 넣으면 만 나이를 기준일로 계산(A-4)")
    sme_status: Literal["certified", "expected"] | None = Field(
        default=None, description="certified=중소기업확인서 보유, expected=중소기업 예정(확인서 없음) (E-5)")
    sme_facts: dict | None = Field(default=None, description="중소기업 상세 입력(선택): 업종 코드·평균매출액·자산총액·독립성 등")
    business_types: list[str] | None = Field(default=None, max_length=20,
                                             description="사업 형태(협동조합·소셜벤처기업 등). 하나라도 맞으면 충족, 빈 목록은 '해당 없음'(G-2)")
    certifications: list[str] | None = Field(default=None, max_length=20,
                                             description="보유 인증·확인(벤처기업·이노비즈·기업부설연구소, 사회적기업·마을기업·자활기업과 그 예비 등). 빈 목록은 '해당 없음'(G-2)")
    employees: int | None = Field(default=None, ge=0, description="상시 근로자 수(G-2)")
    revenue_krw: float | None = Field(default=None, ge=0, description="최근 결산연도 매출액(원)(G-2)")


class EligibilityRequest(BaseModel):
    profile: ApplicantProfile
    question: str = Field(default="", max_length=500, description="검색어(선택). 비우면 판정만 한다")
    top: int = Field(default=10, ge=1, le=50)
    include_closed: bool = False
    source: Literal["BIZINFO", "KSTARTUP"] | None = None


class ConditionResult(BaseModel):
    cond_id: str
    attribute: str
    status: CondStatus
    strength: str
    reason: str
    evidence: str = ""
    path: list[str] | None = None
    flags: list[str] = []


class UnparsedExcerpt(BaseModel):
    chunk_id: str
    section: str = Field(description="구역 이름(eligibility_api, att_eligibility@…, att_exclusion@…)")
    label: str = Field(description="화면 표시용 구역 이름")
    text: str


class NoticeVerdict(BaseModel):
    notice_id: str
    verdict: Verdict
    structured: str
    reasons: list[str]
    conditions: list[ConditionResult]
    score: float | None = None
    # 출처·수집 시각(근거 표시 의무, N-05). 엔진 공고 정보에서 채운다
    title: str | None = None
    source: str | None = None
    detail_url: str | None = None
    fetched_at: str | None = None
    deadline: str | None = None
    # REQ_UNPARSED일 때 자동으로 해석하지 못한 자격 요건의 원문 구역(§7.3 #3). 판정에는 쓰지 않고 사용자가 직접 확인하도록 보인다
    unparsed_text: list[UnparsedExcerpt] = []


class EligibilityResponse(BaseModel):
    evaluated: int
    candidates: int
    counts: dict[str, int]
    results: list[NoticeVerdict]
    input_layer: str = Field(description="판정에 쓴 데이터 층(cleaned / parsed)")
    meta: ResponseMeta | None = Field(default=None, description="명세 §2.1 공통 meta(수집 시각·버전·면책 문구)")
    evaluation_id: str | None = Field(default=None, description="판정 ID(명세 §5.0). 공고ID 없이 프로필·데이터 버전으로 정해지는 결정적 ID")
    searched: dict | None = Field(default=None, description="찾아본 범위(명세 E-01): 판정한 공고 수·출처·마감 포함 여부")
    reason_codes: list[str] = Field(default=[], description="후보 0건이면 NO_MATCH(EX-01). 질문 주제에 맞는 공고가 없어 비웠으면 NO_TOPIC_MATCH도 붙는다")
    relax_hints: list[dict] = Field(default=[], description="후보 0건일 때 풀면 후보가 생기는 조건: {field, label, candidates}")
