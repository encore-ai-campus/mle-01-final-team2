// 공개된 법인 정보 → 내 기업 조건 입력칸. 확실히 대응하는 칸만 채운다
import type { ProfileForm } from "@/lib/profile";

export type Company = {
  name: string;
  address: string | null;
  region: string | null;
  established_on: string | null;
  employees: number | null;
  is_sme: boolean | null;
  industry: string | null;
  as_of: string | null;
};
export type CompanyField = { key: string; label: string; value: string; note?: string; patch: Partial<ProfileForm> };

export function companyFields(c: Company, form: ProfileForm): CompanyField[] {
  const out: CompanyField[] = [];
  if (c.region) out.push({ key: "region", label: "사업장 소재지", value: c.address ?? "", note: "본점 주소입니다. 사업장이 다르면 빼세요.", patch: { region: c.region } });
  if (c.established_on)
    out.push({
      key: "start",
      label: "사업 개시일",
      value: c.established_on,
      note: "법인 설립일입니다. 개인사업자에서 바꿨다면 다를 수 있습니다.",
      patch: { business_start_date: c.established_on, business_age_years: "", pre_founder: "no" },
    });
  if (c.employees) out.push({ key: "employees", label: "상시 근로자 수", value: `${c.employees}명`, patch: { employees: String(c.employees) } });
  // 확인서가 있는지는 알 수 없어 '예정'으로만 넣는다. 이미 '확인서 있음'이라고 넣었으면 건드리지 않는다
  if (c.is_sme && form.sme_status !== "certified")
    out.push({ key: "sme", label: "중소기업 여부", value: "예정(확인서 없음)", note: "중소기업으로 공개돼 있습니다. 확인서가 있으면 아래에서 바꾸세요.", patch: { sme_status: "expected" } });
  return out;
}
