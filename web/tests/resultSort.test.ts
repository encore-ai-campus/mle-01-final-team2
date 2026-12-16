import { describe, expect, it } from "vitest";
import { orgKey, RESULT_SORTS, sortResults } from "@/lib/resultSort";

const rows = [
  { id: "a", title: "나 공고", deadline: "2026-12-30", organization: "(재)경기창조경제혁신센터", support_amount_max: 3e7, published_at: "2026-12-01" },
  { id: "b", title: "가 공고", deadline: null, organization: "강원도", support_amount_max: null, published_at: "2026-12-10" },
  { id: "c", title: "다 공고", deadline: "2026-12-20", organization: "창업진흥원", support_amount_max: 1e8, published_at: null },
];
const ids = (s: Parameters<typeof sortResults>[1]) => sortResults(rows, s).map((r) => r.id);

describe("공고찾기 결과 정렬", () => {
  it("8가지", () => expect(RESULT_SORTS.map((s) => s.key)).toHaveLength(8));
  it("관련도순은 그대로", () => expect(ids("relevance")).toEqual(["a", "b", "c"]));
  it("마감 임박·늦은순, 마감일 없으면 뒤", () => {
    expect(ids("deadline")).toEqual(["c", "a", "b"]);
    expect(ids("closing_last")).toEqual(["a", "c", "b"]);
  });
  it("지원 금액 큰순, 금액 없으면 뒤", () => expect(ids("amount")).toEqual(["c", "a", "b"]));
  it("최신 등록순", () => expect(ids("latest")).toEqual(["b", "a", "c"]));
  it("기관명순은 법인 표시를 빼고", () => {
    expect(orgKey("(재)경기창조경제혁신센터")).toBe("경기창조경제혁신센터");
    expect(orgKey("㈜블루포인트파트너스")).toBe("블루포인트파트너스");
    expect(ids("organization")).toEqual(["b", "a", "c"]);
  });
  it("공고명순", () => expect(ids("title")).toEqual(["b", "a", "c"]));
});
