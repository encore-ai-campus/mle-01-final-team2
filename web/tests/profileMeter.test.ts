import { describe, expect, it } from "vitest";

import { EMPTY_PROFILE } from "@/lib/profile";
import { meterLine, profileChecks } from "@/lib/profileMeter";

describe("profileChecks", () => {
  it("빈 조건은 9칸 모두 비어 있다", () => {
    const xs = profileChecks(EMPTY_PROFILE);
    expect(xs).toHaveLength(9);
    expect(xs.every((x) => x.value === null)).toBe(true);
  });
  it("넣은 값을 사람이 읽는 말로 보여 준다", () => {
    const f = { ...EMPTY_PROFILE, region: "R11", pre_founder: "no", business_age_years: "2", applicant_type: ["일반기업"], industry_sectors: ["제조업", "반도체·전자"], employees: "5", sme_status: "certified" };
    const by = Object.fromEntries(profileChecks(f, "서울특별시").map((x) => [x.key, x.value]));
    expect(by.region).toBe("서울특별시");
    expect(by.stage).toBe("창업 후");
    expect(by.age).toBe("2년");
    expect(by.applicant).toBe("일반기업");
    expect(by.industry).toBe("제조업, 반도체·전자");
    expect(by.size).toBe("5명");
    expect(by.sme).toBe("확인서 있음");
    expect(by.founder).toBeNull();
  });
  it("예비창업자는 업력을 '창업 전'으로 채운 것으로 본다", () => {
    const by = Object.fromEntries(profileChecks({ ...EMPTY_PROFILE, pre_founder: "yes" }).map((x) => [x.key, x.value]));
    expect(by.age).toBe("창업 전");
  });
});

describe("meterLine", () => {
  it("채운 정도에 따라 안내가 바뀐다", () => {
    expect(meterLine(0, 8)).toContain("확인 필요");
    expect(meterLine(2, 8)).toContain("소재지");
    expect(meterLine(8, 8)).toBe("모두 넣었습니다.");
  });
});
