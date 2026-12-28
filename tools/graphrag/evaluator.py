"""조건 평가기: 조건별 3값(SATISFIED/UNSATISFIED/UNKNOWN)과 공고별 판정.

원칙(기초 설계서 §4.2, 온톨로지 설계서 §4.3):
- 못 읽거나 모르는 값은 충족으로 보지 않는다(UNKNOWN). 'UNKNOWN'을 '제한 없음'으로 바꾸지 않는다.
- 판정은 모델이 아니라 이 코드가 한다.
- strength=hard 조건이 UNSATISFIED일 때만 NOT_ELIGIBLE. soft 조건의 불충족은 NEEDS_CHECK(사유 기록).
- 본문 요건이 추출되지 않은 공고(text_requirements=unparsed)는 ELIGIBLE을 만들지 않는다(REQ_UNPARSED).
- 사람이 검수한 본문 요건(`gold_bridge`)은 `gold_requirements`로 들어오며 정답 논리 트리로 합친다. 공고 전체 확인이 없으면(D-1 ②)
  ELIGIBLE을 풀지 않는다. 강도는 구조화 필드와 같은 속성 규칙이다(D-2 ③). 검수 조건이 있는 속성은 구조화 조건보다 우선한다(본문 우선).
- 공고 판정은 그래프와 같은 요건 단위로 한다(`condition_schema.requirement_groups`). 요건마다 `logic`(AND/OR)으로 조건 결과를 합친다.
  예: "예비창업자, 3년미만" 업력은 R2 = OR(업력 3년 미만, 예비창업자)이다.
"""
from __future__ import annotations

import re
from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date

from .condition_schema import requirement_groups
from .regions import RegionGraph
from .social_economy import SOCIAL_ECONOMY

SAT, UNSAT, UNK = "SATISFIED", "UNSATISFIED", "UNKNOWN"
ELIGIBLE, NOT_ELIGIBLE, NEEDS_CHECK = "ELIGIBLE", "NOT_ELIGIBLE", "NEEDS_CHECK"

AGE_OPTION_RANGES = {  # K-Startup 대상 연령 옵션 -> [lo, hi)
    "만 20세 미만": (0, 20),
    "만 20세 이상 ~ 만 39세 이하": (20, 40),
    "만 40세 이상": (40, 200),
}
BUSINESS_AGE_ALL = {"예비창업자", "1년미만", "2년미만", "3년미만", "5년미만", "7년미만", "10년미만"}
APPLICANT_OPTIONS = {"청소년", "대학생", "일반인", "대학", "연구기관", "일반기업", "1인 창조기업"}
# 화면에서 고를 수 있는 값(web/lib/profile.ts와 같다, 시험으로 확인). 여기 없는 표기는 안 골랐다고 해서 '해당 없음'이 아니다
APPLICANT_CHOICES = APPLICANT_OPTIONS | {"예비창업자"}
BUSINESS_TYPE_CHOICES = {"협동조합", "사회적협동조합", "소셜벤처기업", "중견기업", "소상공인"}
CERTIFICATION_CHOICES = {"벤처기업", "이노비즈", "메인비즈", "기업부설연구소", "여성기업", "장애인기업", "사회적기업", "예비사회적기업", "마을기업", "예비마을기업", "자활기업"}
BOUNDARY_YEARS = 0.5  # 기준일(공고일·마감일·신청일)이 불명이라 임계값 ±0.5년은 UNKNOWN


@dataclass(frozen=True)
class RuleOptions:
    """판정 규칙 선택지(`docs/meetings/MEETING_판정규칙_결정시트_2026-11-27.md`). 기본값은 2026-11-27 팀 회의 결정이다.

    예비창업자 관련(C-1·A-3·D-4)은 신규창업 확장 기능으로 미뤄 회의 전 동작을 그대로 둔다. 선택지별 영향은 `rule_options_impact.py`로 잰다.
    """
    c1_pre_founder_not_in_options: str = "unsat"    # C-1(보류) 업력 옵션에 예비창업자가 없을 때 예비창업자: unsat | unknown
    c2_business_age_all_options: str = "satisfied"  # C-2(결정 ②) 업력 옵션 전부 선택: satisfied(제한 없음) | unknown | drop(조건 없음)
    c3_age_all_options: str = "satisfied"           # C-3(결정 ③) 연령 옵션 전부 선택: satisfied | unknown. 본문 요건이 오면 본문 우선(body_priority)
    c4_applicant_all_options: str = "satisfied"     # C-4(결정 ①) 신청 대상 옵션 전부 선택: satisfied | flag(충족 + all_options 표시) | unknown
    c6_bizinfo_org_region: str = "drop"             # C-6(결정 ② 후 ③) 기업마당 소관 기관 시도: drop(검색 필터로만) | soft
    a1_kstartup_region: str = "soft"                # A-1(결정: 강도 유지 + 본문 우선) K-Startup 지원 지역 강도: soft | hard
    a3_pre_founder_missing_with_age: str = "unsat"  # A-3(보류) 예비창업자 여부 미입력 + 업력 입력: unsat | unknown
    a6_unreviewed_group: str = "unknown"            # A-6(결정 ②) 미검수 지역 묶음 충족: unknown | flag(충족 + 표시)
    body_priority: str = "on"                       # A-1·C-3·C-6③: 검수된 본문 조건이 있는 속성은 구조화 필드 조건을 쓰지 않는다: on | off
    d2_gold_strength: str = "by_attribute"          # D-2(결정 ③) 검수 조건 강도: by_attribute(구조화 필드와 같은 규칙, 업력만 hard) | soft
    e2_sales_margin: str = "unknown_5pct"           # E-2(결정 ②) 중소기업 매출 기준 ±5%: unknown_5pct | exact
    f1_scope_varies: str = "needs_check"            # F-1(사용자 결정 2026-11-29, 팀 검토 전) '세부 사업별 상이' 공고의 hard 불충족: needs_check | off(그대로 제외)
    g1_kstartup_age_unreviewed: str = "conditional" # G-1(사용자 결정 2026-12-01, 팀 검토 전) 본문 검수 전 K-Startup 구조화 업력 강도:
                                                    #   conditional(본문 업력 문구가 선택지와 어긋날 때만 soft, text_guard.age_mismatch) | soft | hard
                                                    #   API 업력 선택지와 본문 업력이 달라 잘못 거르던 문제(정답 30건 판정 7,200건 중 438건, docs/evaluation/REPORT_중간점검_검증_v0.1.md §3-5)
    g3_sme_hierarchy: str = "off"                   # G-3(2026-12-02 실험, 팀 검토 전) 기업 규모 계층 추론: off | on
                                                    #   중소기업 ⊃ 소기업·중기업(중소기업기본법 제2조②), 소기업 ⊃ 소상공인(소상공인기본법 제2조).
                                                    #   on: '중기업+소기업' 나열은 중소기업, 상세 입력 판정으로 중소기업 아님이면 하위 유형 조건도 불충족.
                                                    #   사용자가 고른 사업 형태(소상공인·중견기업)로 계층을 추론하지는 않는다(입력 신뢰 문제, 사용자 결정 2026-12-02)
    h1_gold_region_location: str = "hard"           # H-1(사용자 결정 2026-12-17, 팀 검토 전) 검수 지역 조건이 신청자 위치를 말할 때(소재·관내·사업장·주소 등) 강도:
                                                    #   hard(지역이 다르면 미충족) | soft(D-2 그대로, 확인 필요). 지역 이름만 있는 조건은 그대로 soft
                                                    #   모집 중 1,111건 경기 프로필에서 확인 필요 중 지역 soft 불충족 383건(2026-12-17 시뮬레이션)


DEFAULT_OPTIONS = RuleOptions()
OPTION_CHOICES = {"c1_pre_founder_not_in_options": ("unsat", "unknown"), "c2_business_age_all_options": ("satisfied", "unknown", "drop"),
                  "c3_age_all_options": ("satisfied", "unknown"), "c4_applicant_all_options": ("satisfied", "flag", "unknown"),
                  "c6_bizinfo_org_region": ("drop", "soft"), "a1_kstartup_region": ("soft", "hard"),
                  "a3_pre_founder_missing_with_age": ("unsat", "unknown"), "a6_unreviewed_group": ("unknown", "flag"),
                  "body_priority": ("on", "off"), "d2_gold_strength": ("by_attribute", "soft"), "e2_sales_margin": ("unknown_5pct", "exact"),
                  "f1_scope_varies": ("needs_check", "off"), "g1_kstartup_age_unreviewed": ("conditional", "soft", "hard"),
                  "g3_sme_hierarchy": ("off", "on"), "h1_gold_region_location": ("hard", "soft")}
STRUCTURED_HARD = {"business_age"}  # A-1: 구조화 필드 중 hard는 업력뿐이다. D-2 ③으로 검수 조건도 같은 규칙을 쓴다
SME_STATUSES = {"certified", "expected"}  # E-5: 중소기업확인서 보유 / 중소기업 예정(확인서 미보유)
ALL_AGE_RANGES = sorted(AGE_OPTION_RANGES.values())


@dataclass
class Profile:
    """가상 신청자 프로필. None이면 입력하지 않은 값(UNKNOWN)."""
    region: str | None = None            # 사업장 소재지 개념 ID (예: REGION:1127000000)
    business_age_years: float | None = None
    pre_founder: bool | None = None       # 사업자등록 전 예비창업자
    founder_age: int | None = None
    applicant_type: str | list[str] | None = None  # K-Startup 신청 대상 값. A-5 ②: 여러 개를 받고 하나라도 맞으면 충족
    applicant_origin: str | None = None  # DOMESTIC | FOREIGN, when explicitly supplied
    market_entry_intent: bool | None = None
    sme_facts: dict | None = None         # 중소기업 상세 입력(definition_rules.evaluate_sme의 facts). E-5 ②: 선택 입력
    sme_status: str | None = None         # E-5 ②: certified(중소기업확인서 보유) | expected(중소기업 예정, 확인서 없음)
    # 중소기업확인서 유효기간 끝나는 날(선택). 기준이 해마다 바뀌어 확인서는 보통 다음 해 3월 31일까지다(사용자 결정 2026-12-03, 팀 검토 전)
    sme_cert_valid_until: date | str | None = None
    business_start_date: date | str | None = None  # A-2: 사업 개시일을 넣으면 업력을 기준일로 정확히 계산한다
    birth_date: date | str | None = None  # A-4·D-5: 대표자 생년월일을 넣으면 만 나이를 기준일로 계산한다
    # G-2(사용자 결정 2026-12-01, 팀 검토 전): 판정 가능한 속성 확대. None은 '모름', 빈 목록은 '해당 없음'
    business_types: list[str] | None = None  # 사업 형태(협동조합·소셜벤처기업 등). 하나라도 맞으면 충족
    industry_sectors: list[str] | None = None  # 명시된 산업 분야. 모호한 값은 UNKNOWN
    # 보유 인증·확인(벤처기업·이노비즈·기업부설연구소, 사회적기업·마을기업·자활기업과 그 예비 등). 사회적경제 기업은 결정 시트 1-2 ①
    certifications: list[str] | None = None
    employees: int | None = None              # 상시 근로자 수
    revenue_krw: float | None = None          # 최근 결산연도 매출액(원)
    individual_career_years: float | None = None
    support_history_complete: bool | None = None
    support_history: list[dict] | None = None
    selected_track: str | None = None         # v4 분리 검증용. 미선택은 트랙 조건 UNKNOWN
    scope_context: dict | None = None         # 대상 객체·적용 범위가 명시된 조건을 맞출 때만 제공
    verified_fact_hashes: frozenset[str] = frozenset()  # server-only, never API fact payload
    fact_contract: dict | None = None          # validated profile facts; consumed only by explicit bindings

    def types(self) -> set[str]:
        t = self.applicant_type
        return set() if t is None else ({t} if isinstance(t, str) else set(t))


def _as_date(x) -> date | None:
    if x is None or isinstance(x, date):
        return x
    try:
        return date.fromisoformat(str(x)[:10])
    except ValueError:
        return None


def anniversary(start: date, years: int) -> date:
    """start에서 years년 뒤 같은 날(2월 29일은 2월 28일)."""
    try:
        return start.replace(year=start.year + years)
    except ValueError:
        return start.replace(year=start.year + years, day=28)


def full_age(birth: date, ref: date) -> int:
    """만 나이."""
    return ref.year - birth.year - ((ref.month, ref.day) < (birth.month, birth.day))


def reference_dates(notice: dict | None, today: date | None = None) -> list[date]:
    """기준일 후보. 공고마다 기준일(공고일·마감일·신청일)이 달라 오늘(신청일)과 마감일을 함께 본다(B-2: 본문에 표현이 있을 때만 확정).
    마감일이 지났으면 마감일만 쓴다."""
    today = today or date.today()
    dl = _as_date((notice or {}).get("deadline"))
    if dl is None:
        return [today]
    return [dl] if dl < today else sorted({today, dl})


def _same(statuses: list[str]) -> str:
    """기준일마다 결과가 같을 때만 확정한다."""
    return statuses[0] if len(set(statuses)) == 1 else UNK


@dataclass
class CondResult:
    cond_id: str
    attribute: str
    status: str
    strength: str
    reason: str
    evidence: str = ""
    path: list[str] | None = None
    flags: list[str] = field(default_factory=list)


def parse_business_age_options(raw: str | None) -> dict | None:
    """'예비창업자,1년미만,...' -> {'pre_founder_allowed', 'max_years', 'all_options', 'options'}. 못 읽으면 None."""
    if not raw:
        return None
    opts = [t.strip() for t in raw.split(",") if t.strip()]
    if not opts or any(o not in BUSINESS_AGE_ALL for o in opts):
        return None
    years = [int(re.match(r"(\d+)", o).group(1)) for o in opts if o != "예비창업자"]
    return {"pre_founder_allowed": "예비창업자" in opts, "max_years": max(years) if years else None,
            "all_options": set(opts) == BUSINESS_AGE_ALL, "options": opts}


def parse_age_options(raw: str | None) -> list[tuple[int, int]] | None:
    if not raw:
        return None
    opts = [t.strip() for t in raw.split(",") if t.strip()]
    if not opts or any(o not in AGE_OPTION_RANGES for o in opts):
        return None
    return [AGE_OPTION_RANGES[o] for o in opts]


def parse_applicant_options(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    opts = [t.strip() for t in raw.split(",") if t.strip()]
    return opts if opts and all(o in APPLICANT_OPTIONS for o in opts) else None


H3_REASON = "입력한 지역이 공고의 지역보다 넓어 알 수 없음. 시·군·구까지 입력하면 확인할 수 있음"


def _base(cond: dict, attribute: str | None = None, **extra) -> dict:
    """CondResult 공통 필드."""
    return dict(cond_id=cond["cond_id"], attribute=attribute or cond["attribute"], strength=cond.get("strength", "soft"),
                evidence=cond.get("evidence", ""), **extra)


def region_match(region: str, targets: list[str], rg: RegionGraph) -> tuple[str, str | None]:
    """사용자 지역이 조건 지역 중 하나에 속하는지. (SAT, 맞은 지역) / (UNK, None: 사용자 지역이 더 상위, H3) / (UNSAT, None)."""
    anc = rg.ancestors(region)
    hit = next((t for t in targets if t in anc or t == "REGION:NATIONWIDE"), None)
    if hit:
        return SAT, hit
    if region not in rg.nodes or any(t not in rg.nodes for t in targets):
        return UNK, None
    if any(region in rg.ancestors(t) for t in targets):
        return UNK, None
    return UNSAT, None


def _business_age_by_date(start: date, mx: int, refs: list[date]) -> tuple[str, str]:
    """사업 개시일로 'mx년 미만'을 기준일마다 계산한다(A-2)."""
    if any(r < start for r in refs):
        return UNK, '사업 개시일이 기준일 이후라 업력을 확정할 수 없음'
    limit = anniversary(start, mx)
    st = _same([SAT if r < limit else UNSAT for r in refs])
    days = ", ".join(r.isoformat() for r in refs)
    if st == UNK:
        return UNK, f"사업 개시일 {start} 기준 {mx}년이 되는 날({limit})이 기준일 후보({days}) 사이에 있어 기준일을 알아야 함"
    return st, f"사업 개시일 {start}, {mx}년이 되는 날 {limit}, 기준일 {days}: " + ("미만" if st == SAT else "넘음")


def evaluate_condition(cond: dict, prof: Profile, rg: RegionGraph, opts: RuleOptions = DEFAULT_OPTIONS,
                       refs: list[date] | None = None) -> CondResult:
    refs = refs or reference_dates(None)
    a = cond["attribute"]
    base = _base(cond)
    v = cond["value"]
    if a == "region":
        target = v["concept_id"]
        flags = ["unreviewed_group"] if rg.is_unreviewed(target) else []
        if target == "REGION:NATIONWIDE":
            return CondResult(**base, status=SAT, reason="전국 대상", flags=flags)
        if prof.region is None:
            return CondResult(**base, status=UNK, reason="사업장 소재지 미입력", flags=flags)
        if prof.region not in rg.nodes or target not in rg.nodes:
            return CondResult(**base, status=UNK, reason="지역 코드를 현재 사전에서 확인할 수 없음", flags=flags)
        status, hit = region_match(prof.region, [target], rg)
        if status == SAT and flags and opts.a6_unreviewed_group == "unknown":
            return CondResult(**base, status=UNK, reason=f"{rg.name(target)}은(는) 구성 검수 전 묶음이라 확정하지 않음(A-6)", flags=flags)
        if status == SAT:
            hops = rg.ancestors(prof.region)[target]
            return CondResult(**base, status=SAT, reason=f"{rg.name(prof.region)} → {rg.name(target)} ({hops} hop)",
                              path=rg.path(prof.region, target), flags=flags)
        if status == UNK:
            return CondResult(**base, status=UNK, reason=H3_REASON, flags=flags)
        return CondResult(**base, status=UNSAT, reason=f"{rg.name(prof.region)} → {rg.name(target)} 경로 없음(속하지 않음)", flags=flags)
    if a == "business_age":
        o = v
        if prof.pre_founder is True:
            if o["pre_founder_allowed"]:
                return CondResult(**base, status=SAT, reason="예비창업자 허용")
            if opts.c1_pre_founder_not_in_options == "unknown":
                return CondResult(**base, status=UNK, reason="업력 옵션에 예비창업자가 없지만 사업자등록 전이라 업력을 판정하지 않음(C-1)")
            return CondResult(**base, status=UNSAT, reason="예비창업자 불가(업력 옵션에 예비창업자 없음)")
        if o["all_options"] and opts.c2_business_age_all_options == "satisfied":
            return CondResult(**base, status=SAT, reason="업력 옵션을 모두 골라 제한 없음으로 봄(C-2)", flags=["all_options"])
        start = _as_date(prof.business_start_date)
        age = prof.business_age_years
        if age is None and start is None:
            return CondResult(**base, status=UNK, reason="업력 미입력")
        mx = o["max_years"]
        if mx is None:
            return CondResult(**base, status=UNSAT, reason="예비창업자 전용")
        if start is not None:
            st, why = _business_age_by_date(start, mx, refs)
            if st == UNSAT and o["all_options"]:
                return CondResult(**base, status=UNK, reason=why + ". 옵션을 모두 나열해 해석이 모호함", flags=["all_options_ambiguous"])
            return CondResult(**base, status=st, reason=why)
        if age < mx - BOUNDARY_YEARS:
            return CondResult(**base, status=SAT, reason=f"업력 {age:g}년 < {mx}년미만")
        if age < mx + BOUNDARY_YEARS:
            return CondResult(**base, status=UNK, reason=f"업력 {age:g}년이 {mx}년 경계 근처이고 기준일을 알 수 없음")
        if o["all_options"]:
            return CondResult(**base, status=UNK, reason=f"옵션을 모두 나열했지만 최대 {mx}년미만이라 업력 {age:g}년의 해석이 모호함(전체 나열=제한 없음 규칙은 미검증)",
                              flags=["all_options_ambiguous"])
        return CondResult(**base, status=UNSAT, reason=f"업력 {age:g}년 ≥ {mx}년미만")
    if a == "business_registration":
        if v.get("registered") is not True:
            return CondResult(**base, status=UNK, reason="사업자등록 조건값을 확인할 수 없음")
        if prof.pre_founder is True:
            return CondResult(**base, status=UNSAT, reason="사업자등록 전 예비창업자로 기존 기업 요건 미충족")
        return CondResult(**base, status=UNK, reason="사업자등록 사실 미입력(사업 개시일만으로 추정하지 않음)")
    if a == "founder_age":
        birth = _as_date(prof.birth_date)
        if prof.founder_age is None and birth is None:
            return CondResult(**base, status=UNK, reason="대표자 연령 미입력")
        if sorted(map(tuple, v["ranges"])) == ALL_AGE_RANGES and opts.c3_age_all_options == "unknown":
            return CondResult(**base, status=UNK, reason="연령 옵션을 모두 골라 필터가 정보를 주지 않음(C-3)", flags=["all_options"])
        if birth is not None:  # A-4: 생년월일이 있으면 기준일마다 만 나이를 계산한다
            if any(r < birth for r in refs):
                return CondResult(**base, status=UNK, reason='생년월일이 기준일 이후라 연령을 확정할 수 없음')
            ages = [full_age(birth, r) for r in refs]
            st = _same([SAT if any(lo <= x < hi for lo, hi in v["ranges"]) else UNSAT for x in ages])
            shown = "~".join(str(x) for x in sorted(set(ages)))
            if st == UNK:
                return CondResult(**base, status=UNK, reason=f"기준일에 따라 만 {shown}세라 허용 구간 경계에 걸림")
            return CondResult(**base, status=st, reason=f"만 {shown}세(생년월일 기준) " + ("허용 구간" if st == SAT else "허용 구간 밖"))
        ok = any(lo <= prof.founder_age < hi for lo, hi in v["ranges"])
        return CondResult(**base, status=SAT if ok else UNSAT, reason=f"연령 {prof.founder_age}세 " + ("허용 구간" if ok else "허용 구간 밖"))
    if a == "applicant_type":
        types = prof.types()
        if not types:
            return CondResult(**base, status=UNK, reason="신청자 유형 미입력")
        if set(v["options"]) == APPLICANT_OPTIONS and opts.c4_applicant_all_options != "satisfied":
            if opts.c4_applicant_all_options == "unknown":
                return CondResult(**base, status=UNK, reason="신청 대상 옵션을 모두 골라 필터가 정보를 주지 않음(C-4)", flags=["all_options"])
            base["flags"] = ["all_options"]
        hit = [t for t in v["options"] if t in types]  # A-5 ②: 하나라도 맞으면 충족
        if hit:
            return CondResult(**base, status=SAT, reason=f"{', '.join(hit)} 허용")
        return CondResult(**base, status=UNSAT, reason=f"{', '.join(sorted(types))} 허용 목록에 없음")
    return CondResult(**base, status=UNK, reason=f"평가 규칙 없는 속성 {a}")


CMP = {"LT": lambda a, b: a < b, "LTE": lambda a, b: a <= b, "GT": lambda a, b: a > b, "GTE": lambda a, b: a >= b, "EQ": lambda a, b: a == b}
TYPE_IMPLIES = {"사회적협동조합": {"협동조합"}}  # 사회적협동조합은 협동조합기본법상 협동조합의 한 종류다
NUMERIC_ATTRS = {"employee_count": ("employees", "상시 근로자 수", "명"), "revenue": ("revenue_krw", "매출액", "원")}


def _cmp(op: str, x: float, v: dict) -> bool:
    if op == "BETWEEN":
        lo_ok = x >= v["lo"] if v.get("lo_inc", True) else x > v["lo"]
        hi_ok = x <= v["hi"] if v.get("hi_inc", True) else x < v["hi"]
        return lo_ok and hi_ok
    return CMP[op](x, v["value"])


def _shown(op: str, v: dict) -> str:
    return f"{v['lo']:g}~{v['hi']:g}" if op == "BETWEEN" else f"{op} {v['value']:g}"


def _declared(values: list[str] | None) -> set[str] | None:
    if values is None:
        return None
    out = {x.strip() for x in values if x and x.strip()}
    for x in list(out):
        out |= TYPE_IMPLIES.get(x, set())
    return out
INVERT = {SAT: UNSAT, UNSAT: SAT, UNK: UNK}


# H-1: 지역 조건 문구가 신청자(사업장·본사·주소)의 위치를 요구한다는 표지. 지역 이름만 있으면 지원 장소·행사지일 수 있어 쓰지 않는다
REGION_LOCATION_RE = re.compile(r"소재|관내|사업장|본사|본점|주사무소|주된 사무소|사무소|주소|거주|주민등록|사업자등록|입주")


def region_location_hard(cond: dict, opts: RuleOptions = DEFAULT_OPTIONS) -> bool:
    """검수 지역 조건이 신청자 위치를 말하면 hard(H-1). 검수자가 강도를 명시했으면 그 값을 따른다."""
    return (opts.h1_gold_region_location == "hard" and cond.get("attribute") == "region"
            and cond.get("strength_basis") != "REVIEWED_EXPLICIT" and bool(REGION_LOCATION_RE.search(cond.get("evidence") or "")))


def gold_strength(attribute: str, opts: RuleOptions = DEFAULT_OPTIONS) -> str:
    """명시 강도가 없는 검수 조건의 D-2 기본값(업력만 hard)."""
    return "hard" if opts.d2_gold_strength == "by_attribute" and attribute in STRUCTURED_HARD else "soft"


def _gold_years(a: str, v: dict, prof: Profile, refs: list[date]) -> tuple[str, str]:
    """검수 조건의 업력·연령 비교. 사업 개시일·생년월일이 있으면 기준일마다 계산한다(A-2·A-4)."""
    n, op = v.get("value"), v["op"]
    if a == "business_age":
        start = _as_date(prof.business_start_date)
        if start is not None and any(r < start for r in refs):
            return UNK, '사업 개시일이 기준일 이후라 업력을 확정할 수 없음'
        if start is not None and float(n).is_integer():
            limit = anniversary(start, int(n))
            rel = {"LT": lambda r: r < limit, "LTE": lambda r: r <= limit, "GT": lambda r: r > limit,
                   "GTE": lambda r: r >= limit, "EQ": lambda r: r == limit}[op]
            st = _same([SAT if rel(r) else UNSAT for r in refs])
            if st == UNK:
                return UNK, f"사업 개시일 {start} 기준 {n:g}년이 되는 날({limit})이 기준일 후보 사이에 있음"
            return st, f"사업 개시일 {start}, {n:g}년이 되는 날 {limit}: {op} " + ("충족" if st == SAT else "불충족")
        x = prof.business_age_years
        if x is None:
            return UNK, "업력 미입력"
        if abs(x - n) < BOUNDARY_YEARS:
            return UNK, f"업력 {x:g}년이 {n:g}년 경계 근처이고 기준일을 알 수 없음"
        ok = CMP[op](x, n)
        return (SAT if ok else UNSAT), f"{x:g} {op} {n:g}: " + ("충족" if ok else "불충족")
    birth = _as_date(prof.birth_date)
    if birth is not None and any(r < birth for r in refs):
        return UNK, '생년월일이 기준일 이후라 연령을 확정할 수 없음'
    xs = [full_age(birth, r) for r in refs] if birth is not None else ([prof.founder_age] if prof.founder_age is not None else [])
    if not xs:
        return UNK, "대표자 연령 미입력"
    st = _same([SAT if _cmp(op, x, v) else UNSAT for x in xs])
    shown = "~".join(str(x) for x in sorted(set(xs)))
    if st == UNK:
        return UNK, f"기준일에 따라 만 {shown}세라 {_shown(op, v)} 경계에 걸림"
    return st, f"{shown} {_shown(op, v)}: " + ("충족" if st == SAT else "불충족")


def evaluate_gold_condition(cond: dict, prof: Profile, rg: RegionGraph, opts: RuleOptions = DEFAULT_OPTIONS,
                            refs: list[date] | None = None, notice: dict | None = None,
                            profile_date: date | None = None) -> CondResult:
    """검수 정답에서 온 조건(`gold_bridge.to_condition`). 제외 조건(negate)은 '해당함'을 요건 불충족으로 뒤집는다."""
    refs = refs or reference_dates(None)
    a, v = cond["attribute"], cond["value"]
    # 자동 확인 조건(tools/auto_review.py, verification_method=AUTO)은 화면에 '자동 확인'으로 따로 보인다
    base = _base(cond, flags=["gold", "auto"] if cond.get("verification_method") == "AUTO" else ["gold"])
    base["strength"] = "hard" if region_location_hard(cond, opts) else gold_strength(a, opts)
    if cond.get("strength_basis") == "REVIEWED_EXPLICIT" and cond.get("strength") in ("hard", "soft"):
        base["strength"] = cond["strength"]
    status, reason, path = UNK, f"평가 규칙 없는 속성 {a}", None
    phase = cond.get("evaluation_phase") or "APPLICATION"
    late_phase = phase in {"SELECTION", "POST_SELECTION", "POST_MOVE_IN"} or cond.get("requirement_kind") == "FULFILLMENT_OBLIGATION" or cond.get("fulfillment_phase") in {"POST_SELECTION", "POST_MOVE_IN"}
    if phase == "UNKNOWN" or cond.get("requirement_kind") == "UNKNOWN":
        reason = "평가 단계 또는 조건 역할이 미확정이라 신청 자격으로 판정하지 않음"
        base["flags"] += ["evaluation_phase_unresolved"]
    elif late_phase:
        reason = "신청 이후 이행 조건은 신청 자격으로 평가하지 않음"
        base["flags"] += ["post_selection_guidance"]
    elif cond.get("requirement_kind") == "FUTURE_FEASIBILITY":
        reason = "미래 이행 가능성은 현재 상태로 평가하지 않음"
        base["flags"] += ["future_feasibility_unsupported"]
    elif cond.get("strength_basis") == "INVALID_REVIEW":
        reason = "Invalid reviewed condition strength"
        base["flags"] += ["invalid_reviewed_strength"]
    elif cond.get("profile_fact_binding") or cond.get("cond_id") in _reviewed_profile_binding_ids():
        status, reason, fact_flags = evaluate_profile_fact_binding(cond, prof, profile_date)
        reason = fact_reason_ko(status, reason)
        base["flags"] += fact_flags
    elif cond.get("track_id"):
        if prof.selected_track is None:
            reason = "트랙 미선택으로 트랙별 조건 적용 여부를 확인할 수 없음"
            base["flags"] += ["track_unselected"]
        elif prof.selected_track != cond["track_id"]:
            reason = "선택 트랙과 다른 트랙 조건은 적용하지 않음; 트리 관계 확인 필요"
            base["flags"] += ["track_scope_unresolved"]
        else:
            status, reason = UNK, "선택 트랙은 일치하지만 기존 평가 엔진에 트랙별 조건 매핑이 없음"
    elif ((cond.get("object_scope") or cond.get("applicability_scope"))
          and cond.get("attribute") != "business_registration"):
        scope = cond.get("applicability_scope")
        expected = {"object_scope": cond.get("object_scope"), "applicability_scope": scope}
        supplied = prof.scope_context or {}
        if all(supplied.get(k) == v for k, v in expected.items() if v is not None) and expected:
            status, reason = UNK, "적용 범위는 일치하지만 범위별 프로필 평가 규칙이 없음"
        else:
            reason = "대상 객체 또는 적용 범위가 프로필과 연결되지 않아 확인할 수 없음"
            base["flags"] += ["scope_unresolved"]
    elif cond.get("strength_basis") == "INVALID_REVIEW":
        reason = "조건 강도 검수 근거 오류: " + cond.get("strength_error", "확인 필요")
        base["flags"] += ["invalid_reviewed_strength"]
    elif v.get("unsupported"):
        pass
    elif a in ("business_age", "founder_age"):
        kind = cond.get('reference_date_type') or 'UNKNOWN'
        fixed = _as_date(cond.get('reference_date')) if kind == 'SPECIFIC_DATE' else _as_date((notice or {}).get({
            'PUBLICATION_DATE': 'published_at', 'APPLICATION_START': 'application_start', 'APPLICATION_END': 'deadline'
        }.get(kind, '__missing__')))
        if kind == 'APPLICATION_START' and fixed is None:
            fixed = _as_date((notice or {}).get('start'))
        if kind != 'UNKNOWN' and fixed is None:
            reason = '본문에 명시된 기준일을 확인하거나 계산할 수 없음'
        elif fixed is not None and fixed != (profile_date or date.today()) and (
            (a == 'business_age' and _as_date(prof.business_start_date) is None)
            or (a == 'founder_age' and _as_date(prof.birth_date) is None)
        ):
            reason = '다른 기준일의 업력·연령을 계산하려면 사업 개시일·생년월일이 필요함'
        elif a == "business_age" and prof.pre_founder is True:
            reason = "예비창업자의 업력 조건 해석은 신규창업 확장 기능에서 정함(D-4 보류)"
        else:
            status, reason = _gold_years(a, v, prof, [fixed] if fixed is not None else refs)
    elif a == "business_registration":
        if v.get("registered") is True:
            if prof.pre_founder is True:
                status, reason = UNSAT, "사업자등록 전 예비창업자로 기존 기업 요건 미충족"
            else:
                # A business start date is not evidence of the legally distinct
                # registration date. Keep the requirement unknown until an
                # explicit registration fact is available.
                reason = "사업자등록 사실 미입력(사업 개시일만으로 추정하지 않음)"
    elif a == "individual_career_years" and v.get("op") in {"LT", "LTE", "GT", "GTE", "EQ"}:
        years = prof.individual_career_years
        if years is None:
            reason = "개인 경력 연수 미입력"
        else:
            ok = _cmp(v["op"], float(years), v)
            status, reason = (SAT if ok else UNSAT), f"개인 경력 {years:g}년 " + ("충족" if ok else "불충족")
    elif a == "prior_support_history" and isinstance(v, dict):
        if prof.support_history_complete is not True or prof.support_history is None:
            reason = "지원 이력 조회 범위 미확인"
        elif type(profile_date) is not date:
            reason = "지원 이력 기준일 미확인"
        else:
            try:
                reference = profile_date
                lookback = int(v["lookback_years"])
                if lookback < 0 or type(v.get("lookback_years")) is bool:
                    raise ValueError
                start = date(reference.year - lookback, reference.month,
                              min(reference.day, monthrange(reference.year - lookback, reference.month)[1]))
                types = set(v["program_types"])
                events = set(v["event_types"])
                scope = v["recipient_scope"]
                normalized_rows = []
                for row in prof.support_history:
                    if (not isinstance(row, dict) or not isinstance(row.get("program_type"), str)
                            or row.get("recipient_scope") not in {"ENTERPRISE", "PERSON"}
                            or row.get("event_type") not in {"APPLIED", "AWARDED", "RECEIVED", "DECLINED", "WITHDRAWN"}
                            or _as_date(row.get("event_date")) is None):
                        raise ValueError
                    normalized_rows.append({**row, "event_date": _as_date(row["event_date"])})
                matched = any(
                    row.get("program_type") in types
                    and row.get("recipient_scope") == scope
                    and row.get("event_type") in events
                    and start <= row["event_date"] <= reference
                    for row in normalized_rows
                )
                status, reason = (SAT if matched else UNSAT), "기간·사업종류·수혜대상에 맞는 지원 이력 " + ("확인" if matched else "없음")
            except (KeyError, TypeError, ValueError):
                reason = "지원 이력 조건이 불완전함"
    elif a == "business_type" and v.get("labels"):
        status, reason, extra = _business_type(v["labels"], prof, opts, refs)
        base["flags"] = base["flags"] + extra
        if status == UNSAT:
            status, reason = _unknown_if_not_a_choice(v["labels"], prof.business_types, BUSINESS_TYPE_CHOICES | SME_FAMILY, status, reason)
    elif a == "industry" and v.get("labels"):
        status, reason = _industry(v["labels"], prof)
        if v.get("exclude"):
            status = INVERT[status]
            reason = "Industry outside the specified set: " + reason
    elif a == "applicant_origin" and v.get("options"):
        if prof.applicant_origin is None:
            reason = "신청 주체의 국내·외 구분 미입력"
        else:
            status = SAT if prof.applicant_origin in v["options"] else UNSAT
            reason = "신청 주체 구분 일치" if status == SAT else "신청 주체 구분 불일치"
    elif a == "market_entry_intent" and type(v.get("expected")) is bool:
        if prof.market_entry_intent is None:
            reason = "한국 내 창업·시장 진출 의향 미입력"
        else:
            status = SAT if prof.market_entry_intent is v["expected"] else UNSAT
            reason = "시장 진출 의향 일치" if status == SAT else "시장 진출 의향 불일치"
    elif a == "applicant_type" and v.get("options"):
        type_profile = prof
        # For a reviewed Gold applicant-type rule only, connect the existing
        # explicit pre-founder boolean to its equivalent applicant type. Keep
        # ordinary notice/search filtering on `Profile.types()` unchanged.
        if prof.pre_founder is True and "예비창업자" in v["options"] and "예비창업자" not in prof.types():
            type_profile = replace(prof, applicant_type=sorted(prof.types() | {"예비창업자"}))
        result = evaluate_condition({**cond, "negate": False}, type_profile, rg, opts, refs)
        status, reason = result.status, result.reason
        if status == UNSAT:
            status, reason = _unknown_if_not_a_choice(v["options"], type_profile.types(), APPLICANT_CHOICES, status, reason)
    elif a == "certification" and v.get("labels"):
        status, reason = _certification(v["labels"], prof)
        if status == UNSAT:
            status, reason = _unknown_if_not_a_choice(v["labels"], prof.certifications, CERTIFICATION_CHOICES, status, reason)
    elif a in NUMERIC_ATTRS:
        field, label, unit = NUMERIC_ATTRS[a]
        x = getattr(prof, field)
        if x is None:
            reason = f"{label} 미입력"
        else:
            ok = _cmp(v["op"], float(x), v)
            status, reason = (SAT if ok else UNSAT), f"{label} {x:,.0f}{unit} {_shown(v['op'], v)}: " + ("충족" if ok else "불충족")
    elif a == "region":
        choices = []
        for target in v['concept_ids']:
            if target == 'REGION:NATIONWIDE':
                choices.append((SAT, target, []))
                continue
            if target not in rg.nodes or prof.region not in rg.nodes:
                choices.append((UNK, None, []))
                continue
            state, hit = region_match(prof.region, [target], rg)
            flags = ['unreviewed_group'] if hit and rg.is_unreviewed(hit) else []
            if flags and opts.a6_unreviewed_group == 'unknown':
                state = UNK
            choices.append((state, hit, flags))
        if v['unresolved']:
            choices.append((UNK, None, []))
        status = combine('OR', [state for state, _, _ in choices])
        supporting = next((entry for entry in choices if entry[0] == status), None)
        hit = supporting[1] if supporting else None
        if supporting:
            base['flags'] += supporting[2]
        if status == SAT:
            reason = '전국 대상' if hit == 'REGION:NATIONWIDE' else f'{rg.name(prof.region)} → {rg.name(hit)}'
        elif status == UNSAT:
            reason = f"{rg.name(prof.region)}은(는) {', '.join(v['labels'])}에 속하지 않음"
        else:
            # 까닭마다 이용자가 할 일이 다르다. 한 문장으로 묶었더니 카드에서 알아듣기 어려웠다(2026-12-28)
            if prof.region is None:
                reason = '사업장 소재지 미입력'
            elif any(prof.region in rg.ancestors(t) for t in v['concept_ids'] if t in rg.nodes and t != prof.region):
                reason = H3_REASON
            else:
                reason = '공고에 적힌 지역을 자동으로 확정하지 못함. 공고 원문에서 지역 조건을 확인'
        if hit and prof.region in rg.nodes:
            path = rg.path(prof.region, hit)
        if v.get('exclude'):
            status, reason = INVERT[status], f"제외 지역({', '.join(v['labels'])}) 기준: " + reason
    if cond.get("negate"):
        status, reason = INVERT[status], "제외 조건: " + reason
    return CondResult(**base, status=status, reason=reason, path=path)


FACT_REASON = {SAT: "입력한 값이 이 조건에 해당함", UNSAT: "입력한 값이 이 조건에 해당하지 않음",
               UNK: "입력한 조건으로는 알 수 없어 직접 확인"}


def fact_reason_ko(status: str, reason: str) -> str:
    """사실 비교의 사유는 개발용 영어다. 사용자 화면에 그대로 나오던 것을 상태에 맞는 우리말로 바꾼다(2026-12-27). 자세한 까닭은 flags에 남는다."""
    return reason if re.search(r"[가-힣]", reason or "") else FACT_REASON[status]


def evaluate_profile_fact_binding(cond: dict, prof: Profile, profile_date: date | None) -> tuple[str, str, list[str]]:
    """Evaluate one server-allow-listed fact binding; never trust payload bindings."""
    flags = ["profile_fact_binding"]
    from .profile_fact_bindings import reviewed_binding_for_condition

    binding = reviewed_binding_for_condition(cond)
    if binding is None:
        return UNK, "No verified profile fact binding for this condition ID", flags + ["profile_fact_binding_unverified"]
    if binding.get("operator") not in {"EQ", "IN", "INDUSTRY_IN"} or "expected_value" not in binding:
        return UNK, "Unsupported profile fact comparison", flags + ["profile_fact_operator_unsupported"]
    if binding.get("reference_date_basis") != "PROFILE_DATE" or type(profile_date) is not date:
        return UNK, "Condition reference date is unavailable", flags + ["profile_fact_as_of_unknown"]

    fact_contract = prof.fact_contract or {}
    facts = fact_contract.get("facts") or []
    fact_id = binding.get("fact_id")
    notice_id = cond.get("notice_id")
    track_id = cond.get("track_id")
    required_track = binding.get("track_id")
    if required_track:
        if track_id != required_track:
            return UNK, "Condition track differs from the reviewed binding", flags + ["profile_fact_track_scope_mismatch"]
        if required_track not in (binding.get("allowed_track_ids") or []):
            return UNK, "Track is not in the notice-specific catalog", flags + ["profile_fact_track_unresolved"]
        selections = [x for x in fact_contract.get("track_selections") or [] if x.get("notice_id") == notice_id]
        if len(selections) != 1 or selections[0].get("state") != "PROVIDED":
            return UNK, "Notice-specific track selection is missing or conflicted", flags + ["profile_fact_track_unresolved"]
        if selections[0].get("track_id") != required_track:
            return UNK, "Selected track does not match this atomic condition", flags + ["profile_fact_track_mismatch"]
    elif track_id:
        return UNK, "Track-bound condition has no reviewed track binding", flags + ["profile_fact_track_unresolved"]

    from api.schemas.eligibility import resolve_profile_fact_record

    fact_types = binding.get("fact_object_types") or [binding["object_scope"]]
    candidates = []
    for object_type in fact_types:
        object_ids = {x.get("object_id") for x in facts if isinstance(x, dict)
                      and x.get("fact_id") == fact_id and x.get("object_type") == object_type
                      and x.get("object_id")}
        for object_id in sorted(object_ids):
            item = resolve_profile_fact_record(
                facts, fact_id=fact_id, notice_id=notice_id, track_id=track_id,
                object_type=object_type, object_id=object_id, as_of=profile_date,
            )
            if item is not None:
                candidates.append(item)
    if binding.get("positive_any_site_only"):
        from .fact_policy import validate_fact
        accepted_sources = set(binding.get("accepted_source_kinds") or [])
        for item in candidates:
            invalid = validate_fact(item, profile_date, accepted_sources=accepted_sources,
                                    verified_hashes=prof.verified_fact_hashes)
            if (not invalid and item.get("source_kind") in accepted_sources
                    and item.get("value") == binding.get("expected_value")):
                return SAT, f"A typed business site matches {binding.get('expected_value')}", flags + ["profile_fact_site_positive"]
        return UNK, "No verified matching site found; site inventory completeness is unknown", flags + ["profile_fact_site_inventory_unknown"]
    fact = candidates[0] if len(candidates) == 1 else None
    if len(candidates) > 1 and not binding.get("positive_any_site_only"):
        return UNK, "Multiple facts match the reviewed object scope", flags + ["profile_fact_multiple_objects"]
    if fact is None:
        return UNK, "No unique fact matches the notice, track, object, and reference date", flags + ["profile_fact_missing_or_ambiguous"]
    from .fact_policy import validate_fact
    invalid = validate_fact(fact, profile_date, accepted_sources=binding.get("accepted_source_kinds") or [],
                            verified_hashes=prof.verified_fact_hashes)
    if invalid:
        return UNK, invalid, flags + ["profile_fact_invalid_or_untrusted"]
    accepted_sources = set(binding.get("accepted_source_kinds") or [])
    source_kind = fact.get("source_kind")
    if not accepted_sources or source_kind not in accepted_sources:
        return UNK, "Fact source kind is not accepted by this condition binding", flags + ["profile_fact_source_unaccepted"]
    if binding.get("unit") is not None and fact.get("unit") != binding["unit"]:
        return UNK, "Fact unit does not match the condition", flags + ["profile_fact_unit_mismatch"]
    if binding.get("code_system") is not None and fact.get("code_system") != binding["code_system"]:
        return UNK, "Fact code system does not match the condition", flags + ["profile_fact_code_system_mismatch"]
    actual, expected = fact.get("value"), binding["expected_value"]
    if binding.get("operator") == "INDUSTRY_IN":
        if fact.get("code_system") != "KSIC":
            return UNK, "Industry code system is not KSIC", flags + ["profile_fact_code_system_mismatch"]
        status, reason = _reviewed_industry_exclusion(fact.get("value"), cond, binding, prof)
        return status, reason, flags + ["profile_fact_source_" + str(source_kind).lower()]
    if binding.get("operator") == "IN":
        if not isinstance(expected, list) or not expected or any(type(x) is not type(actual) for x in expected):
            return UNK, "Fact value type does not match the reviewed binding", flags + ["profile_fact_type_mismatch"]
        matched = actual in expected
    else:
        if type(actual) is not type(expected):
            return UNK, "Fact value type does not match the reviewed binding", flags + ["profile_fact_type_mismatch"]
        matched = actual == expected
    valid_from = _as_date(fact.get("valid_from")) if fact.get("valid_from") else None
    valid_until = _as_date(fact.get("valid_until")) if fact.get("valid_until") else None
    if fact.get("valid_from") and valid_from is None or fact.get("valid_until") and valid_until is None:
        return UNK, "Fact validity date is malformed", flags + ["profile_fact_validity_unknown"]
    if valid_from and valid_from > profile_date:
        return UNK, "Fact is not valid at the condition reference date", flags + ["profile_fact_not_yet_valid"]
    if valid_until and valid_until < profile_date:
        return UNK, "Fact validity ended before the condition reference date", flags + ["profile_fact_expired"]
    flags.extend(["profile_fact_source_" + str(source_kind).lower()])
    if source_kind == "APPLICANT_DECLARATION":
        flags.append("profile_fact_unverified_declaration")
    status = SAT if matched else UNSAT
    return status, f"{fact_id}={actual!r}; expected={expected!r}; as_of={profile_date.isoformat()}", flags


def _reviewed_industry_exclusion(actual, cond: dict, binding: dict, prof: Profile) -> tuple[str, str]:
    """Match a typed KSIC code against the reviewed source table conservatively."""
    if not isinstance(actual, str):
        return UNK, "Industry code is missing or malformed"
    code = actual.strip().upper()
    if code[:1].isalpha():
        if code[0] not in "ABCDEFGHIJKLMNOPQRSTU":
            return UNK, "Industry code has an unsupported KSIC section letter"
        code = code[1:]
    if not code.isdigit() or not 2 <= len(code) <= 5:
        return UNK, "Industry code is outside the supported KSIC shape"
    source_codes = cond.get("raw_value")
    if not isinstance(source_codes, list) or not source_codes:
        source_codes = []
    prefixes: set[str] = set()
    marked: set[str] = set()
    for raw in source_codes:
        if not isinstance(raw, str):
            continue
        token = raw.replace(" ", "").replace("～", "~")
        if token.endswith("中"):
            marked.add(token[:-1])
            continue
        if "~" in token:
            first, last = token.split("~", 1)
            if first.isdigit() and last.isdigit() and len(first) >= len(last):
                stem = first[:len(first) - len(last)]
                low, high = int(first), int(stem + last)
                if high >= low and high - low <= 20:
                    prefixes.update(str(n) for n in range(low, high + 1))
            continue
        if "," in token:
            parts = token.split(",")
            first = parts[0]
            if first.isdigit():
                prefixes.add(first)
                for suffix in parts[1:]:
                    if suffix.isdigit() and len(suffix) < len(first):
                        prefixes.add(first[:-len(suffix)] + suffix)
            continue
        if token.isdigit():
            prefixes.add(token)
    source_lines = (cond.get("source_evidence_quote") or "").splitlines()
    for line in source_lines:
        token = line.strip().replace(" ", "")
        if not token.endswith("中"):
            continue
        token = token[:-1]
        if re.fullmatch(r"\d{2,5}(?:,\d+)*", token):
            parts = token.split(",")
            first = parts[0]
            marked.add(first)
            for suffix in parts[1:]:
                if len(suffix) < len(first):
                    marked.add(first[:-len(suffix)] + suffix)
                elif suffix.isdigit():
                    marked.add(suffix)
    prefixes.difference_update(marked)
    # Explicit exceptions in the approved table take precedence over parent
    # exclusions. Conditional exceptions stay unknown without their predicates.
    if code in set(binding.get("industry_exception_codes") or []):
        return UNSAT, f"KSIC {code} is an explicit source-table exception"
    if code == "94":
        return (UNSAT, "KSIC 94 exception applies to a confirmed SME") if prof.sme_status == "certified" else (UNK, "KSIC 94 exception depends on confirmed SME status")
    if code == "86":
        declared = {str(x).strip().casefold() for x in (prof.certifications or [])}
        if declared & {"social enterprise", "social economy enterprise", "사회적기업", "사회적경제기업"}:
            return UNSAT, "KSIC 86 is excepted for an explicitly declared social economy enterprise"
        return UNK, "KSIC 86 exception depends on social economy enterprise status"
    if code in set(binding.get("industry_conditional_codes") or []):
        return UNK, f"KSIC {code} exception depends on additional reviewed business facts"
    if any(exception.startswith(code) for exception in (binding.get("industry_exception_codes") or [])):
        return UNK, f"KSIC {code} spans an explicit source-table exception"
    overlaps = {prefix for prefix in prefixes if code.startswith(prefix) or prefix.startswith(code)}
    if not overlaps and not any(code.startswith(marked_code) or marked_code.startswith(code) for marked_code in marked):
        return UNSAT, f"KSIC {code} does not overlap a listed excluded code"
    if code in marked:
        lines = source_lines
        details = set()
        for index, line in enumerate(lines[:-1]):
            compact = line.strip().replace(" ", "")
            if compact == code + "中":
                detail = next((x.strip() for x in lines[index + 1:] if x.strip()), "")
                if detail:
                    details.add(" ".join(detail.casefold().split()))
        supplied = {" ".join(str(x).casefold().split()) for x in (prof.industry_sectors or []) if isinstance(x, str)}
        if details and details & supplied:
            return SAT, f"KSIC {code} matches the named excluded subindustry"
        return UNK, f"KSIC {code} requires the exact subindustry named by the source"
    if any(marked_code.startswith(code) for marked_code in marked):
        return UNK, f"KSIC {code} is too broad to resolve a subindustry exclusion"
    if any(code.startswith(prefix) for prefix in prefixes):
        if code in {"68"}:
            return UNK, "KSIC 68 includes source-table exceptions requiring detail"
        return SAT, f"KSIC {code} falls within excluded code prefix {max((p for p in prefixes if code.startswith(p)), key=len)}"
    return UNK, f"KSIC {code} is broader than only part of the excluded code set"


def _reviewed_profile_binding_ids() -> set[str]:
    from .profile_fact_bindings import PROFILE_FACT_BINDINGS
    return set(PROFILE_FACT_BINDINGS)


SME_LABEL = "중소기업"
# G-3: 기업 규모 계층(자식 -> 부모). 법령 원문 근거만 둔다
SME_PARENT = {"소기업": SME_LABEL, "중기업": SME_LABEL, "소상공인": "소기업"}
SME_FAMILY = {SME_LABEL, *SME_PARENT}


def _unknown_if_not_a_choice(labels: list[str], entered, choices: set[str], status: str, reason: str) -> tuple[str, str]:
    """본문 표기("사업주", "우선지원대상기업" 등)가 입력 선택지에 없으면 불충족 대신 모름으로 둔다.

    사용자는 그 값을 고를 방법이 없어, 고르지 않은 것이 해당하지 않는다는 근거가 되지 못한다(2026-12-23 운영에서
    '사업주' 대상 공고가 일반기업에게 신청 불가로 나왔다). 선택지에 있는 표기만 있으면 불충족을 그대로 둔다.
    API로 선택지 밖의 값을 직접 넣은 프로필은 그 값을 아는 것으로 보고 예전처럼 비교한다."""
    from .concept_aliases import key, resolve
    known = {key(x) for x in choices} | ({resolve(x) for x in choices} - {None})

    def is_choice(x: str) -> bool:
        return key(x) in known or resolve(x) in known

    missing = [x for x in labels if not is_choice(x)]
    if not missing or not all(is_choice(x) for x in entered or []):
        return status, reason
    return UNK, f"공고의 '{', '.join(missing)}' 해당 여부는 입력으로 확인할 수 없음"


def _certification(labels: list[str], prof: Profile) -> tuple[str, str]:
    """G-2: 인증·확인 조건. 명시된 개념 별칭 또는 정확한 표기가 같을 때만 충족.

    사회적경제 기업(1-2 ①, 사용자 결정 2026-12-01, 팀 검토 전)은 이름이 같아야 충족이다(사회적기업 ⊂ 예비사회적기업이라 포함으로 보면 틀린다).
    예전에 사업 형태(business_types)로 저장한 사회적경제 기업도 인증으로 본다."""
    have = _declared(prof.certifications)
    old = {x.strip() for x in prof.business_types or [] if x and x.strip() in SOCIAL_ECONOMY}
    if have is None and not old:
        return UNK, f"보유 인증({', '.join(labels)}) 미입력"
    have = (have or set()) | old

    def same(h: str, x: str) -> bool:
        from .concept_aliases import key, resolve
        hc, xc = resolve(h), resolve(x)
        if hc and xc and hc.startswith('CERTIFICATION:') and xc.startswith('CERTIFICATION:'):
            return hc == xc
        return key(h) == key(x)
    hit = sorted({x for x in labels for h in have if h and same(h, x)})
    if hit:
        return SAT, f"인증 {', '.join(hit)} 보유(입력)"
    if prof.certifications is None:  # 사업 형태에 사회적경제 기업만 있고 인증은 입력하지 않았다
        return UNK, f"보유 인증({', '.join(labels)}) 미입력"
    return UNSAT, f"입력한 인증({', '.join(sorted(have)) or '해당 없음'})에 {', '.join(labels)} 없음"


def _certificate(prof: Profile, refs: list[date] | None) -> tuple[str, str, list[str]] | None:
    """중소기업확인서 보유를 기준일마다 본다. 유효기간을 안 넣었으면 예전처럼 충족.
    모든 기준일에 유효하면 충족, 모든 기준일 전에 끝났으면 None(확인서 없음 = 중소기업 예정과 같게 본다), 그 사이면 모름."""
    if prof.sme_status != "certified":
        return None
    until = _as_date(prof.sme_cert_valid_until)
    if until is None:
        return SAT, "중소기업확인서 보유(E-5)", ["sme_certificate"]
    refs = refs or reference_dates(None)
    days = ", ".join(r.isoformat() for r in refs)
    if all(until >= r for r in refs):
        return SAT, f"중소기업확인서 보유(유효기간 {until}까지, 기준일 {days})", ["sme_certificate"]
    if any(until >= r for r in refs):
        return UNK, f"중소기업확인서 유효기간({until})이 기준일 후보({days}) 사이에 끝남. 새 확인서를 받아야 할 수 있음", ["sme_cert_expiring"]
    return None


def _cert_expired(prof: Profile) -> bool:
    return prof.sme_status == "certified" and _as_date(prof.sme_cert_valid_until) is not None


_INDUSTRY_ALIASES = {
    "IT": {"it", "정보통신", "정보통신업", "정보통신 it"},
    "BT": {"bt", "생명공학", "생명공학 bt"},
    "KNOWLEDGE_BASED": {"지식기반", "지식기반산업", "knowledge-based"},
    "OTHER": {"other", "기타", "그 외"},
}


_INDUSTRY_ALIASES.update({
    "MANUFACTURING": {"manufacturing", "\uc81c\uc870\uc5c5"},
    "CONSTRUCTION": {"construction", "\uac74\uc124\uc5c5"},
    "TRANSPORT": {"transport", "transportation", "\uc6b4\uc1a1\uc5c5"},
    "MINING": {"mining", "\uad11\uc5c5"},
})


def industry_labels_supported(labels: list[str]) -> bool:
    """Return whether every reviewed sector label has a deterministic alias."""
    if not labels:
        return False
    aliases = {alias for values in _INDUSTRY_ALIASES.values() for alias in values}
    normalized = {" ".join(str(value).casefold().split()) for value in labels if isinstance(value, str)}
    return len(normalized) == len(labels) and normalized <= aliases


def _industry(labels: list[str], prof: Profile) -> tuple[str, str]:
    """Compare only explicit, recognized sector labels; never infer from company type."""
    if prof.industry_sectors is None:
        return UNK, "산업 분야 미입력"

    def canonical(value: str) -> str | None:
        normalized = " ".join(value.casefold().split())
        return next((key for key, aliases in _INDUSTRY_ALIASES.items() if normalized in aliases), None)

    expected = {canonical(value) for value in labels}
    supplied = {canonical(value) for value in prof.industry_sectors}
    if None in expected or None in supplied:
        return UNK, "산업 분야가 지원 어휘로 확인되지 않음"
    hit = expected & supplied
    return (SAT, f"산업 분야 일치: {', '.join(sorted(hit))}") if hit else (
        UNSAT, f"입력 산업 분야({', '.join(sorted(supplied)) or '해당 없음'})가 요구 분야에 없음")


def _business_type(labels: list[str], prof: Profile, opts: RuleOptions = DEFAULT_OPTIONS,
                   refs: list[date] | None = None) -> tuple[str, str, list[str]]:
    """기업 유형 조건. 법령 판정 기준(rule_json)이 있는 중소기업만 판정하고 나머지 유형은 UNKNOWN이다.
    여러 유형 중 하나(IN)면 중소기업 충족일 때만 충족이고, 불충족이어도 다른 유형을 몰라 UNKNOWN이다.

    E-5 ②: 중소기업확인서 보유가 먼저다. 기준(별표)은 해마다 바뀔 수 있어 확인서를 우선하고, 상세 입력은 확인서가 없을 때만 쓴다.
    '중소기업 예정'(확인서 없음)은 상세 입력이 없으면 확인 필요다."""
    if opts.g3_sme_hierarchy == "on":
        return _business_type_hier(labels, prof, opts, refs)
    declared = _declared(prof.business_types)
    others = [x for x in labels if x != SME_LABEL]
    hit = sorted(set(others) & declared) if declared is not None else []
    if hit:  # G-2: 사용자가 입력한 사업 형태
        return SAT, f"기업 유형 {', '.join(hit)} 해당(입력)", ["business_type_input"]
    others_unsat = bool(others) and declared is not None  # 사업 형태를 입력했고(해당 없음 포함) 목록 유형이 없다
    if SME_LABEL not in labels:
        if others_unsat:
            return UNSAT, f"입력한 기업 유형({', '.join(sorted(declared)) or '해당 없음'})이 {', '.join(labels)}에 없음", ["business_type_input"]
        return UNK, f"기업 유형({', '.join(labels)}) 미입력", []
    cert = _certificate(prof, refs)
    if cert is not None:
        return cert
    from .definition_rules import evaluate_sme, load_rule
    rule = load_rule()
    expired = _cert_expired(prof)  # 유효기간이 모든 기준일 전에 끝난 확인서는 '중소기업 예정'과 같게 본다
    expected = ["sme_cert_expired"] if expired else (["sme_expected"] if prof.sme_status == "expected" else [])
    if rule is None:
        return UNK, "중소기업 판정 기준 파일을 확인할 수 없음", expected
    if not prof.sme_facts:
        if expired:
            return UNK, f"중소기업확인서 유효기간({_as_date(prof.sme_cert_valid_until)})이 지남. 신청 전에 새 확인서를 받아야 함", expected
        if expected:
            return UNK, "중소기업 예정(확인서 없음). 신청 전에 중소기업확인서를 받아야 함", expected
        return UNK, "중소기업확인서 보유 여부나 판정 입력(업종·매출·자산 등) 없음", []
    r = evaluate_sme(rule, prof.sme_facts, sales_margin=0.05 if opts.e2_sales_margin == "unknown_5pct" else 0.0)
    detail = "; ".join(f"{s['id']} {s['status']}" for s in r["steps"])
    flags = (["draft_rule"] if rule.get("status") == "draft" else []) + expected
    if r["status"] == UNSAT and others and not others_unsat:
        return UNK, f"중소기업 아님({detail}). 다른 유형({', '.join(others)})은 입력 없음", flags
    return r["status"], f"중소기업 판정 {r['status']} ({r['rule_id']}: {detail})", flags


def _sme_state(prof: Profile, opts: RuleOptions, refs: list[date] | None = None) -> tuple[str, str, list[str]]:
    """중소기업 여부만 판정한다(확인서 → 상세 입력 순, _business_type과 같은 규칙)."""
    cert = _certificate(prof, refs)
    if cert is not None:
        return cert
    from .definition_rules import evaluate_sme, load_rule
    rule = load_rule()
    expired = _cert_expired(prof)  # 유효기간이 모든 기준일 전에 끝난 확인서는 '중소기업 예정'과 같게 본다
    expected = ["sme_cert_expired"] if expired else (["sme_expected"] if prof.sme_status == "expected" else [])
    if rule is None:
        return UNK, "중소기업 판정 기준 파일을 확인할 수 없음", expected
    if not prof.sme_facts:
        if expired:
            return UNK, f"중소기업확인서 유효기간({_as_date(prof.sme_cert_valid_until)})이 지남. 신청 전에 새 확인서를 받아야 함", expected
        if expected:
            return UNK, "중소기업 예정(확인서 없음). 신청 전에 중소기업확인서를 받아야 함", expected
        return UNK, "중소기업확인서 보유 여부나 판정 입력(업종·매출·자산 등) 없음", []
    r = evaluate_sme(rule, prof.sme_facts, sales_margin=0.05 if opts.e2_sales_margin == "unknown_5pct" else 0.0)
    detail = "; ".join(f"{s['id']} {s['status']}" for s in r["steps"])
    return r["status"], f"중소기업 판정 {r['status']} ({r['rule_id']}: {detail})", (["draft_rule"] if rule.get("status") == "draft" else []) + expected


def _business_type_hier(labels: list[str], prof: Profile, opts: RuleOptions,
                        refs: list[date] | None = None) -> tuple[str, str, list[str]]:
    """G-3: 기업 규모 계층을 쓰는 기업 유형 판정. 유형마다 3값을 내고 IN(하나라도)으로 합친다.

    - '중기업'과 '소기업'이 함께 나열되면(중ㆍ소기업) 중소기업 하나로 본다(둘을 합치면 중소기업 전체, 중소기업기본법 제2조②).
    - 상세 입력(업종·매출·자산 등)으로 중소기업이 아니라고 판정되면 하위 유형(소기업·중기업·소상공인) 조건도 불충족이다.
    - 사용자가 고른 사업 형태로는 계층을 추론하지 않는다(소상공인 선택 → 중소기업 충족, 중견기업 선택 → 불충족은 하지 않음).
      고른 유형이 조건 유형과 같을 때 충족, 선택지에 있는데 안 골랐을 때 불충족인 것은 예전과 같다.
    - 중소기업인 것만 알면 하위 유형은 모름. 선택지에 없는 소기업·중기업은 입력으로 거르지 않는다.
    """
    labels = list(dict.fromkeys(labels))
    if {"중기업", "소기업"} <= set(labels):
        labels = [SME_LABEL] + [x for x in labels if x not in ("중기업", "소기업", SME_LABEL)]
    declared = _declared(prof.business_types)
    sme = _sme_state(prof, opts, refs) if any(x in SME_FAMILY for x in labels) else None
    results: list[tuple[str, str, list[str]]] = []
    for x in labels:
        if declared is not None and x in declared:
            results.append((SAT, f"기업 유형 {x} 해당(입력)", ["business_type_input"]))
        elif x in SME_FAMILY and sme and sme[0] == UNSAT:
            results.append((UNSAT, f"기업 유형 {x}: 중소기업 아님({sme[1]})", sme[2]))
        elif x == SME_LABEL:
            results.append(sme)
        elif x in ("소기업", "중기업"):
            results.append((UNK, f"기업 유형 {x}: 소기업·중기업 구분 입력 없음", []))
        elif declared is not None:
            results.append((UNSAT, f"입력한 기업 유형({', '.join(sorted(declared)) or '해당 없음'})에 {x} 없음", ["business_type_input"]))
        else:
            results.append((UNK, f"기업 유형({x}) 미입력", []))
    flags = sorted({f for r in results for f in r[2]})
    hit = [r for r in results if r[0] == SAT]
    if hit:
        return SAT, "; ".join(r[1] for r in hit), flags
    if results and all(r[0] == UNSAT for r in results):
        return UNSAT, "; ".join(r[1] for r in results), flags
    return UNK, "; ".join(r[1] for r in results if r[0] != UNSAT) or "기업 유형 모름", flags


def evaluate_tree(node: dict, by_id: dict[str, str]) -> str:
    """정답 논리 트리(AND/OR/NOT/UNRESOLVED)를 3값으로 계산한다. UNRESOLVED는 판정하지 않는다."""
    if node["node_type"] == "CONDITION_REF":
        return by_id.get(node["condition_id"], UNK)
    kids = [evaluate_tree(c, by_id) for c in node["children"]]
    if node["operator"] == "NOT":
        return INVERT[kids[0]]
    return combine(node["operator"], kids)


def combine(logic: str, statuses: list[str]) -> str:
    """조건 결과(3값)를 요건 논리로 합친다. 모르는 값은 결과를 확정하지 못할 때만 UNKNOWN으로 남는다."""
    if not statuses:
        return UNK
    if logic == "AND":
        return UNSAT if UNSAT in statuses else (SAT if all(s == SAT for s in statuses) else UNK)
    if logic == "OR":
        return SAT if SAT in statuses else (UNSAT if all(s == UNSAT for s in statuses) else UNK)
    return UNK  # 규칙 없는 논리는 판정하지 않는다


def _evaluate_in_group(cond: dict, logic: str, prof: Profile, rg: RegionGraph, opts: RuleOptions = DEFAULT_OPTIONS,
                       refs: list[date] | None = None) -> CondResult:
    """요건 안의 조건 하나. OR 요건(R2)에서는 업력과 예비창업자를 각각 따로 본다."""
    if cond.get("pre_founder"):
        base = _base(cond, attribute="applicant_type")
        if prof.pre_founder is True:
            return CondResult(**base, status=SAT, reason="예비창업자")
        if prof.pre_founder is False:
            return CondResult(**base, status=UNSAT, reason="예비창업자 아님")
        if prof.business_age_years is not None or prof.business_start_date is not None:  # 업력을 입력했으면 이미 사업자가 있다
            if opts.a3_pre_founder_missing_with_age == "unknown":
                return CondResult(**base, status=UNK, reason="예비창업자 여부 미입력(A-3)")
            return CondResult(**base, status=UNSAT, reason="업력 입력(사업자 있음)")
        return CondResult(**base, status=UNK, reason="예비창업자 여부 미입력")
    if logic == "OR" and cond["attribute"] == "business_age":
        if prof.pre_founder is True:  # 예비창업자 허용은 같은 요건의 예비창업자 조건이 맡는다
            return CondResult(**_base(cond), status=UNSAT, reason="예비창업자라 업력 조건 대상 아님(같은 요건의 예비창업자 조건으로 판단)")
    return evaluate_condition(cond, prof, rg, opts, refs)


def body_attributes(notice: dict) -> set[str]:
    """검수된 본문 조건이 다루는 속성. 판정 규칙이 있는 조건만 센다(값을 못 읽은 조건은 구조화 필드를 대신하지 못한다)."""
    return {c["attribute"] for g in notice.get("gold_requirements", []) for c in g["conditions"] if not c["value"].get("unsupported")}


def _scope_signature(cond: dict) -> tuple | None:
    scope = cond.get("applicability_scope")
    if scope is None and cond.get("object_scope") is None and cond.get("track_id") is None:
        return None  # Attribute-only similarity is not evidence of equal application scope.
    if isinstance(scope, dict):
        scope = tuple(sorted((str(k), repr(v)) for k, v in scope.items()))
    return (cond.get("attribute"), cond.get("object_scope"), cond.get("track_id"),
            cond.get("evaluation_phase") or "APPLICATION", cond.get("fulfillment_phase"),
            cond.get("requirement_kind"), cond.get("reference_date_type"), cond.get("reference_date"),
            cond.get("condition_type"), cond.get("condition_role"), scope)


def _mandatory_and_tree(node: dict) -> bool:
    """Body priority is safe only for a connected atom or explicitly reviewed AND-only tree."""
    if not isinstance(node, dict):
        return False
    if node.get("node_type") == "CONDITION_REF":
        return isinstance(node.get("condition_id"), str) and bool(node["condition_id"])
    if node.get("node_type") != "LOGICAL_GROUP" or node.get("operator") != "AND":
        return False
    children = node.get("children")
    return isinstance(children, list) and len(children) >= 2 and all(_mandatory_and_tree(x) for x in children)


def _body_priority_conditions(notice: dict) -> list[dict]:
    """Return only verified, evidenced, explicitly mandatory, scoped body atoms."""
    review = notice.get("gold_review") or {}
    if not review.get("eligibility_gate", False):
        return []
    eligible = []
    for group_row in notice.get("gold_requirements", []):
        if group_row.get("logic_basis") != "explicit" or not _mandatory_and_tree(group_row.get("logic_tree")):
            continue
        refs = set(_refs_for_evaluator(group_row["logic_tree"]))
        for cond in group_row.get("conditions", []):
            if (cond.get("cond_id") in refs and cond.get("review_status") == "VERIFIED"
                    and cond.get("condition_type") in {"ELIGIBILITY", "EXCLUSION"}
                    and cond.get("condition_role") in {"REQUIRED", "EXCLUSION"}
                    and cond.get("source_field") and cond.get("evidence")
                    and not cond.get("value", {}).get("unsupported") and _scope_signature(cond) is not None):
                eligible.append(cond)
    return eligible


def _refs_for_evaluator(node: dict) -> list[str]:
    if not isinstance(node, dict):
        return []
    if node.get("node_type") == "CONDITION_REF":
        return [node["condition_id"]] if isinstance(node.get("condition_id"), str) else []
    return [cid for child in node.get("children", []) for cid in _refs_for_evaluator(child)]


def _logic_tree_supported(node: dict) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("node_type") == "CONDITION_REF":
        return isinstance(node.get("condition_id"), str) and bool(node["condition_id"])
    if node.get("node_type") != "LOGICAL_GROUP":
        return False
    op, children = node.get("operator"), node.get("children")
    if not isinstance(children, list) or not children:
        return False
    if op in {"AND", "OR"} and len(children) < 2:
        return False
    if op == "NOT" and len(children) != 1:
        return False
    if op not in {"AND", "OR", "NOT", "UNRESOLVED"}:
        return False
    return all(_logic_tree_supported(child) for child in children)


def apply_condition_options(notice: dict, opts: RuleOptions) -> list[dict]:
    """조건 목록 단계에서 적용하는 선택지(C-2 drop, C-6 drop, A-1 hard, 본문 우선). 바꿀 것이 없으면 원래 목록을 그대로 돌려준다.

    본문 우선(A-1 결정 메모, C-3 ③, C-6 ③): K-Startup API 조건 필드와 본문이 다를 수 있어, 검수된 본문 조건이 있는 속성은 구조화 조건을 쓰지 않는다.
    """
    conds = notice.get("conditions", [])
    body = {_scope_signature(c) for c in _body_priority_conditions(notice)} if opts.body_priority == "on" else set()
    src = notice.get("source")
    age_soft = (src == "KSTARTUP" and notice.get("text_requirements", "unparsed") != "reviewed"
                and (opts.g1_kstartup_age_unreviewed == "soft" or (opts.g1_kstartup_age_unreviewed == "conditional" and bool(notice.get("age_mismatch")))))
    if (opts.c2_business_age_all_options != "drop" and opts.c6_bizinfo_org_region == "soft" and opts.a1_kstartup_region == "soft"
            and not body and not age_soft):
        return conds
    out = []
    for c in conds:
        a = c["attribute"]
        if _scope_signature(c) in body:
            continue
        if a == "business_age" and c["value"].get("all_options") and opts.c2_business_age_all_options == "drop":
            continue
        if a == "region" and src == "BIZINFO" and opts.c6_bizinfo_org_region == "drop":
            continue
        if a == "region" and src == "KSTARTUP" and opts.a1_kstartup_region == "hard":
            c = {**c, "strength": "hard"}
        if a == "business_age" and age_soft:  # G-1: 본문이 업력을 확인해 주기 전까지 API 업력 불충족은 '확인 필요'
            c = {**c, "strength": "soft"}
        out.append(c)
    return out


def _tally(req_id: str, status: str, rs: list[CondResult], hard_fail: list, soft_fail: list, unknown: list,
           hard_status: str | None = None) -> None:
    """요건 단위로 합친 결과를 사유 목록에 넣는다. 요건 안에 hard 조건이 있으면 hard 불충족이다."""
    if status == UNSAT:
        proven_hard = hard_status == UNSAT if hard_status is not None else any(r.strength == "hard" for r in rs)
        (hard_fail if proven_hard else soft_fail).append(req_id)
    elif status == UNK:
        unknown.append(req_id)


def evaluate_notice(notice: dict, prof: Profile, rg: RegionGraph, opts: RuleOptions = DEFAULT_OPTIONS, today: date | None = None) -> dict:
    """공고 판정. 구조화 조건만 평가하며 본문 요건이 없으면 ELIGIBLE을 만들지 않는다.

    요건마다 조건 결과를 `logic`으로 합친다. AND 요건은 조건별 강도(hard/soft)를 그대로 보고, OR 요건은 합친 결과를 요건 강도로 본다
    (요건 안 조건의 강도는 같다). OR 요건이 충족되면 그 안의 불충족 조건은 사유가 되지 않는다.
    """
    results, requirements = [], []
    hard_fail, soft_fail, unknown = [], [], []
    refs = reference_dates(notice, today)
    kept = apply_condition_options(notice, opts)
    kept_ids = {c["cond_id"] for c in kept}
    body_scope_signatures = {_scope_signature(c) for c in _body_priority_conditions(notice)}
    overridden = [c["cond_id"] for c in notice.get("conditions", []) if c["cond_id"] not in kept_ids and _scope_signature(c) in body_scope_signatures
                  and opts.body_priority == "on"]
    # 같은 조건 ID가 한 번만 나오면 ID로 충분하다. 여러 번 나올 때만 내용까지 견줘 다른 문맥인지 본다
    id_counts = Counter(c["cond_id"] for g in notice.get("gold_requirements", []) for c in g["conditions"])

    def gold_key(c: dict) -> tuple:
        cid = c["cond_id"]
        return (cid,) if id_counts[cid] == 1 else (cid, repr(sorted(c.items(), key=lambda x: x[0])))

    gold_cache: dict[tuple, CondResult] = {}
    gold_result_index: dict[tuple, int] = {}
    result_occurrences: dict[str, list[str]] = {}
    post_selection_info: list[dict] = []
    for req_id, logic, basis, conds in requirement_groups(notice["notice_id"], kept):
        rs = [_evaluate_in_group(c, logic, prof, rg, opts, refs) for c in conds]
        results += rs
        status = combine(logic, [r.status for r in rs])
        requirements.append({"req_id": req_id, "logic": logic, "logic_basis": basis, "status": status, "cond_ids": [r.cond_id for r in rs]})
        if logic == "AND":
            hard_fail += [r for r in rs if r.strength == "hard" and r.status == UNSAT]
            soft_fail += [r for r in rs if r.strength != "hard" and r.status == UNSAT]
            unknown += [r for r in rs if r.status == UNK]
        else:
            _tally(req_id, status, rs, hard_fail, soft_fail, unknown)
    for g in notice.get("gold_requirements", []):  # 사람이 검수한 본문 요건(gold_bridge). 요건 단위로 합친다
        phase_late = [((c.get("evaluation_phase") or "APPLICATION") in {"SELECTION", "POST_SELECTION", "POST_MOVE_IN"}
                       or c.get("requirement_kind") == "FULFILLMENT_OBLIGATION"
                       or c.get("fulfillment_phase") in {"POST_SELECTION", "POST_MOVE_IN"}) for c in g["conditions"]]
        rs = []
        result_keys = []
        for c, late in zip(g["conditions"], phase_late, strict=True):
            key = gold_key(c)
            if key not in gold_cache:
                gold_cache[key] = evaluate_gold_condition(c, prof, rg, opts, refs, notice, today)
            rs.append(gold_cache[key])
            result_keys.append(key)
            result_occurrences.setdefault(c["cond_id"], []).append(g["req_id"])
            if late:
                item = {"condition_id": c["cond_id"], "requirement_id": g["req_id"], "phase": c.get("evaluation_phase") or c.get("fulfillment_phase"), "evidence": c.get("evidence", "")}
                if item not in post_selection_info:
                    post_selection_info.append(item)
        context_keys_by_id: dict[str, set[tuple]] = {}
        for key in result_keys:
            context_keys_by_id.setdefault(key[0], set()).add(key)
        context_conflicts = {cid for cid, keys in context_keys_by_id.items() if len(keys) > 1}
        if context_conflicts:
            rs = [replace(r, status=UNK, reason="같은 조건 ID가 서로 다른 적용 문맥을 가리킴", flags=[*r.flags, "condition_context_conflict"])
                  if r.cond_id in context_conflicts else r for r in rs]
            for i, key in enumerate(result_keys):
                if rs[i].cond_id in context_conflicts:
                    gold_cache[key] = rs[i]
        # The returned condition list must contain the same fail-closed result as this requirement.
        for i, (r, late, key) in enumerate(zip(rs, phase_late, result_keys, strict=True)):
            if late:
                continue
            if key in gold_result_index:
                results[gold_result_index[key]] = r
            else:
                gold_result_index[key] = len(results)
                results.append(r)
        invalid_logic = not _logic_tree_supported(g.get("logic_tree"))
        status = UNK if invalid_logic else evaluate_tree(g["logic_tree"], {r.cond_id: r.status for r in rs})
        mixed_phase = any(phase_late) and not all(phase_late)
        if mixed_phase:
            status = UNK
        assumed_relation = g.get("logic_basis") in {"assumed", "unresolved"}
        if assumed_relation:
            status = UNK
        requirements.append({"req_id": g["req_id"], "logic": g["logic_tree"].get("operator", "ATOM"), "logic_basis": g["logic_basis"],
                             "status": status, "cond_ids": [r.cond_id for r in rs], "source": "gold",
                             "context_conflicts": sorted(context_conflicts), "invalid_logic": invalid_logic})
        # soft 조건의 실패를 같은 트리의 hard 조건 탓으로 승격하지 않는다.
        hard_status = evaluate_tree(g["logic_tree"], {r.cond_id: r.status if r.strength == "hard" and not phase_late[i] else UNK for i, r in enumerate(rs)}) if not invalid_logic else UNK
        independent_hard_failures = [c["cond_id"] for c, r, late in zip(g["conditions"], rs, phase_late, strict=True)
                                     if c.get("independently_required") is True and r.strength == "hard" and r.status == UNSAT and not late]
        if all(phase_late):
            continue  # 신청 판정에서 완전히 분리; 별도 안내 정보로 반환한다.
        if independent_hard_failures:
            hard_fail.append(g["req_id"])
            unknown.append(g["req_id"])
        elif assumed_relation or mixed_phase or invalid_logic:
            unknown.append(g["req_id"])
        else:
            _tally(g["req_id"], status, rs, hard_fail, soft_fail, unknown, hard_status)
    varies = bool(hard_fail and notice.get("scope_varies") and opts.f1_scope_varies == "needs_check")
    if hard_fail and not varies:
        structured, verdict = "FAIL", NOT_ELIGIBLE
    elif varies:
        structured, verdict = "FAIL", NEEDS_CHECK  # 구조화 값이 세부 사업을 합친 값일 수 있다 → 빼지 않고 확인 필요
    elif soft_fail or unknown:
        structured, verdict = "UNKNOWN", NEEDS_CHECK
    else:
        structured, verdict = "PASS", NEEDS_CHECK
    reasons = []
    if varies:
        reasons.append("SCOPE_VARIES")
    if notice.get("review_stale"):
        reasons.append("REVIEW_STALE")  # 검수 뒤 공고 문구가 바뀌어 검수 조건을 쓰지 않았다
    if notice.get("text_requirements", "unparsed") != "reviewed":
        reasons.append("REQ_UNPARSED")  # 본문·첨부 요건 미추출/미검수 → ELIGIBLE 금지
    review = notice.get("gold_review") or {}
    if not notice.get("gold_requirements") and (
            "gold_requirements" in notice or not notice.get("conditions")):
        reasons.append("GOLD_REQUIREMENTS_EMPTY")
    if "gold_review" in notice and not review.get("eligibility_gate", False):
        reasons.append("GOLD_COMPLETENESS_UNCONFIRMED")
    if review.get("logic_problems"):
        reasons.append("GOLD_LOGIC_INVALID")
    if review.get("unconverted_condition_ids"):
        reasons.append("UNCONVERTED_REQUIRED_CONDITIONS")
    if soft_fail:
        reasons.append("SOFT_CONDITION_UNSATISFIED")
    if unknown:
        reasons.append("UNKNOWN_CONDITION")
    if verdict == NEEDS_CHECK and not reasons:
        verdict = ELIGIBLE
    return {"notice_id": notice["notice_id"], "verdict": verdict, "structured": structured, "reasons": reasons,
            "conditions": results, "n_conditions": len(results), "requirements": requirements,
            "overridden_by_body": overridden, "condition_occurrences": result_occurrences,
            "post_selection_guidance": post_selection_info,
            "reference_dates": [r.isoformat() for r in refs]}


# 확인 필요 세분(사용자 결정 2026-12-17, 팀 검토 전): '기본 조건 충족 · 개별 조건 확인' / '기본 조건 확인 필요'.
# 판정(verdict)은 바꾸지 않고 표시만 나눈다. 기본 조건 충족 = 미충족 조건이 없고, 모르는 조건은 모두 판정 규칙이 없는
# 공고별 개별 조건이며, 충족한 조건이 하나 이상이다. 본문 미검수·사용자 정보 없음·지역 애매 등은 '기본 조건 확인 필요'로 남는다.
UNSUPPORTED_REASON_PREFIX = "평가 규칙 없는 속성"
BASIC_MET_REASONS = {"UNKNOWN_CONDITION"}


def _is_individual(c: CondResult) -> bool:
    return c.status == UNK and c.reason.startswith(UNSUPPORTED_REASON_PREFIX)


def basic_conditions_met(result: dict) -> bool:
    if result.get("verdict") != NEEDS_CHECK or not set(result.get("reasons") or []) <= BASIC_MET_REASONS:
        return False
    # 확인할 기본 조건이 하나도 없고 개별 조건만 있는 공고도 '기본 조건 충족'(누구나 통과, 2026-12-17 사용자 결정·팀 검토 전)
    by_id = {c.cond_id: c for c in result.get("conditions") or []}
    satisfied = False
    for req in result.get("requirements") or []:
        if req["status"] == SAT:
            satisfied = True
            continue
        for cid in req["cond_ids"]:
            c = by_id.get(cid)
            if c is None:
                continue
            if c.status == UNSAT or (c.status == UNK and not _is_individual(c)):
                return False
            satisfied = satisfied or c.status == SAT or _is_individual(c)
    return satisfied


# 개별 조건 목록에서 뺄 줄: 표 행·제목·안내 머리, 지원금 집행·절차 규정(신청 자격이 아니다). 판정에는 영향 없다
_NOT_CONDITION_RE = re.compile(r"환수|교부|집행|정산|부가가치세|VAT|소모품|제출|서류|접수|문의|평가표|배점|가점|감점|선정\s?(절차|방법)")
_HEADER_RE = re.compile(r"(대상|제외|제한|요건|자격|기준|내용|비고|구분|기업|같음|아래|다음)[^가-힣]*$")


def _checklist_line(text: str) -> str:
    """화면 목록에 쓸 문장. 조건이 아닌 줄이면 빈 문자열."""
    t = re.sub(r"^[\s\-–·•*#○❍ㅇ□■◦▶▷※>☞]+", "", text).strip()
    t = re.sub(r"^(\d{1,2}[.)]|[①-⑳]|[가-하][.)])\s*", "", t)  # 번호 떼기(2. ① 가.)
    t = re.sub(r"^(지원\s?대상|신청\s?대상|신청\s?자격|참여\s?대상|모집\s?대상|자격\s?요건|대상)\s*[:：]\s*", "", t)  # 머리말 떼기
    if not t or t.startswith("|") or _NOT_CONDITION_RE.search(t) or re.search(r"(아래|다음).{0,20}(어느 하나|각 호|사항|경우)", t):
        return ""
    core = re.sub(r"[^가-힣A-Za-z0-9]", "", t)
    if len(core) < 6 or (len(core) <= 30 and _HEADER_RE.search(t) and ("다음" in t or "아래" in t or len(core) <= 14)):
        return ""
    return t[:200]


def individual_conditions(result: dict, limit: int = 8) -> list[str]:
    """충족되지 않은 요건 안의 개별 조건 원문(중복 없이, 앞 순서). 사용자가 직접 확인할 목록."""
    by_id = {c.cond_id: c for c in result.get("conditions") or []}
    out: list[str] = []
    keys: list[str] = []
    for req in result.get("requirements") or []:
        if req["status"] == SAT:
            continue
        for cid in req["cond_ids"]:
            c = by_id.get(cid)
            text = _checklist_line(" ".join((c.evidence or "").split())) if c is not None and _is_individual(c) else ""
            key = re.sub(r"[^가-힣A-Za-z0-9]", "", text)
            # 본문·첨부에서 같은 조건을 따로 뽑은 경우: 글자만 견줘 같거나 한쪽이 다른 쪽을 담으면 하나만(긴 쪽)
            same = next((i for i, k in enumerate(keys) if key and (key in k or k in key)), None)
            if not key:
                continue
            if same is None:
                out.append(text)
                keys.append(key)
            elif len(key) > len(keys[same]):
                out[same], keys[same] = text, key
    return out[:limit]


# '기본 조건 확인 필요' 공고에서 사용자가 더 넣으면 판정할 수 있는 입력(사용자 결정 2026-12-17, 팀 검토 전). 표시용
_MISSING_BY_TEXT = (("업종 미입력", "industry"), ("보유 인증", "certification"), ("기업 유형", "business_type"), ("예비창업자 여부", "pre_founder"),
                    ("신청자 유형", "applicant_type"), ("대표자 연령", "founder_age"), ("업력", "business_age"),
                    ("소재지", "region"), ("상시 근로자", "employee_count"), ("매출", "revenue"), ("중소기업", "sme_status"))


def missing_inputs(result: dict) -> set[str]:
    """충족되지 않은 요건의 '모름' 조건 중 사용자 입력이 없어서 생긴 것의 입력 이름(region_detail = 시·군·구)."""
    if result.get("verdict") != NEEDS_CHECK:
        return set()
    by_id = {c.cond_id: c for c in result.get("conditions") or []}
    out: set[str] = set()
    for req in result.get("requirements") or []:
        if req["status"] == SAT:
            continue
        for cid in req["cond_ids"]:
            c = by_id.get(cid)
            if c is None or c.status != UNK:
                continue
            r = c.reason
            if H3_REASON[:12] in r:  # 제외 지역이면 앞에 말이 붙는다
                out.add("region_detail")
            elif "다른 기준일" in r:
                out.add("business_start_date" if c.attribute == "business_age" else "birth_date")
            elif "미입력" in r or "입력 없음" in r:
                out.add(next((f for key, f in _MISSING_BY_TEXT if key in r), c.attribute))
    return out
