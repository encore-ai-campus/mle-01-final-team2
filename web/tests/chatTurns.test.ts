// 지금 대화(lib/chat, sessionStorage jiwongak.chat.v1) 공용 기기 시험: 로그아웃·사용자 바뀜 뒤 이전 사람 대화를 이어 보지 않는지.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { StoredTurn } from "@/lib/chat";

type Listener = (event: string, session: { user: { id: string } } | null) => void;
const h = vi.hoisted(() => ({ user: null as string | null, listeners: [] as Listener[] }));

vi.mock("@/lib/auth", () => ({
  apiFetch: async () => new Response("{}"),
  supabase: async () => ({
    auth: {
      getSession: async () => ({ data: { session: h.user ? { user: { id: h.user } } : null } }),
      onAuthStateChange: (fn: Listener) => {
        h.listeners.push(fn);
        return { data: { subscription: { unsubscribe() {} } } };
      },
    },
  }),
}));

const store = new Map<string, string>();
let resets = 0;
beforeEach(() => {
  store.clear();
  h.user = null;
  h.listeners.length = 0;
  resets = 0;
  vi.stubGlobal("window", {
    sessionStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, String(v)),
      removeItem: (k: string) => void store.delete(k),
    },
    dispatchEvent: (e: Event) => {
      if (e.type === "jiwongak:chat-reset") resets++;
      return true;
    },
  });
  vi.resetModules();
});
afterEach(() => vi.unstubAllGlobals());

const load = () => import("@/lib/chat");
const flush = async () => {
  for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 0));
};
const turn = (id: string): StoredTurn => ({ id, question: id, mode: "auto", noticeId: "", askCount: 1, events: [], error: "" });
const ids = (ts: StoredTurn[]) => ts.map((t) => t.id);

describe("지금 대화의 주인", () => {
  it("익명 대화는 이 탭의 첫 로그인 사용자가 이어 쓰고, 로그아웃하면 지운다", async () => {
    const m = await load();
    m.setChatOwner(null);
    m.saveTurns([turn("anon")]);
    expect(m.setChatOwner("user-a")).toBe(false);
    expect(ids(m.loadTurns())).toEqual(["anon"]);
    m.saveTurns([turn("anon"), turn("a-1")]);

    expect(m.setChatOwner(null)).toBe(true); // 로그아웃
    expect(m.loadTurns()).toEqual([]);
    expect(store.has("jiwongak.chat.v1")).toBe(false);
    expect(resets).toBe(1);
  });

  it("로그인했던 탭에서 익명으로 남긴 대화는 다음 사용자에게 넘기지 않는다", async () => {
    const m = await load();
    m.setChatOwner("user-a");
    m.setChatOwner(null);
    m.saveTurns([turn("stranger")]);
    expect(m.setChatOwner("user-b")).toBe(true);
    expect(m.loadTurns()).toEqual([]);
  });

  it("A에서 B로 바로 바뀌면 A의 대화를 지운다", async () => {
    const m = await load();
    m.setChatOwner("user-a");
    m.saveTurns([turn("a-1")]);
    expect(m.setChatOwner("user-b")).toBe(true);
    expect(m.loadTurns()).toEqual([]);
  });

  it("다른 사용자의 저장된 대화는 확인 뒤 불러오지 않는다(새로 연 화면)", async () => {
    store.set("jiwongak.chat.v1", JSON.stringify({ owner: "user-a", turns: [turn("a-1")] }));
    const m = await load();
    expect(ids(m.loadTurns())).toEqual(["a-1"]); // 확인 전(같은 사람이 새로 고침한 경우)
    h.user = "user-b";
    m.watchChatOwner();
    await flush();
    expect(m.loadTurns()).toEqual([]);
    expect(resets).toBe(1);
  });

  it("예전 형식(턴 배열)은 익명으로 보고, 같은 사용자의 로그인 이벤트는 대화를 그대로 둔다", async () => {
    store.set("jiwongak.chat.v1", JSON.stringify([turn("old")]));
    h.user = "user-a";
    const m = await load();
    m.watchChatOwner();
    await flush();
    expect(ids(m.loadTurns())).toEqual(["old"]);
    h.listeners.forEach((fn) => fn("SIGNED_IN", { user: { id: "user-a" } }));
    expect(ids(m.loadTurns())).toEqual(["old"]);
    h.user = null;
    h.listeners.forEach((fn) => fn("SIGNED_OUT", null));
    expect(m.loadTurns()).toEqual([]);
    expect(resets).toBe(1);
  });
});
