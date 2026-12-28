import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// 화면 없이 도는 시험이라 window를 흉내 낸다
function fakeWindow(broken = false) {
  const m = new Map<string, string>();
  const fail = () => {
    throw new Error("blocked");
  };
  return {
    localStorage: broken
      ? { getItem: fail, setItem: fail, removeItem: fail }
      : { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) },
    dispatchEvent: () => true,
  };
}

const apiFetch = vi.fn();
vi.mock("@/lib/auth", () => ({ apiFetch, supabase: () => null }));

beforeEach(() => {
  vi.resetModules();
  apiFetch.mockReset().mockResolvedValue(new Response(JSON.stringify({}), { status: 503 }));
});
afterEach(() => vi.unstubAllGlobals());

const sent = () => JSON.parse(apiFetch.mock.calls.at(-1)![1].body);

describe("우리 모델만 쓰기", () => {
  it("처음에는 꺼져 있고, 켜면 챗봇 요청에 실린다", async () => {
    vi.stubGlobal("window", fakeWindow());
    const { setOwnModelOnly } = await import("@/lib/ownModel");
    const { streamChat } = await import("@/lib/chat");
    const body = { question: "질문", profile: {} as never };
    await streamChat(body, () => {}, new AbortController().signal);
    expect(sent().own_model_only).toBe(false);
    setOwnModelOnly(true);
    await streamChat(body, () => {}, new AbortController().signal);
    expect(sent().own_model_only).toBe(true);
    setOwnModelOnly(false);
    await streamChat(body, () => {}, new AbortController().signal);
    expect(sent().own_model_only).toBe(false);
  });

  it("브라우저 저장이 막혀도 켠 값을 지킨다", async () => {
    vi.stubGlobal("window", fakeWindow(true));
    const { ownModelOnly, setOwnModelOnly } = await import("@/lib/ownModel");
    setOwnModelOnly(true);
    expect(ownModelOnly()).toBe(true);
  });
});
