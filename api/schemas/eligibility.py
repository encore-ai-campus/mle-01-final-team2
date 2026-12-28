"""조건 입력과 규칙 판정 응답(POST /api/eligibility). 모델 없이 규칙 평가기 결과만 담는다."""
from __future__ import annotations

import math
from datetime import date
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationInfo,
    field_validator,
    model_validator,
)

from ..core.errors import api_error
from .common import ResponseMeta

Verdict = Literal["ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"]
CondStatus = Literal["SATISFIED", "UNSATISFIED", "UNKNOWN"]


ProfileFactState = Literal["MISSING", "NOT_APPLICABLE", "PROVIDED", "CONFLICT", "INVALID", "AS_OF_UNKNOWN"]
ProfileFactValue = StrictStr | StrictInt | StrictFloat | StrictBool | date | list[StrictStr] | None


class ProfileFact(BaseModel):
    """A provenance-aware applicant fact. Presence is never inferred from a falsey value."""

    model_config = ConfigDict(extra="forbid")

    fact_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_.-]*$")
    state: ProfileFactState
    value: ProfileFactValue = None
    object_id: str | None = Field(default=None, min_length=1, max_length=120)
    object_type: Literal["ENTERPRISE", "HEADQUARTERS", "BRANCH", "FACTORY", "RESEARCH_ORG", "PERSON", "CONTRACT", "OTHER"] | None = None
    notice_id: str | None = Field(default=None, min_length=1, max_length=160)
    track_id: str | None = Field(default=None, min_length=1, max_length=120)
    unit: Literal["KRW", "USD", "MONTH", "YEAR", "DAY", "M2", "PERSON", "PERCENT"] | None = None
    code_system: str | None = Field(default=None, max_length=80)
    issuer: str | None = Field(default=None, max_length=200)
    as_of: date | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    fact_valid_from: date | None = None
    fact_valid_until: date | None = None
    source: str | None = Field(default=None, max_length=300)
    source_kind: Literal["APPLICANT_DECLARATION", "GOVERNMENT_VERIFICATION", "DOCUMENT", "OTHER"] = "APPLICANT_DECLARATION"

    @field_validator("value")
    @classmethod
    def reject_nonfinite_fact_numbers(cls, value):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("fact values must be finite")
        return value

    @model_validator(mode="after")
    def validate_state_and_validity(self):
        if self.state == "PROVIDED" and self.value is None:
            raise ValueError("PROVIDED facts require a value; use false or [] when explicitly known")
        if self.state in {"MISSING", "NOT_APPLICABLE", "CONFLICT", "INVALID"} and self.value is not None:
            raise ValueError(f"{self.state} facts cannot carry a resolved value")
        if self.valid_from and self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("valid_until must be on or after valid_from")
        if self.fact_valid_from and self.fact_valid_until and self.fact_valid_until < self.fact_valid_from:
            raise ValueError("fact_valid_until must be on or after fact_valid_from")
        enum_values = {
            "enterprise.operating_status": {"ACTIVE", "SUSPENDED", "CLOSED"},
            "enterprise.listing_status": {"LISTED", "UNLISTED"},
            "enterprise.legal_form": {"INDIVIDUAL_BUSINESS", "CORPORATION"},
            "enterprise.succession_status": {"NOT_STARTED", "IN_PROGRESS", "COMPLETED"},
            "enterprise.succession_intent": {"INTENDED", "NOT_INTENDED"},
        }
        allowed = enum_values.get(self.fact_id)
        if self.state == "PROVIDED" and allowed is not None and (type(self.value) is not str or self.value not in allowed):
            raise ValueError(f"{self.fact_id} value must be one of {sorted(allowed)}")
        if self.fact_id == "enterprise.tax_arrears":
            raise ValueError("use enterprise.tax_arrears.national or enterprise.tax_arrears.local independently")
        if self.state == "PROVIDED" and self.fact_id in {"enterprise.tax_arrears.national", "enterprise.tax_arrears.local"} and type(self.value) is not bool:
            raise ValueError("national/local tax arrears facts require explicit boolean values")
        if self.state == "PROVIDED" and self.fact_id == "enterprise.legal_form":
            if not isinstance(self.value, str) or self.code_system != "KR_LEGAL_FORM_V1":
                raise ValueError("legal_form requires an allowed code and code_system KR_LEGAL_FORM_V1")
        if self.state == "PROVIDED" and self.fact_id.startswith("enterprise."):
            if self.object_type != "ENTERPRISE" or not self.object_id:
                raise ValueError("enterprise facts require an explicit enterprise object identity")
        if self.state == "PROVIDED" and self.fact_id == "enterprise.industry_code":
            if not isinstance(self.value, str) or not self.code_system:
                raise ValueError("industry codes require a string value and code_system")
        if self.state == "PROVIDED" and self.fact_id.startswith("business_site."):
            if not self.object_id or self.object_type not in {"HEADQUARTERS", "BRANCH", "FACTORY", "OTHER"}:
                raise ValueError("site facts require a typed site object identity")
        if self.state == "PROVIDED" and self.fact_id.startswith("certification.") and not self.issuer:
            raise ValueError("certification facts require the issuing organization")
        return self


class ProfileTrackSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notice_id: str = Field(min_length=1, max_length=160)
    track_id: str | None = Field(default=None, min_length=1, max_length=120)
    state: Literal["MISSING", "PROVIDED", "CONFLICT", "INVALID"] = "PROVIDED"
    source: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def validate_selection_state(self):
        if self.state == "PROVIDED" and not self.track_id:
            raise ValueError("PROVIDED track selection requires track_id")
        if self.state != "PROVIDED" and self.track_id is not None:
            raise ValueError("unresolved track selection cannot carry a selected track_id")
        return self


class ProfileFactContract(BaseModel):
    """Optional additive v1 envelope; null means the legacy client omitted the contract."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["profile-facts-v1", "profile-facts-v2"] = "profile-facts-v1"
    facts: list[ProfileFact] | None = Field(default=None, max_length=500)
    track_selections: list[ProfileTrackSelection] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def reject_duplicate_fact_keys(self):
        seen: dict[tuple, ProfileFact] = {}
        for fact in self.facts or []:
            key = (fact.fact_id, fact.notice_id, fact.track_id, fact.object_id, fact.as_of)
            if key in seen:
                raise ValueError("duplicate fact key; represent conflicting values once with state CONFLICT")
            seen[key] = fact
        tracks: set[str] = set()
        for selection in self.track_selections:
            if selection.notice_id in tracks:
                raise ValueError("one track selection per notice is allowed")
            tracks.add(selection.notice_id)
        return self

    def validate_track_catalog(self, tracks_by_notice: dict[str, set[str]]) -> list[str]:
        """Return invalid selections only when a caller supplies that notice's known catalog."""
        return [s.notice_id for s in self.track_selections
                if s.state == "PROVIDED" and s.track_id not in tracks_by_notice.get(s.notice_id, set())]

    def get_fact(self, fact_id: str, *, notice_id: str | None = None, track_id: str | None = None,
                 object_id: str | None = None, as_of: date | None = None) -> ProfileFact | None:
        matches = [f for f in (self.facts or []) if f.fact_id == fact_id and f.notice_id == notice_id
                   and f.track_id == track_id and f.object_id == object_id and f.as_of == as_of]
        return matches[0] if len(matches) == 1 else None

    def resolve_fact(self, fact_id: str, *, notice_id: str, track_id: str | None,
                     object_type: str, object_id: str | None, as_of: date) -> ProfileFact | None:
        """Resolve using evaluator policy; unresolved states shadow less-specific facts."""
        row = resolve_profile_fact_record(
            [fact.model_dump(mode="json") for fact in (self.facts or [])], fact_id=fact_id,
            notice_id=notice_id, track_id=track_id, object_type=object_type,
            object_id=object_id, as_of=as_of,
        )
        if row is None:
            return None
        return ProfileFact.model_validate(row)


def resolve_profile_fact_record(facts: list[dict], *, fact_id: str, notice_id: str,
                                track_id: str | None, object_type: str,
                                object_id: str | None, as_of: date) -> dict | None:
    """Shared fail-closed resolver for API model and evaluator.

    Exact notice scope overrides common scope; within that tier, exact track scope
    overrides shared scope. Any non-PROVIDED value at the winning scope blocks
    fallback. An omitted object selector is accepted only for a unique object.
    """
    if type(as_of) is not date or not isinstance(facts, list):
        return None
    target_date = as_of.isoformat()
    candidates = [f for f in facts if isinstance(f, dict) if f.get("fact_id") == fact_id
                  and f.get("notice_id") in (None, notice_id)
                  and f.get("track_id") in (None, track_id)
                  and f.get("object_type") == object_type
                  and (object_id is None or f.get("object_id") == object_id)]
    if object_id is None:
        object_ids = {f.get("object_id") for f in candidates}
        if len(object_ids) != 1 or None in object_ids:
            return None
    if not candidates:
        return None
    notice_specific = [f for f in candidates if f.get("notice_id") == notice_id]
    candidates = notice_specific or [f for f in candidates if f.get("notice_id") is None]
    if track_id is not None:
        track_specific = [f for f in candidates if f.get("track_id") == track_id]
        candidates = track_specific or [f for f in candidates if f.get("track_id") is None]
    dated = [f for f in candidates if f.get("as_of") == target_date]
    candidates = dated or candidates
    if len(candidates) != 1 or candidates[0].get("state") != "PROVIDED" or candidates[0].get("as_of") != target_date:
        return None
    return candidates[0]


class SupportHistoryRecord(BaseModel):
    """One explicitly classified support event; its recipient and event date are mandatory."""

    model_config = ConfigDict(extra="forbid")

    program_type: str = Field(min_length=1, max_length=120)
    recipient_scope: Literal["ENTERPRISE", "PERSON"]
    event_type: Literal["APPLIED", "AWARDED", "RECEIVED", "DECLINED", "WITHDRAWN"]
    event_date: date


class ApplicantProfile(BaseModel):
    """신청자 조건. 비워 둔 값(None)은 '모름'이며 '제한 없음'으로 보지 않는다."""

    # Unknown names must not turn supplied facts into missing input silently.
    model_config = ConfigDict(extra="forbid")

    region: str | None = Field(default=None, description="사업장 소재지 개념 ID (예: REGION:1127000000)")
    business_age_years: float | None = Field(default=None, ge=0, description="업력(년)")
    pre_founder: bool | None = Field(default=None, description="사업자등록 전 예비창업자")
    founder_age: int | None = Field(default=None, ge=0, le=120, description="대표자 만 나이")
    applicant_type: str | list[str] | None = Field(default=None, description="신청 대상 유형. 여러 개면 하나라도 맞으면 충족(A-5)")
    applicant_origin: Literal["DOMESTIC", "FOREIGN"] | None = Field(default=None, description="신청 주체의 국내·외 구분")
    market_entry_intent: bool | None = Field(default=None, description="한국 내 창업 또는 한국 시장 진출 의향")
    business_start_date: date | None = Field(default=None, description="사업 개시일. 넣으면 업력을 기준일로 정확히 계산(A-2)")
    birth_date: date | None = Field(default=None, description="대표자 생년월일. 넣으면 만 나이를 기준일로 계산(A-4)")
    sme_status: Literal["certified", "expected"] | None = Field(
        default=None, description="certified=중소기업확인서 보유, expected=중소기업 예정(확인서 없음) (E-5)")
    sme_cert_valid_until: date | None = Field(
        default=None, description="중소기업확인서 유효기간 끝나는 날(선택). 기준일 전에 끝나면 확인서 없음(중소기업 예정)으로 본다")
    sme_facts: dict | None = Field(default=None, description="중소기업 상세 입력(선택): 업종 코드·평균매출액·자산총액·독립성 등")
    business_types: list[str] | None = Field(default=None, max_length=20,
                                             description="사업 형태(협동조합·소셜벤처기업 등). 하나라도 맞으면 충족, 빈 목록은 '해당 없음'(G-2)")
    industry_sectors: list[str] | None = Field(default=None, max_length=20,
                                                description="신청 기업의 명시된 산업 분야")
    certifications: list[str] | None = Field(default=None, max_length=20,
                                             description="보유 인증·확인(벤처기업·이노비즈·기업부설연구소, 사회적기업·마을기업·자활기업과 그 예비 등). 빈 목록은 '해당 없음'(G-2)")
    employees: int | None = Field(default=None, ge=0, description="상시 근로자 수(G-2)")
    revenue_krw: float | None = Field(default=None, ge=0, description="최근 결산연도 매출액(원)(G-2)")
    individual_career_years: float | None = Field(default=None, ge=0, description="개인 신청자의 확인된 관련 경력 연수. 기업 업력과 별도 입력")
    support_history_complete: bool | None = Field(default=None, description="전체 사업·수혜 대상·기간에 걸쳐 지원 이력을 완전하게 확인했는지 여부")
    support_history: list[SupportHistoryRecord] | None = Field(default=None, max_length=500, description="신청·선정·수혜 지원 이력. 미입력은 이력 없음으로 간주하지 않음")


    fact_contract: ProfileFactContract | None = None

    @field_validator("business_age_years", "founder_age", "employees", "revenue_krw", "individual_career_years", mode="before")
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
    top: int = Field(default=10, ge=1, le=2000)  # 화면은 판정한 공고 전부를 받아 쪽 번호로 나눠 본다(2026-12-17)
    include_closed: bool = False
    source: Literal["BIZINFO", "KSTARTUP", "SMES24"] | None = None
    include_other_regions: bool = Field(default=False, description="지역 검색 필터(결정 C-6 ②)를 끄고 다른 시도 공고도 결과 맨 뒤에 넣는다. "
                                        "기본은 프로필 지역과 다른 특정 시도 공고를 뺀다(판정은 그대로)")
    full_list: bool = Field(default=False, description="공고 찾기 화면용(2026-12-17): 조건 미충족 공고도 결과 맨 뒤에 넣는다(다른 시도 공고는 "
                            "include_other_regions를 따른다). 결과는 목록용으로 줄인다"
                            "(unparsed_text·requirements·조건 evidence/path/flags 비움, 조건 미충족 공고는 checklist 없음)")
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
    # 임시 통과(2026-12-09 사용자 결정·팀 검토 전, tools/graphrag/provisional.py): 본문 요건 미검수만 걸려 확인 필요였던 공고를
    # 조건 충족으로 임시로 올렸으면 true. 사유에 PROVISIONAL_PASS가 붙고, 원래 판정은 verdict_before에 남는다
    provisional: bool = False
    verdict_before: Verdict | None = None
    # 구조 조건은 맞음, 본문 확인 필요(2026-12-16 사용자 결정·팀 검토 전, PROVISIONAL_PASS_MODE=label): 판정은 확인 필요 그대로
    structure_ok: bool = False
    # 확인 필요 세분(2026-12-17 사용자 결정·팀 검토 전, evaluator.basic_conditions_met): 판정은 그대로, 표시만 나눈다
    basic_met: bool = Field(default=False, description="확인 필요 중 기본 조건은 모두 충족하고 공고별 개별 조건만 남은 공고")
    individual_conditions: list[str] = Field(default=[], description="사용자가 직접 확인할 공고별 개별 조건 원문(판정 규칙이 없는 조건)")
    # 출처·수집 시각(근거 표시 의무, N-05). 엔진 공고 정보에서 채운다
    title: str | None = None
    source: str | None = None
    detail_url: str | None = None
    fetched_at: str | None = None
    deadline: str | None = None
    # 공고찾기 결과 정렬·표시용(2026-12-14): 기관명순·지원 금액순·최신 등록순. 판정에는 쓰지 않는다
    organization: str | None = None
    support_amount_max: int | None = Field(default=None, description="글에서 어림한 최대 지원 금액(원). 못 읽으면 null")
    published_at: str | None = None
    application_start: str | None = None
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
    basic_met_count: int = Field(default=0, description="counts.NEEDS_CHECK 중 '기본 조건 충족 · 개별 조건 확인' 공고 수")
    missing_inputs: list[dict] = Field(default=[], description="'기본 조건 확인 필요' 공고에서 비어 있는 내 조건: {field, notices}(많은 순). "
                                       "field는 프로필 입력 이름(region_detail = 시·군·구)")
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


class KeyQuestion(BaseModel):
    field: Literal["region", "region_detail", "stage", "founder_age", "applicant_type", "sme_status", "business_types",
                   "certifications", "employees", "revenue"] = Field(description="물을 조건. stage는 창업 여부와 업력을 함께 묻는다")
    notices: int = Field(description="'기본 조건 확인 필요' 공고 중 이 조건이 비어 있어 확인하지 못한 공고 수")
    fewer: int | None = Field(description="어떤 답을 골라도 적어도 이만큼 줄어드는 '기본 조건 확인 필요' 공고 수. field=region이면 null")


class KeyQuestionResponse(BaseModel):
    question: KeyQuestion | None = Field(description="물을 것이 없으면 null")


# ---------- 문서용 응답(E-02~E-04). 라우터의 responses=에만 쓴다(health.py 머리말) ----------
class MyValue(BaseModel):
    value: Any = Field(description="입력한 값. source=MISSING이면 null")
    source: Literal["INPUT", "DERIVED", "MISSING"]
    field: str | None = Field(description="프로필 필드 이름. 입력 폼에 없는 속성이면 null")


class CheckRequired(BaseModel):
    label: str


class CheckEvidence(BaseModel):
    text: str


class ConditionCheck(BaseModel):
    cond_id: str
    attribute: str
    strength: str | None
    required: CheckRequired = Field(description="공고가 요구하는 값(공고 근거 글)")
    my_value: MyValue
    result: CondStatus
    reason: str
    evidence: CheckEvidence
    path: list[str] | None
    flags: list[str]


class EligibilityChecksResponse(BaseModel):
    """E-02 한 공고의 조건별 검증표."""

    notice_id: str
    result: NoticeVerdict
    checks: list[ConditionCheck]
    by_result: dict[str, int] = Field(description="판정 결과별 조건 수. 0인 것은 키가 없다")
    by_source: dict[str, int] = Field(description="값 출처별 조건 수. 0인 것은 키가 없다")
    evaluation_id: str
    meta: ResponseMeta


class NextQuestion(BaseModel):
    field: str
    label: str
    input: Literal["CONCEPT_REGION", "DATE", "BOOLEAN", "MULTI_SELECT", "SELECT", "NUMBER"]
    cond_id: str


class ClarifyResponse(BaseModel):
    """E-04 답을 더해 다시 판정한 결과."""

    evaluation_id: str
    parent_evaluation_id: str
    changed_fields: list[str]
    before: NoticeVerdict
    after: NoticeVerdict
    next_questions: list[NextQuestion] = Field(description="더 물을 것(최대 3개). 두 번 물었으면 빈 목록")
    ask_count: int
    reason_codes: list[str] = Field(description="두 번 물어도 모르는 값이 남으면 INSUFFICIENT_PROFILE")
    meta: ResponseMeta


class PathInput(BaseModel):
    field: str
    value: Any


class PathInputStep(BaseModel):
    step: Literal["INPUT"]
    items: list[PathInput]


class ConceptPath(BaseModel):
    cond_id: str
    attribute: str
    nodes: list[str]
    hops: int


class PathConceptStep(BaseModel):
    step: Literal["CONCEPT"]
    paths: list[ConceptPath]


class PathDefinitionStep(BaseModel):
    step: Literal["DEFINITION_LAW"]
    chain_status: Literal["BROKEN", "GRAPH", "NOT_NEEDED"]
    broken: list[str] = Field(description="정의 연결이 끊긴 조건 ID")
    graph_url: str = Field(description="시각화용 노드·간선을 주는 경로(GET /api/graph/path)")


class EvaluatedCondition(BaseModel):
    cond_id: str
    attribute: str
    strength: str | None
    result: CondStatus
    reason: str


class PathEvaluateStep(BaseModel):
    step: Literal["EVALUATE"]
    conditions: list[EvaluatedCondition]


class PathCombineStep(BaseModel):
    step: Literal["COMBINE"]
    verdict: Verdict
    reason_codes: list[str]
    requirements: list[dict] = Field(description="NoticeVerdict.requirements와 같다")
    rule: str


class ReasoningPathResponse(BaseModel):
    """E-03 추론 과정. steps는 늘 INPUT → CONCEPT → DEFINITION_LAW → EVALUATE → COMBINE 순서다."""

    notice_id: str
    steps: list[PathInputStep | PathConceptStep | PathDefinitionStep | PathEvaluateStep | PathCombineStep]
    verdict: Verdict
    evaluation_id: str
    meta: ResponseMeta
