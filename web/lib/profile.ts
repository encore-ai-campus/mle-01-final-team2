// 내 기업 조건(SCR-01-02). 공고 찾기·공고 상세가 같은 조건을 쓴다.
// 조건 저장(P-01, 선택 동의)은 Supabase 표가 정해진 뒤 붙인다. 지금은 브라우저 탭(sessionStorage)에만 둔다: 탭을 닫으면 사라진다.

export type ProfileForm = {
  region: string;
  business_start_date: string;
  business_age_years: string;
  birth_date: string;
  founder_age: string;
  pre_founder: string;
  sme_status: string;
  sme_cert_valid_until: string; // 중소기업확인서 유효기간 끝나는 날(선택). 기준이 해마다 바뀌어 보통 다음 해 3월 31일까지
  applicant_type: string[];
  business_types: string[]; // '해당 없음'만 고르면 빈 목록(= 해당 유형 없음)으로 보낸다
  certifications: string[];
  employees: string;
  revenue_million: string; // 매출액(백만원). API에는 원으로 보낸다
  sort_pref?: string; // 결과·알림 정렬 선호(2026-12-16 멘토링, 팀 검토 전): "" | relevance | relevance_amount | deadline | latest | amount. 판정에는 안 쓴다
};

export const SORT_PREFS: { key: string; label: string }[] = [
  { key: "", label: "기본(관련도순)" },
  { key: "relevance_amount", label: "관련도+지원금액" },
  { key: "deadline", label: "마감 임박순" },
  { key: "latest", label: "최신 등록순" },
  { key: "amount", label: "지원 금액 큰순" },
];

export const EMPTY_PROFILE: ProfileForm = {
  region: "",
  business_start_date: "",
  business_age_years: "",
  birth_date: "",
  founder_age: "",
  pre_founder: "",
  sme_status: "",
  sme_cert_valid_until: "",
  applicant_type: [],
  business_types: [],
  certifications: [],
  employees: "",
  revenue_million: "",
};

// K-Startup 신청 대상 값(구조화 필드)
export const APPLICANT_TYPES = ["일반기업", "1인 창조기업", "일반인", "대학생", "대학", "연구기관", "청소년"];
// 개인으로 신청하는 사람(예비창업자 또는 개인 신청 대상만 고른 경우). 개인은 개인 창업자 공고만 보이기(2026-12-03 사용자 결정, 팀 검토 전)
export const INDIVIDUAL_TYPES = ["일반인", "대학생", "청소년"];
export function isIndividual(f: ProfileForm): boolean {
  if (f.pre_founder === "yes") return true;
  return f.applicant_type.length > 0 && f.applicant_type.every((t) => INDIVIDUAL_TYPES.includes(t));
}
// G-2(사용자 결정 2026-12-01, 팀 검토 전): 판정 가능한 속성 확대
export const NONE = "해당 없음";
export const BUSINESS_TYPES = ["협동조합", "사회적협동조합", "소셜벤처기업", "중견기업", "소상공인", NONE];
// 사회적경제 기업(사회적기업·마을기업·자활기업과 그 예비)은 지정·인정을 받아야 성립해 인증으로 묻는다(결정 시트 1-2 ①, 2026-12-01)
export const CERTIFICATIONS = ["벤처기업", "이노비즈", "메인비즈", "기업부설연구소", "여성기업", "장애인기업",
  "사회적기업", "예비사회적기업", "마을기업", "예비마을기업", "자활기업", NONE];
/** 체크 목록 → API. 아무것도 안 고르면 null(모름), '해당 없음'이면 빈 목록 */
const picks = (xs: string[]) => (xs.length === 0 ? null : xs.filter((x) => x !== NONE));

const KEY = "jiwongak.profile.v1";
const n = (v: string) => (v.trim() === "" ? null : Number(v));

/** 폼 → API 프로필(E-01·E-02 profile). 빈 칸은 null(= 모름, 제한 없음이 아님) */
export function toApiProfile(f: ProfileForm) {
  return {
    region: f.region || null,
    business_start_date: f.business_start_date || null,
    business_age_years: n(f.business_age_years),
    birth_date: f.birth_date || null,
    founder_age: n(f.founder_age),
    pre_founder: f.pre_founder === "" ? null : f.pre_founder === "yes",
    sme_status: f.sme_status || null,
    sme_cert_valid_until: f.sme_status === "certified" && f.sme_cert_valid_until ? f.sme_cert_valid_until : null,
    applicant_type: f.applicant_type.length ? f.applicant_type : null,
    business_types: picks(f.business_types),
    certifications: picks(f.certifications),
    employees: n(f.employees),
    revenue_krw: f.revenue_million.trim() === "" ? null : Number(f.revenue_million) * 1_000_000,
  };
}

/** 챗봇(/api/chat) 프로필. 챗봇 입력은 지역·업력·나이·예비창업자만 받는다 */
export function toChatProfile(f: ProfileForm) {
  return { region: f.region || null, business_age_years: n(f.business_age_years), founder_age: n(f.founder_age),
           pre_founder: f.pre_founder === "" ? null : f.pre_founder === "yes" };
}

export function isEmptyProfile(f: ProfileForm): boolean {
  return Object.values(toApiProfile(f)).every((v) => v == null);
}

export function loadProfile(): ProfileForm | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    return raw ? { ...EMPTY_PROFILE, ...(JSON.parse(raw) as Partial<ProfileForm>) } : null;
  } catch {
    return null;
  }
}

export function saveProfile(f: ProfileForm): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify(f));
  } catch {
    /* 저장소를 못 쓰면 이번 화면에서만 쓴다 */
  }
}

/** 입력 가드(EX-04). 서버 가드(agent/guards.py)와 같은 식별 정보 규칙을 전송 전에 먼저 본다 */
const PII = [
  /(?<!\d)\d{6}\s?-\s?[1-8]\d{6}(?!\d)/, // 주민·외국인등록번호
  /(?<!\d)\d{3}\s?-\s?\d{2}\s?-\s?\d{5}(?!\d)/, // 사업자등록번호
  /(?<!\d)01[016789]\s?-?\s?\d{3,4}\s?-?\s?\d{4}(?!\d)/, // 휴대전화
  /[\w.+-]+@[\w-]+\.[\w.-]+/, // 이메일
];
export const hasPII = (text: string) => PII.some((p) => p.test(text));
