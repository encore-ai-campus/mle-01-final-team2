// '이것 하나만 답하면' 질문(2026-12-28). 무엇을 물을지와 건수는 서버가 실제로 다시 판정해 정한다(api/services/next_question.py).
// 여기서는 질문 글, 고를 답, 답을 조건 칸에 넣는 방법만 정한다.
import { APPLICANT_TYPES, BUSINESS_TYPES, CERTIFICATIONS, type ProfileForm } from "@/lib/profile";

export type KeyQuestion = { field: string; notices: number; fewer: number | null };
type Patch = Partial<ProfileForm>;
type Ask = {
  title: string;
  /** 눌러서 고르는 답 */
  choices?: { label: string; patch: Patch }[];
  /** 숫자로 적는 답 */
  number?: { label: string; unit: string; max?: number; patch: (v: string) => Patch };
  /** 지역 고르기 */
  region?: boolean;
};

const each = (xs: string[], patch: (x: string) => Patch) => xs.map((x) => ({ label: x, patch: patch(x) }));

export const ASKS: Record<string, Ask> = {
  region: { title: "어디에서 사업하나요?", region: true },
  region_detail: { title: "어느 시·군·구에서 사업하나요?", region: true },
  stage: {
    title: "창업한 지 몇 년 됐나요?",
    choices: [{ label: "창업 전이에요", patch: { pre_founder: "yes", business_age_years: "", business_start_date: "" } }],
    number: { label: "업력", unit: "년", max: 200, patch: (v) => ({ pre_founder: "no", business_age_years: v, business_start_date: "" }) },
  },
  founder_age: { title: "대표자는 만 몇 세인가요?", number: { label: "대표자 만 나이", unit: "세", max: 120, patch: (v) => ({ founder_age: v, birth_date: "" }) } },
  applicant_type: { title: "누구로 신청하나요?", choices: each(APPLICANT_TYPES, (x) => ({ applicant_type: [x] })) },
  sme_status: {
    title: "중소기업확인서가 있나요?",
    choices: [
      { label: "있어요", patch: { sme_status: "certified" } },
      { label: "아직 없지만 중소기업이에요", patch: { sme_status: "expected" } },
    ],
  },
  business_types: { title: "기업 형태가 이 중에 있나요?", choices: each(BUSINESS_TYPES, (x) => ({ business_types: [x] })) },
  certifications: { title: "이 중에 받은 인증이 있나요?", choices: each(CERTIFICATIONS, (x) => ({ certifications: [x] })) },
  employees: { title: "상시 근로자는 몇 명인가요?", number: { label: "상시 근로자 수", unit: "명", patch: (v) => ({ employees: v }) } },
  revenue: { title: "최근 1년 매출액은 얼마인가요?", number: { label: "매출액", unit: "백만원", patch: (v) => ({ revenue_million: v }) } },
};

/** 질문을 왜 묻는지 한 줄 */
export function whyLine(q: KeyQuestion): string {
  if (q.field === "region") return `확인이 더 필요한 공고 ${q.notices.toLocaleString()}건이 소재지를 봅니다. 다른 지역 공고도 목록에서 빠집니다.`;
  return `어떤 답이든 '기본 조건 확인 필요'가 적어도 ${(q.fewer ?? 0).toLocaleString()}건 줄어듭니다.`;
}

/** 숫자 답으로 쓸 수 있는가(빈 칸·음수·글자·범위 밖은 안 된다) */
export function validNumber(v: string, max = Infinity): boolean {
  const n = Number(v);
  return v.trim() !== "" && Number.isFinite(n) && n >= 0 && n <= max;
}

/** 답한 뒤 얼마나 줄었는지. 줄지 않았으면 빈 문자열 */
export function changedLine(before: number, after: number): string {
  return after < before ? `방금 답으로 '기본 조건 확인 필요'가 ${before.toLocaleString()}건에서 ${after.toLocaleString()}건으로 줄었습니다.` : "";
}
