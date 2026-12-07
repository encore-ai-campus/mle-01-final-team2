"""조건 입력과 규칙 판정 응답(POST /api/eligibility). 모델 없이 규칙 평가기 결과만 담는다."""
from __future__ import annotations

from datetime import date
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from ..core.errors import api_error
from .common import ResponseMeta

Verdict = Literal["ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"]
CondStatus = Literal["SATISFIED", "UNSATISFIED", "UNKNOWN"]


class ApplicantProfile(BaseModel):
    """신청자 조건. 비워 둔 값(None)은 '모름'이며 '제한 없음'으로 보지 않는다."""

    # Unknown names must not turn supplied facts into missing input silently.
    model_config = ConfigDict(extra="forbid")

    region: str | None = Field(default=None, description="사업장 소재지 개념 ID (예: REGION:1127000000)")
    business_age_years: float | None = Field(default=None, ge=0, description="업력(년)")
    pre_founder: bool | None = Field(default=None, description="사업자등록 전 예비창업자")
    founder_age: int | None = Field(default=None, ge=0, le=120, description="대표자 만 나이")
    applicant_type: str | list[str] | None = Field(default=None, description="신청 대상 유형. 여러 개면 하나라도 맞으면 충족(A-5)")
    business_start_date: date | None = Field(default=None, description="사업 개시일. 넣으면 업력을 기준일로 정확히 계산(A-2)")
    birth_date: date | None = Field(default=None, description="대표자 생년월일. 넣으면 만 나이를 기준일로 계산(A-4)")
    sme_status: Literal["certified", "expected"] | None = Field(
        default=None, description="certified=중소기업확인서 보유, expected=중소기업 예정(확인서 없음) (E-5)")
    sme_cert_valid_until: date | None = Field(
        default=None, description="중소기업확인서 유효기간 끝나는 날(선택). 기준일 전에 끝나면 확인서 없음(중소기업 예정)으로 본다")
    sme_facts: dict | None = Field(default=None, description="중소기업 상세 입력(선택): 업종 코드·평균매출액·자산총액·독립성 등")
    business_types: list[str] | None = Field(default=None, max_length=20,
                                             description="사업 형태(협동조합·소셜벤처기업 등). 하나라도 맞으면 충족, 빈 목록은 '해당 없음'(G-2)")
    certifications: list[str] | None = Field(default=None, max_length=20,
                                             description="보유 인증·확인(벤처기업·이노비즈·기업부설연구소, 사회적기업·마을기업·자활기업과 그 예비 등). 빈 목록은 '해당 없음'(G-2)")
    employees: int | None = Field(default=None, ge=0, description="상시 근로자 수(G-2)")
    revenue_krw: float | None = Field(default=None, ge=0, description="최근 결산연도 매출액(원)(G-2)")


    @field_validator("business_age_years", "founder_age", "employees", "revenue_krw", mode="before")
    @classmethod
    def reject_boolean_and_nonfinite_numbers(cls, value, info: ValidationInfo):
        invalid = isinstance(value, bool)
        if isinstance(value, (float, str)):
            try:
                invalid = invalid or not math.isfinite(float(value))
            except ValueError:
                pass  # Normal type/range validation handles other invalid strings.
        if invalid:
            # Keep raw Infinity/NaN out of validation error JSON (which must be finite).
            raise api_error(422, "INVALID_PROFILE", "나이·업력·인원·매출은 유한한 숫자로 입력해 주세요.",
                            fields=[info.field_name])
        return value


class EligibilityRequest(BaseModel):
    profile: ApplicantProfile
    question: str = Field(default="", max_length=500, description="검색어(선택). 비우면 판정만 한다")
    top: int = Field(default=10, ge=1, le=50)
    include_closed: bool = False
    source: Literal["BIZINFO", "KSTARTUP"] | None = None
    include_other_regions: bool = Field(default=False, description="지역 검색 필터(결정 C-6 ②)를 끄고 다른 시도 공고도 결과 맨 뒤에 넣는다. "
                                        "기본은 프로필 지역과 다른 특정 시도 공고를 뺀다(판정은 그대로)")
    individual_filter: Literal["strict", "loose"] | None = Field(
        default=None, description="개인(예비창업자) 신청자 거르기(2026-12-03 사용자 결정, 팀 검토 전). strict: 신청 대상·예비창업자 조건이 "
        "충족인 공고만, loose: 미충족인 공고만 뺀다(확인 필요 포함). 판정은 그대로, 결과를 top으로 자르기 전에 거른다")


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


class ChecklistItem(BaseModel):
    kind: Literal["age", "region", "business_age", "industry", "company_size", "exclusion"]
    label: str = Field(description="화면 표시용 종류 이름(나이, 지역(소재지·거주지) …)")
    text: str = Field(description="원문 문장(200자까지)")
    source_chunk_id: str = Field(description="문장이 나온 원문 구역(청크) ID. N-02 sections의 chunk_id와 같다")
    section: str
    profile_field: str | None = Field(default=None, description="견줘 볼 프로필 필드 이름(founder_age, region …). 제외 대상은 null")
    user_value_hint: str | None = Field(default=None, description="사용자가 입력한 값(또는 미입력 안내). 충족 여부가 아니다")
    parsed: dict | None = Field(default=None, description="나이 범위를 읽었으면 {min, min_inclusive, max, max_inclusive}")
    also: list[str] = Field(default=[], description="같은 문장이 함께 해당하는 다른 종류")


class NoticeVerdict(BaseModel):
    requirements: list[dict] = Field(default_factory=list, description="판정기가 계산한 요건별 연결 논리·상태·조건 ID. 설명용이며 재판정하지 않는다")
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
    # REQ_UNPARSED일 때 원문에서 규칙으로 고른 '직접 확인할 항목'(나이·지역·업력·업종·기업 규모·제외 대상). 판정에는 쓰지 않는다
    checklist: list[ChecklistItem] = []
    region_label: str | None = Field(default=None, description="공고 지역 표시 이름(전국 / 서울 / 대구·경북 …). 모르면 null")
    other_region: bool = Field(default=False, description="프로필 지역과 다른 시도 공고(include_other_regions=true일 때만 결과에 남는다)")
    maybe_other_region: str | None = Field(default=None, description="전 시도 태그지만 이 시도(이름) 사업일 수 있어 뒤로 보낸 공고. "
                                           "프로필 지역과 다를 때만. 판정은 그대로(2026-12-02 사용자 결정·팀 검토 전)")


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
    relax_hints: list[dict] = Field(default=[], description="후보 0건일 때 풀면 후보가 생기는 조건: {field, label, candidates}. "
                                    "지역 검색 필터로 비었으면 field=include_other_regions")
    excluded_other_region: int = Field(default=0, description="지역 검색 필터로 뺀 다른 시도 공고 수(region_filter.excluded_other_region과 같다)")
    region_filter: dict | None = Field(default=None, description="지역 검색 필터(C-6 ②): applied, user_sido, user_sido_label, "
                                       "include_other_regions, other_region, other_region_counts, excluded_other_region")
    individual_filter: dict | None = Field(default=None, description="개인 신청자 거르기를 썼을 때: mode(strict/loose), excluded(뺀 공고 수)")
