import { describe, expect, it } from "vitest";
import { clampPage, pageCount, pageItems, withPage } from "@/lib/paging";

describe("쪽 수와 주소의 page", () => {
  it("쪽 수", () => {
    expect(pageCount(0, 20)).toBe(1);
    expect(pageCount(20, 20)).toBe(1);
    expect(pageCount(21, 20)).toBe(2);
    expect(pageCount(5116, 20)).toBe(256);
  });
  it("page 값 다듬기", () => {
    expect(clampPage("3")).toBe(3);
    expect(clampPage("abc")).toBe(1);
    expect(clampPage("-2")).toBe(1);
    expect(clampPage(null)).toBe(1);
    expect(clampPage("99", 10)).toBe(10);
    expect(clampPage(2.7)).toBe(2);
  });
  it("주소에 page 넣고 빼기", () => {
    expect(withPage("?view=all&sort=amount", 3)).toBe("?view=all&sort=amount&page=3");
    expect(withPage("?view=all&page=3", 1)).toBe("?view=all");
    expect(withPage("", 1)).toBe("");
  });
});

describe("보일 쪽 번호", () => {
  it("쪽이 적으면 다 보인다", () => {
    expect(pageItems(1, 1)).toEqual([1]);
    expect(pageItems(2, 5)).toEqual([1, 2, 3, 4, 5]);
    expect(pageItems(4, 7)).toEqual([1, 2, 3, 4, 5, 6, 7]);
  });
  it("가운데면 양옆에 …", () => {
    expect(pageItems(10, 20)).toEqual([1, "gap", 9, 10, 11, "gap", 20]);
  });
  it("가장자리에서는 한쪽만 … 하고 개수를 맞춘다", () => {
    expect(pageItems(1, 20)).toEqual([1, 2, 3, 4, 5, "gap", 20]);
    expect(pageItems(4, 20)).toEqual([1, 2, 3, 4, 5, "gap", 20]);
    expect(pageItems(20, 20)).toEqual([1, "gap", 16, 17, 18, 19, 20]);
    expect(pageItems(17, 20)).toEqual([1, "gap", 16, 17, 18, 19, 20]);
  });
  it("범위를 벗어난 지금 쪽은 끝으로 맞춘다", () => {
    expect(pageItems(99, 20)).toEqual(pageItems(20, 20));
  });
});
