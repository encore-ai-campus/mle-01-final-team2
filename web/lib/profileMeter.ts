// 판정 준비표(2026-12-15): 규칙 평가기가 따지는 조건 묶음마다 입력했는지 보여 준다. 값과 판정 방식은 바꾸지 않는다.
import type { ProfileForm } from "@/lib/profile";

export type MeterItem = { key: string; label: string; value: string | null };

const SME: Record<string, string> = { certified: "확인서 있음", expected: "확인서 예정" };

/** 조건 묶음 9개. value가 null이면 아직 비어 있음(= 모름) */
export function profileChecks(f: ProfileForm, regionLabel?: string | null): MeterItem[] {
  const age = f.business_age_years.trim() ? `${f.business_age_years}년` : f.business_start_date ? `${f.business_start_date} 개시` : null;
  const founder = f.founder_age.trim() ? `${f.founder_age}세` : f.birth_date ? "생년월일 입력" : null;
  const size = [f.employees.trim() && `${f.employees}명`, f.revenue_million.trim() && `${f.revenue_million}백만원`].filter(Boolean).join(" · ");
  const kinds = f.business_types.length + f.certifications.length;
  return [
    { key: "region", label: "소재지", value: f.region ? (regionLabel ?? "입력함") : null },
    { key: "stage", label: "창업 단계", value: f.pre_founder === "yes" ? "예비창업자" : f.pre_founder === "no" ? "창업 후" : null },
    { key: "age", label: "업력", value: f.pre_founder === "yes" && !age ? "창업 전" : age },
    { key: "founder", label: "대표 나이", value: founder },
    { key: "applicant", label: "신청 대상", value: f.applicant_type.length ? f.applicant_type.join(", ") : null },
    { key: "industry", label: "업종", value: f.industry_sectors.length ? f.industry_sectors.join(", ") : null },
    { key: "sme", label: "중소기업", value: SME[f.sme_status] ?? null },
    { key: "size", label: "규모", value: size || null },
    { key: "kinds", label: "기업 형태·인증", value: kinds ? `${kinds}개 고름` : null },
  ];
}

/** 준비표 맨 위 한 줄 */
export function meterLine(done: number, total: number): string {
  if (done === 0) return "아무것도 넣지 않으면 대부분 '확인 필요'로 나옵니다.";
  if (done < 3) return "소재지·창업 단계·업력부터 넣으면 판정이 많이 갈립니다.";
  if (done < total) return "더 넣을수록 '확인 필요'가 줄어듭니다.";
  return "모두 넣었습니다.";
}
