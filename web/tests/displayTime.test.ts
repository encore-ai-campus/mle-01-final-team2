import { describe, expect, it } from "vitest";
import { attrLabel, condReason, day, unescapeMd } from "@/lib/labels";

describe("화면에 보이는 시각", () => {
  it("시간대가 적힌 값은 한국 시각으로 바꾼다", () => {
    expect(day("2026-12-27T17:16:05.123Z")).toBe("2026-12-28 02:16");
    expect(day("2026-12-27T17:16:05+00:00")).toBe("2026-12-28 02:16");
    expect(day("2026-12-28T00:15:00+09:00")).toBe("2026-12-28 00:15");
  });
  it("시간대가 없는 값과 날짜만 있는 값은 그대로 둔다", () => {
    expect(day("2026-12-28T00:15:00")).toBe("2026-12-28 00:15");
    expect(day("2026-12-28")).toBe("2026-12-28");
    expect(day(null)).toBe("");
  });
});

describe("조건 판정 이유", () => {
  it("엔진 안쪽 말을 보이지 않는다", () => {
    expect(condReason("평가 규칙 없는 속성: 직접 확인")).toBe("입력한 조건으로는 알 수 없어 직접 확인");
    expect(condReason("업력 미입력")).toBe("업력 미입력");
    expect(condReason("4 LT 7: 충족")).toBe("내 값 4, 공고 기준 7 미만");
    expect(condReason("예비창업자의 업력 조건 해석은 신규창업 확장 기능에서 정함(D-4 보류)")).not.toContain("D-4");
    expect(attrLabel("other")).toBe("직접 확인할 조건");
    expect(unescapeMd("\\*\\* 단, 예외 \\_")).toBe("** 단, 예외 _");
    expect(attrLabel("region")).toBe("지역");
    expect(attrLabel("industry")).toBe("업종");
    expect(attrLabel("qualitative_condition")).toBe("직접 확인할 조건");
    expect(attrLabel("자격 조건")).toBe("자격 조건");
  });
});
