import { describe, expect, it } from "vitest";

import { ASKS, changedLine, validNumber, whyLine } from "@/lib/keyQuestion";
import { EMPTY_PROFILE, toApiProfile } from "@/lib/profile";

// 서버가 줄 수 있는 질문 이름(api/schemas/eligibility.py KeyQuestion.field)
const FIELDS = ["region", "region_detail", "stage", "founder_age", "applicant_type", "sme_status", "business_types", "certifications", "employees", "revenue"];
const send = (patch: object) => toApiProfile({ ...EMPTY_PROFILE, ...patch });

describe("ASKS", () => {
  it("서버가 주는 질문마다 글과 답하는 방법이 있다", () => {
    expect(Object.keys(ASKS).sort()).toEqual([...FIELDS].sort());
    for (const f of FIELDS) expect(ASKS[f].choices || ASKS[f].number || ASKS[f].region, f).toBeTruthy();
  });
  it("창업한 햇수를 넣으면 창업 후로, 창업 전을 누르면 업력을 비운다", () => {
    expect(send(ASKS.stage.number!.patch("3"))).toMatchObject({ pre_founder: false, business_age_years: 3 });
    expect(send({ business_age_years: "5", ...ASKS.stage.choices![0].patch })).toMatchObject({ pre_founder: true, business_age_years: null });
  });
  it("'해당 없음'은 모름이 아니라 빈 목록으로 간다", () => {
    const none = ASKS.certifications.choices!.find((c) => c.label === "해당 없음")!;
    expect(send(none.patch).certifications).toEqual([]);
  });
});

describe("문구", () => {
  it("소재지는 건수를 약속하지 않고, 나머지는 '적어도'로 말한다", () => {
    expect(whyLine({ field: "region", notices: 716, fewer: null })).not.toContain("줄어듭니다");
    expect(whyLine({ field: "stage", notices: 83, fewer: 8 })).toContain("적어도 8건");
  });
  it("줄었을 때만 결과를 말한다", () => {
    expect(changedLine(275, 244)).toContain("275건에서 244건");
    expect(changedLine(10, 10)).toBe("");
    expect(changedLine(10, 12)).toBe("");
  });
});

describe("validNumber", () => {
  it("빈 칸·음수·글자·범위 밖은 받지 않는다", () => {
    expect(["", " ", "-1", "abc", "300"].map((v) => validNumber(v, 200))).toEqual([false, false, false, false, false]);
    expect(["0", "3", "2.5"].every((v) => validNumber(v, 200))).toBe(true);
  });
});
