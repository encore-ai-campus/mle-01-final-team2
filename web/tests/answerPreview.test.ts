import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth", () => ({ apiFetch: async () => new Response("{}"), supabase: async () => null }));

import type { StoredTurn } from "@/lib/chat";
import { answerPreview, type ChatThread } from "@/lib/chatHistory";

const thread = (text: string): ChatThread => ({
  id: "t", updated_at: "2026-12-05T00:00:00Z", title: "q",
  turns: [{ id: "1", question: "q", mode: "auto", noticeId: "", askCount: 0, error: "",
            events: [{ type: "token", text }] } as unknown as StoredTurn],
});

describe("상담 이력 미리보기", () => {
  it("마크다운 기호와 인용 표시를 걷어 낸다", () => {
    const p = answerPreview(thread("현재는 확인이 필요합니다. - **명지전문대학 공고**: 신청자 유형을 확인하세요[KSTARTUP:1#c1]."));
    expect(p).not.toContain("**");
    expect(p).not.toContain("[");
    expect(p).toContain("명지전문대학 공고: 신청자 유형을 확인하세요.");
  });
});
