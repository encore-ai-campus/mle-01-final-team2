import { describe, expect, it } from "vitest";
import { sectionLabel } from "@/lib/chatLabels";

describe("sectionLabel", () => {
  it("구역 키는 화면 이름으로 바꾼다", () => {
    expect(sectionLabel("eligibility_api")).toBe("신청 자격");
    expect(sectionLabel("att_exclusion@f0-12")).toBe("첨부 공고문 · 신청 제외 대상");
    expect(sectionLabel("att_unknown@f0-1")).toBe("첨부 공고문");
  });

  it("서버가 이미 화면 이름으로 보낸 구역은 그대로 쓴다(그래프 조건이 원문처럼 보이지 않게)", () => {
    expect(sectionLabel("신청 자격")).toBe("신청 자격");
    expect(sectionLabel("등록된 신청 조건(그래프)")).toBe("등록된 신청 조건(그래프)");
  });

  it("모르는 키는 공고 원문, 빈 값은 빈 문자열", () => {
    expect(sectionLabel("something_else")).toBe("공고 원문");
    expect(sectionLabel(null)).toBe("");
    expect(sectionLabel("")).toBe("");
  });
});
