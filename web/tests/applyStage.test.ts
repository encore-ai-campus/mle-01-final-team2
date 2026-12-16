import { describe, expect, it } from "vitest";

import { columnOf, fromServer, hasDraft, MEMO_MAX, nextStage, parseStages, prevStage, stageOf, toUpload, withEntry } from "@/lib/applyStage";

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
