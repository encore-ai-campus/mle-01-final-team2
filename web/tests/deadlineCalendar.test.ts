import { describe, expect, it } from "vitest";

import { alarmTrigger, buildIcs, deadlineKey, foldLine, groupByDeadline, icsText, monthItems, monthWeeks } from "@/lib/deadlineCalendar";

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

describe("ics", () => {
  it("TEXT 값 이스케이프", () => {
    expect(icsText("a,b;c\\d\ne")).toBe("a\\,b\\;c\\\\d\\ne");
  });
  it("75바이트에서 접고 한글을 자르지 않는다", () => {
    const line = "SUMMARY:" + "가".repeat(60);
    const folded = foldLine(line);
    const parts = folded.split("\r\n");
    expect(parts.length).toBeGreaterThan(1);
    for (const [i, p] of parts.entries()) expect(new TextEncoder().encode(p).length).toBeLessThanOrEqual(i === 0 ? 75 : 75);
    expect(folded.replace(/\r\n /g, "")).toBe(line);
  });
  it("알림은 마감 N일 전 오전 9시", () => {
    expect(alarmTrigger(3)).toBe("-P2DT15H");
    expect(alarmTrigger(1)).toBe("-PT15H");
    expect(alarmTrigger(0)).toBe("PT9H");
  });
  it("마감일 있는 공고만 종일 일정으로", () => {
    const ics = buildIcs([N("BIZINFO:PBLN_1", "창업, 지원; 사업", "2026-12-31", "중기부"), N("x", "상시", null)], {
      origin: "https://example.test/",
      now: new Date("2026-12-16T00:00:00Z"),
    });
    expect(ics.startsWith("BEGIN:VCALENDAR\r\n")).toBe(true);
    expect(ics.endsWith("END:VCALENDAR\r\n")).toBe(true);
    expect(ics.match(/BEGIN:VEVENT/g)).toHaveLength(1);
    expect(ics).toContain("DTSTART;VALUE=DATE:20261231");
    expect(ics).toContain("DTEND;VALUE=DATE:20270101");
    expect(ics).toContain("SUMMARY:[마감] 창업\\, 지원\\; 사업");
    expect(ics).toContain("URL:https://example.test/notices/BIZINFO%3APBLN_1");
    expect(ics).toContain("DTSTAMP:20261216T000000Z");
    expect(ics.match(/BEGIN:VALARM/g)).toHaveLength(2);
    expect(ics.split("\r\n").every((l) => new TextEncoder().encode(l).length <= 75)).toBe(true);
  });
});
