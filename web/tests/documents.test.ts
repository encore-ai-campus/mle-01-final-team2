import { describe, expect, it } from "vitest";

import { docKey, docStates, latestByType, parseDocKey, renewDays, requiredDocs, staleDays, STALE_DAYS, storedName, submitSectionId } from "@/lib/documents";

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

describe("requiredDocs: 첨부의 제출 서류 구역", () => {
  it("신청 서류만 세고 선정 뒤 서류는 뺀다", () => {
    const text = "제출서류\n- 신청서, 사업자등록증\n- 국세 납세증명서\n선정 후 제출서류\n- 4대보험 가입자 명부\n- 재무제표";
    expect(requiredDocs([{ section: "att_documents@f0-1", text }])).toEqual(["biz_reg", "national_tax"]);
    const back = "협약 시 제출서류\n- 재무제표\n신청 서류\n- 사업계획서";
    expect(requiredDocs([{ section: "att_documents@f0-1", text: back }])).toEqual(["biz_plan"]);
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

describe("보유·추가 필요와 반년 갱신", () => {
  const now = new Date("2026-12-29T00:00:00Z");
  it("공고의 서류마다 상태를 정한다", () => {
    const have = new Map<string, string | null>([["biz_reg", "2026-12-01T00:00:00Z"], ["national_tax", "2026-11-01T00:00:00Z"], ["financial", "2026-06-01T00:00:00Z"]]);
    expect(docStates(["biz_reg", "national_tax", "financial", "sme_cert"], have, now).map((x) => x.state)).toEqual(["have", "old", "old", "missing"]);
  });
  it("반년이 지난 서류만, 신분증·사업계획서는 빼고", () => {
    expect(renewDays("biz_reg", "2026-06-30T00:00:00Z", now)).toBe(182);
    expect(renewDays("biz_reg", "2026-07-01T00:00:00Z", now)).toBeNull();
    expect(renewDays("id_card", "2026-01-01T00:00:00Z", now)).toBeNull();
    expect(renewDays("", "2026-01-01T00:00:00Z", now)).toBeNull();
  });
});

describe("파일 이름", () => {
  it("맥에서 올린 풀린 자모를 합치고 그대로 되살린다", () => {
    const mac = "사업자 등록증.pdf".normalize("NFD");
    expect(parseDocKey(docKey(storedName(mac), "biz_reg"))).toEqual({ name: "사업자 등록증.pdf", type: "biz_reg" });
    expect(parseDocKey(docKey(mac, ""))).toEqual({ name: "사업자 등록증.pdf", type: "" }); // 전에 올린 파일
  });
  it("긴 이름을 줄여도 확장자는 남긴다", () => {
    const n = storedName("가".repeat(120) + ".hwpx");
    expect(n).toHaveLength(80);
    expect(n.endsWith("가.hwpx")).toBe(true);
  });
});
