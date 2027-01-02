import { describe, expect, it } from "vitest";
import { attrLabel } from "@/lib/labels";
import { reasonParts } from "@/lib/reason";

// 공고 찾기 카드에 'industry: 업종 미입력'처럼 영어 이름이 보였다(2027-01-02)
describe("공고 카드의 조건 이름", () => {
  it("영어 이름을 보이지 않는다", () => {
    expect(attrLabel("industry")).toBe("업종");
    expect(attrLabel("qualitative_condition")).toBe("직접 확인할 조건");
    const r = { verdict: "NEEDS_CHECK", conditions: [{ attribute: "industry", status: "SATISFIED", strength: "hard" }] };
    expect(reasonParts(r)[0]).toBe("업종 조건 충족");
  });
});
