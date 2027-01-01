// 화면 공통 문구. 판정은 "신청 가능"이라고 단정하지 않는다(ELIGIBLE = 조건 충족(참고)).
export const VERDICT: Record<string, string> = { ELIGIBLE: "조건 충족(참고)", NOT_ELIGIBLE: "조건 미충족", NEEDS_CHECK: "확인 필요" };
export const STATUS: Record<string, string> = { SATISFIED: "충족", UNSATISFIED: "미충족", UNKNOWN: "모름" };
// 색만으로 구분하지 않도록 기호와 글자를 같이 쓴다(화면설계서 §6 접근성)
export const VERDICT_MARK: Record<string, string> = { ELIGIBLE: "✓ 조건 충족(참고)", NOT_ELIGIBLE: "✕ 조건 미충족", NEEDS_CHECK: "? 확인 필요" };
/** 회사가 보는 판정 표시. 확인 필요는 기본 조건 충족 여부(basic_met)로 나눈다. 목록·상세·챗봇이 함께 쓴다(2026-12-24).
 *  key는 배지 색(css 클래스), text는 글자, mark는 기호를 붙인 글자. 판정 값 자체는 그대로다. */
export function verdictView(verdict: string, basicMet?: unknown): { key: string; text: string; mark: string } {
  if (verdict === "NEEDS_CHECK") {
    return basicMet
      ? { key: "BASIC_MET", text: "기본 조건 충족 · 개별 조건 확인", mark: "◐ 기본 조건 충족 · 개별 조건 확인" }
      : { key: verdict, text: "기본 조건 확인 필요", mark: "? 기본 조건 확인 필요" };
  }
  return { key: verdict, text: VERDICT[verdict] ?? verdict, mark: VERDICT_MARK[verdict] ?? verdict };
}
export const STATUS_MARK: Record<string, string> = { SATISFIED: "✓ 충족", UNSATISFIED: "✕ 미충족", UNKNOWN: "? 모름" };
export const VALUE_SOURCE: Record<string, string> = { INPUT: "입력", DERIVED: "도출", MISSING: "미입력" };
export const ATTR: Record<string, string> = {
  region: "지역",
  business_age: "업력",
  founder_age: "대표자 나이",
  pre_founder: "예비창업자",
  applicant_type: "신청 대상",
  business_type: "기업 유형",
  certification: "보유 인증",
  employee_count: "상시 근로자 수",
  revenue: "매출액",
  profile_fact: "추가 확인 조건",
};
// 판정 사유 코드(tools/graphrag/evaluator.py) → 화면 문구. 여기 없는 코드는 reasonLabel이 빈 문자열을 돌려 화면에 코드가 그대로 보이지 않게 한다
export const REASON: Record<string, string> = {
  REQ_UNPARSED: "본문·첨부 자격 요건을 아직 검수하지 않음",
  PROVISIONAL_PASS: "요건 검수 전이라 임시로 통과 처리함(자격 요건은 원문에서 확인)",
  STRUCTURE_OK: "구조 조건은 맞음, 본문 확인 필요",
  UNKNOWN_CONDITION: "입력하지 않았거나 확인할 수 없는 조건이 있음",
  SOFT_CONDITION_UNSATISFIED: "권장 조건 일부를 충족하지 않음",
  SCOPE_VARIES: "세부 사업마다 조건이 달라 원문 확인이 필요함",
  REVIEW_STALE: "검수 뒤 공고 문구가 바뀌어 검수한 조건을 쓰지 않음",
  GOLD_REQUIREMENTS_EMPTY: "자동으로 따질 자격 조건을 찾지 못함",
  GOLD_COMPLETENESS_UNCONFIRMED: "자격 조건을 빠짐없이 옮겼는지 아직 확인하지 않음",
  GOLD_LOGIC_INVALID: "자격 조건의 묶음(그리고·또는)을 확인하지 못함",
  UNCONVERTED_REQUIRED_CONDITIONS: "자동으로 따질 수 없는 필수 조건이 있음",
};
/** 공고마다 붙는 '검수 전' 사유. 거의 모든 공고에 붙어 카드마다 보이면 정보가 없어서, 결과 위에 한 번만 알린다 */
export const REVIEW_PENDING_REASONS = new Set(["REQ_UNPARSED", "GOLD_REQUIREMENTS_EMPTY", "GOLD_COMPLETENESS_UNCONFIRMED", "GOLD_LOGIC_INVALID"]);
/** 판정 사유 코드 → 화면 문구. 모르는 코드는 ""(코드를 그대로 보이지 않는다) */
export const reasonLabel = (code: string): string => REASON[code] ?? "";
export const SOURCE: Record<string, string> = { BIZINFO: "기업마당", KSTARTUP: "K-Startup", SMES24: "중소벤처24" };
export const AGENT: Record<string, string> = {
  auto: "자동",
  eligibility: "자격 판정",
  notice_qa: "공고 질의",
  definition: "용어 정의",
  profile: "입력 조건",
};
export const ROUTE_METHOD: Record<string, string> = { rule: "규칙 분류", llm: "모델 분류", forced: "직접 지정" };
export const DISCLAIMER = "참고용입니다. 최종 확인은 공고 원문과 주관기관이 합니다.";
export const PII_WARNING = "사업자번호·주민번호·연락처 같은 식별 정보는 입력하지 마세요.";

export const s = (v: unknown) => (v == null ? "" : String(v));
/** 수집 데이터·답변에서 온 외부 링크는 http(s)만 쓴다(javascript: 등은 막는다, 보안 점검 2026-12-02). 아니면 undefined(링크 없음). */
export const safeUrl = (v: unknown): string | undefined => (/^https?:\/\//i.test(s(v).trim()) ? s(v).trim() : undefined);
/** 관심 공고 카드의 외부 링크. 확정 마감 공고는 신청 링크 대신 원문만 안내하고 완료 단계에는 링크를 감춘다. */
export function savedNoticeLink(input: {
  stage: string;
  applyUrl?: unknown;
  detailUrl?: unknown;
  closed: boolean;
}): { href: string; label: string } | null {
  if (input.stage !== "saved" && input.stage !== "preparing") return null;
  const parse = (value: unknown): URL | null => {
    const href = safeUrl(value);
    if (!href) return null;
    try {
      const url = new URL(href);
      return url.protocol === "http:" || url.protocol === "https:" ? url : null;
    } catch {
      return null;
    }
  };
  const apply = parse(input.applyUrl);
  const detail = parse(input.detailUrl);
  if (input.closed) return detail ? { href: detail.href, label: "마감된 공고 확인" } : null;
  const samePage = apply && detail && apply.origin === detail.origin && apply.pathname === detail.pathname && apply.search === detail.search;
  if (apply && !samePage) return { href: apply.href, label: "신청 페이지" };
  return detail ? { href: detail.href, label: "공고 상세에서 신청 방법 확인" } : null;
}
/** 날짜·시각을 'YYYY-MM-DD HH:MM'으로. 시간대가 적힌 값(Z, +00:00)은 한국 시각으로 바꾼다(상담 이력이 9시간 늦게 보였다, 2026-12-28) */
export const day = (v: unknown) => {
  const t = s(v);
  const at = /T.*(?:Z|[+-]\d{2}:?\d{2})$/.test(t) ? new Date(t).getTime() : NaN;
  return (Number.isNaN(at) ? t : new Date(at + 9 * 3_600_000).toISOString()).slice(0, 16).replace("T", " ");
};
/** 조건 하나의 판정 이유. 엔진 안쪽 말('평가 규칙 없는 속성 …')은 이용자가 할 일로 바꾼다 */
export const condReason = (v: unknown) => {
  const t = s(v);
  if (t.startsWith("평가 규칙 없는 속성")) return "입력한 조건으로는 알 수 없어 직접 확인";
  if (t.startsWith("예비창업자의 업력 조건 해석은")) return "예비창업자도 되는지 공고 원문에서 직접 확인";
  const m = t.match(/^(.+?) (LTE|LT|GTE|GT|EQ) ([\d,.]+): (?:불충족|충족)$/); // '4 LT 7: 충족'
  return m ? `내 값 ${m[1]}, 공고 기준 ${m[3]} ${{ LT: "미만", LTE: "이하", GT: "초과", GTE: "이상", EQ: "" }[m[2]]}`.trim() : t;
};
const OTHER_ATTR: Record<string, string> = { industry: "업종", company_size: "기업 규모", business_registration: "사업자 등록" };
/** 원문에서 옮긴 글의 마크다운 이스케이프(\\* \\_ 등)를 뗀다 */
export const unescapeMd = (v: string) => v.replace(/\\([*_~|#[\]()>-])/g, "$1");
/** 조건 이름. 공고를 읽은 모델이 붙인 영어 이름(qualitative_condition 등)은 보이지 않고 '직접 확인할 조건'으로 묶는다 */
export const attrLabel = (a: unknown) => ATTR[s(a)] ?? OTHER_ATTR[s(a)] ?? (/^[a-z][a-z0-9_]*$/.test(s(a)) ? "직접 확인할 조건" : s(a));
export const num = (v: string) => (v.trim() === "" ? null : Number(v));

/** API 서버(또는 그 앞단)가 답하지 못한 상태 코드인지. 내 입력을 고쳐도 풀리지 않는다 */
export const isOutage = (status: number) => status >= 502 && status <= 504;

/**
 * fetch가 던진 오류의 안내 문구. 우리가 만든 Error(문구가 이미 한국어)는 그대로, 브라우저의 "Failed to fetch" 등은 바꾼다.
 * 쓰기(write)는 서버가 이미 처리했을 수 있어 실패라고 말하지 않는다.
 */
export function caughtMessage(e: unknown, write = false): string {
  const browser = e instanceof TypeError || e instanceof SyntaxError || e instanceof DOMException;
  if (!browser && e instanceof Error && e.message) return e.message;
  return write
    ? "연결이 끊겨 처리 결과를 확인하지 못했습니다. 이미 반영됐을 수 있으니 다시 누르기 전에 확인해 주세요."
    : "연결이 끊겼습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.";
}

type ApiError = { code?: string; message?: string; write_uncertain?: boolean };
/** 오류 본문의 error 칸. API는 detail.error, 웹 중계는 error에 둔다 */
export function apiError(d: unknown): ApiError {
  const x = d as { error?: ApiError; detail?: { error?: ApiError } } | null;
  return x?.error ?? x?.detail?.error ?? {};
}

/** 저장됐는지 모르는 쓰기 응답인지: 시간 초과(504)이거나 API가 저장소의 답을 받지 못했다고 표시했을 때(write_uncertain) */
export const writeUnknown = (status: number, d: unknown) => status === 504 || apiError(d).write_uncertain === true;

/** 검수 저장 결과를 모를 때. 새로 고치면 고친 내용이 사라지므로 다른 탭에서 확인하게 한다 */
export const REVIEW_KEEP = "고친 내용은 이 화면에 그대로 있습니다. 새 탭에서 같은 검수를 열어 저장됐는지 확인하세요.";
export const reviewSaveError = (status: number, d: unknown) => (writeUnknown(status, d) ? `저장됐는지 확인하지 못했습니다. ${REVIEW_KEEP}` : errorMessage(d, status));

/** API 오류 본문에서 사람이 읽을 문구를 꺼낸다. */
export function errorMessage(d: unknown, status: number): string {
  const m = rawErrorMessage(d, status);
  return status === 401 ? `${m} 오른쪽 위 '로그인'에서 로그인하세요.` : m;
}

function rawErrorMessage(d: unknown, status: number): string {
  const x = d as { error?: { message?: string }; detail?: { error?: { message?: string }; msg?: string }[] | { error?: { message?: string } } } | null;
  if (x?.error?.message) return x.error.message;
  const det = x?.detail;
  if (Array.isArray(det)) return det[0]?.msg ?? `요청 실패(${status})`;
  if (det?.error?.message) return det.error.message;
  if (status === 401) return "로그인이 필요합니다.";
  if (status >= 500) return `서버에 문제가 생겼습니다(${status}). 잠시 뒤 다시 시도해 주세요.`;
  return `요청 실패(${status})`;
}

// 원문 구역 이름(내부 키) → 화면 문구. 키 뒤의 '@f0-184' 같은 위치 표시는 떼고 본다(원래 키는 title 속성으로만 남긴다)
export const SECTION: Record<string, string> = {
  title_summary: "공고 요약",
  title_body: "공고 본문",
  generation_summary: "공고 요약",
  eligibility_api: "신청 자격",
  exclusion_api: "제외 대상",
  preferred_api: "우대 사항",
  support_details: "지원 내용",
  evaluation: "선정·평가",
  apply_method: "신청 방법",
  att_eligibility: "신청 자격",
  att_exclusion: "제외 대상",
  att_criterion: "선정 기준",
  att_benefit: "지원 내용",
  att_period: "신청 기간",
  att_method: "신청 방법",
  att_evaluation: "선정·평가",
  att_documents: "제출 서류",
  att_rest: "그 밖의 내용",
  att_preview: "첨부 미리보기",
};
export const ORIGIN: Record<string, string> = {
  API: "공고 정보",
  ATTACHMENT: "첨부 공고문",
  ATTACHMENT_OCR: "첨부 공고문(스캔 인식)",
  ATTACHMENT_PREVIEW: "첨부 미리보기",
};
/** 'att_method@f0-184' → '신청 방법'. 모르는 키는 '원문 구역'으로 보여 내부 키가 화면에 나오지 않게 한다 */
export function sectionLabel(key: string): string {
  const base = key.split("@")[0];
  return SECTION[base] ?? SECTION[base.replace(/_\d+$/, "")] ?? (base.startsWith("att_") ? "첨부 공고문" : "원문 구역");
}
export const originLabel = (o: string) => ORIGIN[o] ?? (o.startsWith("ATTACHMENT") ? "첨부 공고문" : "공고 정보");

/** 마감일까지 남은 날(오늘 = 0, 지난 마감은 음수). 날짜를 못 읽으면 null. 서버 d_day가 있으면 그것을 쓴다 */
export function daysLeft(deadline: string | null | undefined, serverDday?: number | null, now: Date = new Date()): number | null {
  if (typeof serverDday === "number" && Number.isFinite(serverDday)) return serverDday;
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(deadline ?? "");
  if (!m) return null;
  const end = Date.UTC(+m[1], +m[2] - 1, +m[3]);
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((end - today) / 86_400_000);
}
/** 제목의 해가 지났는데 마감일이 없는 공고. 아직 받는지 글만으로는 알 수 없다(서버 규칙: tools/graphrag/clock.py past_year) */
export function pastYear(title: string | null | undefined, deadline: string | null | undefined, now: Date = new Date()): boolean {
  if (deadline) return false;
  const years = [...(title ?? "").matchAll(/(?<!\d)20\d\d(?=\s*년)/g)].map((m) => +m[0]);
  return years.length > 0 && Math.max(...years) < now.getFullYear();
}
export function dDayText(d: number): string {
  return d < 0 ? "마감" : d === 0 ? "오늘 마감" : `D-${d}`;
}
/** D-3 이내 빨강, D-7 이내 노랑, 그 밖은 회색 */
export const dDayTone = (d: number) => (d < 0 ? "closed" : d <= 3 ? "urgent" : d <= 7 ? "soon" : "later");
