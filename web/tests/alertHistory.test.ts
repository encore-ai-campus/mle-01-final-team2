import { describe, expect, it } from "vitest";

import { groupMails, type Delivery } from "@/lib/alertHistory";

const D = (kind: Delivery["kind"], sent_at: string, status: Delivery["status"] = "SENT"): Delivery => ({ kind, notice_id: "N", title: "공고", deadline: null, sent_at, status });

describe("groupMails", () => {
  it("한 통에 든 것을 묶고 새것부터 보인다", () => {
    const m = groupMails([D("NEW_NOTICE", "2026-12-28T00:00:01Z"), D("DEADLINE", "2026-12-29T00:00:01Z"), D("NEW_NOTICE", "2026-12-29T00:00:01Z"), D("NEW_NOTICE", "2026-12-29T00:00:01Z")]);
    expect(m.map((x) => x.summary)).toEqual(["관심 공고 마감 임박 1건 · 새 공고 추천 2건", "새 공고 추천 1건"]);
    expect(m[0].when).toContain("12월 29일");
  });
  it("보내지 못한 것은 따로 보인다", () => {
    expect(groupMails([D("DEADLINE", "2026-12-29T00:00:01Z"), D("DEADLINE", "2026-12-29T00:00:01Z", "FAILED")]).map((x) => x.failed)).toEqual([false, true]);
    const old = [D("DEADLINE", "2026-12-20T00:00:01Z", "FAILED"), D("DEADLINE", "2026-12-28T00:00:01Z", "FAILED")];
    expect(groupMails(old, Date.parse("2026-12-29T00:00:00Z")).map((x) => x.retrying)).toEqual([true, false]);
  });
});
