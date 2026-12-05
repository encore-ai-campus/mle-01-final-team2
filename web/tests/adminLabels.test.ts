import { describe, expect, it } from "vitest";
import { candidateText } from "@/lib/reviewLabels";

describe("검수 후보 문구", () => {
  it("속성·값·연산자를 사람 말로", () => {
    expect(candidateText({ attribute: "business_age", operator: "LT", value: { unit: "YEAR", value: 1 } })).toBe("업력 1년 미만");
    expect(candidateText({ attribute: "business_type", operator: "IS_A", value: { label: "예비창업자" } })).toBe("기업·신청자 유형 예비창업자 해당");
    expect(candidateText({ attribute: "founder_age", operator: "BETWEEN", value: { min: 19, max: 39, unit: "AGE" } })).toBe("대표자 나이 19~39세 사이");
  });
  it("모르는 모양은 원래 값을 보인다", () => {
    expect(candidateText({ attribute: "x", operator: "ZZ", value: { a: 1 } })).toBe('x {"a":1} ZZ');
  });
});
