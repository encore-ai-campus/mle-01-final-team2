import { describe, expect, it } from "vitest";
import { amountWeighted, RESULT_SORTS, sortResults } from "@/lib/resultSort";
import { SORT_PREFS } from "@/lib/profile";

// 관련도+지원금액(2026-12-16 멘토링, 팀 검토 전)
const rows = [
  { id: "r1", support_amount_max: 1e6 },
  { id: "r2", support_amount_max: null },
  { id: "r3", support_amount_max: 5e8 },
  { id: "r4", support_amount_max: 2e6 },
];
const ids = (xs: { id: string }[]) => xs.map((r) => r.id);

describe("관련도+지원금액", () => {
  it("금액이 큰 공고를 조금 앞으로 당긴다", () => expect(ids(sortResults(rows, "relevance_amount"))).toEqual(["r1", "r3", "r2", "r4"]));
  it("가중치 0이면 관련도 그대로", () => expect(ids(amountWeighted(rows, 0))).toEqual(["r1", "r2", "r3", "r4"]));
  it("가중치 1이면 금액순(못 읽은 공고는 뒤)", () => expect(ids(amountWeighted(rows, 1))).toEqual(["r3", "r4", "r1", "r2"]));
  it("조건 설정의 보는 순서는 모두 결과 정렬에 있다", () => {
    for (const p of SORT_PREFS) if (p.key) expect(RESULT_SORTS.some((s) => s.key === p.key)).toBe(true);
  });
});
