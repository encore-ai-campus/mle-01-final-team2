import { describe, expect, it } from "vitest";

import { csvCell, deadlineCsv, deadlineKey, googleCalendarUrl, groupByDeadline, monthItems, monthWeeks } from "@/lib/deadlineCalendar";

const N = (id: string, title: string, deadline: string | null, organization: string | null = null) => ({ notice_id: id, title, deadline, organization });

describe("deadlineKey", () => {
  it("날짜만 받고 상시·없는 날짜는 null", () => {
    expect(deadlineKey("2026-12-22")).toBe("2026-12-22");
    expect(deadlineKey("2026-12-22T18:00:00+09:00")).toBe("2026-12-22");
    expect(deadlineKey("상시")).toBeNull();
    expect(deadlineKey(null)).toBeNull();
    expect(deadlineKey("2026-02-30")).toBeNull();
  });
});

describe("monthWeeks", () => {
  it("2026년 12월은 화요일에 시작하고 31일까지", () => {
    const w = monthWeeks(2026, 11);
    expect(w[0].slice(0, 3)).toEqual([null, null, 1]);
    expect(w.flat().filter((d) => d != null)).toHaveLength(31);
    expect(w.every((row) => row.length === 7)).toBe(true);
  });
});

describe("groupByDeadline · monthItems", () => {
  const items = [N("a", "가 공고", "2026-12-22"), N("b", "나 공고", "2026-12-03"), N("c", "다 공고", null), N("d", "라 공고", "2027-01-05")];
  it("날짜별로 묶고 날짜 없는 공고는 따로", () => {
    const { byDate, undated } = groupByDeadline(items);
    expect(byDate.get("2026-12-22")?.map((x) => x.notice_id)).toEqual(["a"]);
    expect(undated.map((x) => x.notice_id)).toEqual(["c"]);
  });
  it("그 달 마감만 날짜순", () => {
    expect(monthItems(items, 2026, 11).map((x) => x.notice_id)).toEqual(["b", "a"]);
    expect(monthItems(items, 2027, 0).map((x) => x.notice_id)).toEqual(["d"]);
  });
});

describe("내보내기(.csv)", () => {
  it("마감일 있는 공고만 마감일 순서로, 엑셀이 한글을 읽게 BOM을 붙인다", () => {
    const csv = deadlineCsv([N("b", '나 "공고", 둘째', "2027-01-05", "중기부"), N("x", "상시", null), N("BIZINFO:PBLN_1", "가 공고", "2026-12-31")], "https://example.test/");
    expect(csv.startsWith("\uFEFF마감일,공고명,기관,공고 주소\r\n")).toBe(true);
    expect(csv.split("\r\n").slice(1)).toEqual([
      "2026-12-31,가 공고,,https://example.test/notices/BIZINFO%3APBLN_1",
      '2027-01-05,"나 ""공고"", 둘째",중기부,https://example.test/notices/b',
      "",
    ]);
  });
  it("수식으로 읽힐 제목은 글자로 둔다", () => {
    expect(csvCell("=HYPERLINK(1)")).toBe("'=HYPERLINK(1)");
    expect(csvCell("@합계,1")).toBe("\"'@합계,1\"");
  });
});

describe("googleCalendarUrl", () => {
  it("종일 일정 하나로 채우고, 날짜가 없으면 null", () => {
    const u = new URL(googleCalendarUrl(N("a:1", "창업 & 지원", "2026-12-31", "중기부"), "https://example.test")!);
    expect(u.searchParams.get("text")).toBe("[마감] 창업 & 지원");
    expect(u.searchParams.get("dates")).toBe("20261231/20270101");
    expect(u.searchParams.get("details")).toBe("기관: 중기부\n공고 보기: https://example.test/notices/a%3A1");
    expect(googleCalendarUrl(N("a", "상시", null), "https://example.test")).toBeNull();
  });
});
