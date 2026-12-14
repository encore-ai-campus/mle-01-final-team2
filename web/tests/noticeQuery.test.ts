import { describe, expect, it } from "vitest";
import { amountLabel, EMPTY_DRAFT, listQueryString, parseListQuery } from "@/lib/noticeQuery";

describe("공고 목록 주소 쿼리", () => {
  it("빈 주소는 기본 필터 1쪽", () => {
    expect(parseListQuery("")).toEqual({ ...EMPTY_DRAFT, page: 1 });
  });
  it("필터·정렬·쪽을 읽는다", () => {
    const f = parseListQuery("?view=all&q=창업&source=KSTARTUP&soon=1&closed=1&sort=amount&page=3&region=REGION:1100000000");
    expect(f).toEqual({ q: "창업", source: "KSTARTUP", region: "REGION:1100000000", soon: true, include_closed: true, sort: "amount", page: 3 });
  });
  it("모르는 값은 기본값, recent는 latest", () => {
    const f = parseListQuery("?source=EVIL&sort=hack&page=-1");
    expect([f.source, f.sort, f.page]).toEqual(["", "deadline", 1]);
    expect(parseListQuery("?sort=recent").sort).toBe("latest");
  });
  it("쓰고 다시 읽으면 같다(view는 지킨다)", () => {
    const f = { ...EMPTY_DRAFT, q: "수출", sort: "organization" as const, page: 2 };
    const s = listQueryString(f, "?view=all&page=9&sort=title");
    expect(s).toBe("?view=all&q=%EC%88%98%EC%B6%9C&sort=organization&page=2");
    expect(parseListQuery(s)).toEqual(f);
    expect(listQueryString({ ...EMPTY_DRAFT, page: 1 }, "?view=all")).toBe("?view=all");
  });
});

describe("지원 금액 표시", () => {
  it("만원·억원", () => {
    expect(amountLabel(30_000_000)).toBe("최대 3,000만원");
    expect(amountLabel(150_000_000)).toBe("최대 1.5억원");
    expect(amountLabel(5_000_000_000)).toBe("최대 50억원");
    expect(amountLabel(null)).toBeNull();
    expect(amountLabel(0)).toBeNull();
  });
});
