import { describe, expect, it } from "vitest";

import { type Company, companyFields } from "@/lib/company";
import { EMPTY_PROFILE } from "@/lib/profile";

const c: Company = { name: "가나", address: "서울특별시 강남구", region: "REGION:1168000000", established_on: "2020-03-02", employees: 12, is_sme: true, industry: null, as_of: null };

describe("companyFields", () => {
  it("아는 값만 채운다", () => {
    const patch = Object.assign({}, ...companyFields(c, EMPTY_PROFILE).map((f) => f.patch));
    expect(patch).toEqual({ region: "REGION:1168000000", business_start_date: "2020-03-02", business_age_years: "", pre_founder: "no", employees: "12", sme_status: "expected" });
    expect(companyFields({ ...c, region: null, established_on: null, employees: null, is_sme: null }, EMPTY_PROFILE)).toEqual([]);
  });
  it("중소기업이 아니라고 나와도 '아님'으로 채우지 않고, 확인서 있음은 덮지 않는다", () => {
    expect(companyFields({ ...c, is_sme: false }, EMPTY_PROFILE).some((f) => f.key === "sme")).toBe(false);
    expect(companyFields(c, { ...EMPTY_PROFILE, sme_status: "certified" }).some((f) => f.key === "sme")).toBe(false);
  });
});
