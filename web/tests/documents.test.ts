import { describe, expect, it } from "vitest";

import { latestByType, requiredDocs, staleDays, STALE_DAYS, submitSectionId } from "@/lib/documents";

describe("submitSectionId", () => {
  it("신청 방법·제출 서류 구역 중 첫 구역을 고른다(번호·출처 꼬리는 떼고 본다)", () => {
    const secs = [
      { chunk_id: "a", section: "overview" },
      { chunk_id: "b", section: "att_documents_2@file1" },
      { chunk_id: "c", section: "apply_method" },
    ];
    expect(submitSectionId(secs)).toBe("b");
  });
  it("그런 구역이 없으면 null", () => {
    expect(submitSectionId([{ chunk_id: "a", section: "overview" }])).toBeNull();
    expect(submitSectionId([])).toBeNull();
  });
});

describe("requiredDocs", () => {
  it("서류를 못 찾으면 빈 목록(카드는 숨기지 않고 원문 확인으로 보낸다)", () => {
    expect(requiredDocs([{ section: "overview", text: "사업자등록증상 소재지가 서울인 기업" }])).toEqual([]);
  });
});

describe("latestByType", () => {
  it("종류별로 가장 최근 날짜를 남기고, 종류 없는 파일은 뺀다", () => {
    const m = latestByType([
      { type: "national_tax", at: "2026-10-01T00:00:00Z" },
      { type: "national_tax", at: "2026-12-01T00:00:00Z" },
      { type: "biz_reg", at: null },
      { type: "", at: "2026-12-20T00:00:00Z" },
    ]);
    expect(m.get("national_tax")).toBe("2026-12-01T00:00:00Z");
    expect(m.has("biz_reg")).toBe(true);
    expect(m.get("biz_reg")).toBeNull();
    expect(m.size).toBe(2);
  });
});

describe("staleDays", () => {
  const now = new Date("2026-12-21T00:00:00Z");
  it("발급일이 중요한 서류만, 기준일을 넘으면 지난 날 수", () => {
    expect(staleDays("national_tax", "2026-11-01T00:00:00Z", now)).toBe(50);
    expect(staleDays("national_tax", "2026-12-01T00:00:00Z", now)).toBeNull();
  });
  it(`딱 ${STALE_DAYS}일은 아직 괜찮다`, () => {
    expect(staleDays("resident", "2026-11-21T00:00:00Z", now)).toBeNull();
  });
  it("사업자등록증처럼 발급일이 덜 중요한 서류, 날짜를 모르는 파일은 null", () => {
    expect(staleDays("biz_reg", "2025-01-01T00:00:00Z", now)).toBeNull();
    expect(staleDays("national_tax", null, now)).toBeNull();
    expect(staleDays("national_tax", "nope", now)).toBeNull();
  });
});
