import { describe, expect, it } from "vitest";

import { columnOf, deadlineAlertStatus, fromServer, hasDraft, MEMO_MAX, nextStage, parseStages, prevStage, selectionResultHref, stageOf, toUpload, withEntry } from "@/lib/applyStage";
import { savedNoticeLink } from "@/lib/labels";

const N = (id: string, stage?: string, memo?: string) => ({ notice_id: id, title: id, deadline: null, source: null, saved_at: "2026-12-16T00:00:00Z", stage, memo });

describe("parseStages", () => {
  it("손상된 값은 버리고, 12-16 첫 형식(interest·result+outcome)도 DB 값으로 읽는다", () => {
    expect(parseStages(null)).toEqual({});
    expect(parseStages("not json")).toEqual({});
    expect(parseStages("[1,2]")).toEqual({});
    const m = parseStages(
      JSON.stringify({
        a: { stage: "preparing", memo: "x".repeat(400) },
        b: { stage: "nope" },
        c: null,
        d: { stage: "result", outcome: "selected" },
        e: { stage: "result", outcome: null },
        f: { stage: "interest", memo: "" },
        g: { stage: "interest", memo: "메모만" },
      }),
    );
    expect(Object.keys(m).sort()).toEqual(["a", "d", "e", "g"]);
    expect(m.a.memo).toHaveLength(MEMO_MAX);
    expect(m.d.stage).toBe("selected");
    expect(m.e.stage).toBe("submitted"); // 결과를 고르지 않았으면 제출 완료로
    expect(m.g).toEqual({ stage: "saved", memo: "메모만" });
  });
});

describe("withEntry", () => {
  it("보낸 항목만 바꾸고, 저장 단계에 메모도 없으면 항목을 없앤다", () => {
    let m = withEntry({}, "n1", { stage: "preparing" });
    expect(m.n1).toEqual({ stage: "preparing", memo: "" });
    m = withEntry(m, "n1", { memo: "담당자 통화" });
    expect(m.n1).toEqual({ stage: "preparing", memo: "담당자 통화" });
    m = withEntry(m, "n1", { stage: "saved" });
    expect(m.n1).toEqual({ stage: "saved", memo: "담당자 통화" });
    expect(withEntry(m, "n1", { memo: "" })).toEqual({});
    expect(stageOf({}, "n1")).toBe("saved");
  });
});

describe("deadline alert stage label", () => {
  it.each(["submitted", "selected", "rejected"] as const)("%s labels server suppression only in server mode", (stage) => {
    expect(deadlineAlertStatus(stage, "server")).toBe("마감 알림 제외");
    expect(deadlineAlertStatus(stage, "local")).toBe("기기 저장 상태 · 서버 알림 제외 미적용");
  });
  it.each(["saved", "preparing"] as const)("%s stays eligible for deadline reminders", (stage) => {
    expect(deadlineAlertStatus(stage, "server")).toBeNull();
    expect(deadlineAlertStatus(stage, "local")).toBeNull();
  });
});

describe("selection result detail link", () => {
  it("links to the one-glance result schedule without a detail API call", () => {
    expect(selectionResultHref("KSTARTUP:179897")).toBe("/notices/KSTARTUP%3A179897#glance-selection-result");
  });
});

describe("서버 목록·올리기", () => {
  it("서버 사본의 단계·메모를 같은 모양으로(모르는 값은 저장)", () => {
    const m = fromServer([N("a", "preparing"), N("b", "saved"), N("c", "weird", "메모"), N("d")]);
    expect(m).toEqual({ a: { stage: "preparing", memo: "" }, c: { stage: "saved", memo: "메모" } });
  });
  it("서버 목록에 있고 서버에 아직 값이 없는 공고만 올린다", () => {
    const local = { a: { stage: "preparing" as const, memo: "" }, b: { stage: "selected" as const, memo: "" }, z: { stage: "submitted" as const, memo: "" } };
    const server = { b: { stage: "submitted" as const, memo: "" } };
    expect(toUpload(local, server, ["a", "b"]).map(([id]) => id)).toEqual(["a"]);
  });
});

describe("단계 이동·칸·초안 표시", () => {
  it("앞뒤 단계: 제출 완료 다음은 선정·미선정을 고른다", () => {
    expect(nextStage("saved")).toBe("preparing");
    expect(nextStage("preparing")).toBe("submitted");
    expect(nextStage("submitted")).toBeNull();
    expect(prevStage("saved")).toBeNull();
    expect(prevStage("rejected")).toBe("submitted");
    expect([columnOf("selected"), columnOf("rejected"), columnOf("preparing")]).toEqual(["result", "result", "preparing"]);
  });
  it("공고 ID가 정확히 같은 초안만 본다", () => {
    const keys = ["jiwongak.draft.v1:BIZINFO:P_1|form.hwpx", "jiwongak.draft.v1:BIZINFO:P_12|a.hwp"];
    expect(hasDraft(keys, "BIZINFO:P_1")).toBe(true);
    expect(hasDraft(keys, "BIZINFO:P_2")).toBe(false);
  });
});

describe("관심 공고 외부 신청 링크", () => {
  const link = (stage: string, applyUrl?: string | null, detailUrl?: string | null, closed = false) =>
    savedNoticeLink({ stage, applyUrl, detailUrl, closed });
  it.each(["saved", "preparing"]) ("%s 단계는 유효한 별도 신청 주소를 제공한다", (stage) => {
    expect(link(stage, "https://apply.example.test/form", "https://notice.example.test/1")).toEqual({ href: "https://apply.example.test/form", label: "신청 페이지" });
  });
  it.each(["submitted", "selected", "rejected"]) ("%s 단계에는 신청 버튼이 없다", (stage) => {
    expect(link(stage, "https://apply.example.test/form", "https://notice.example.test/1")).toBeNull();
  });
  it("신청 주소가 없거나 유효하지 않으면 유효한 공고 상세로 안내한다", () => {
    expect(link("saved", null, "https://notice.example.test/1")?.label).toBe("공고 상세에서 신청 방법 확인");
    expect(link("preparing", "javascript:alert(1)", "https://notice.example.test/1")?.href).toBe("https://notice.example.test/1");
    expect(link("saved", "http://", null)).toBeNull();
  });
  it("신청 주소와 원문 주소가 같으면 직접 신청으로 표시하지 않는다", () => {
    expect(link("saved", "https://notice.example.test/1#apply", "https://notice.example.test/1")?.label).toBe("공고 상세에서 신청 방법 확인");
  });
  it("확인된 마감 공고는 신청 페이지 대신 원문 확인을 안내한다", () => {
    expect(link("preparing", "https://apply.example.test/form", "https://notice.example.test/1", true)).toEqual({ href: "https://notice.example.test/1", label: "마감된 공고 확인" });
    expect(link("saved", "https://apply.example.test/form", null, true)).toBeNull();
  });
});
