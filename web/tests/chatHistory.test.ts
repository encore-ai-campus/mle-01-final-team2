// 상담 이력(lib/chatHistory) 계정 섞임 시험: 공용 기기에서 익명 이력·실패한 저장이 다른 계정으로 가지 않는지.
// 브라우저 대신 localStorage·window 이벤트를 흉내 내고, 로그인(@/lib/auth)은 가짜 Supabase·가짜 API 서버로 바꾼다.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ChatThread } from "@/lib/chatHistory";
import type { StoredTurn } from "@/lib/chat";

type Listener = (event: string, session: { user: { id: string } } | null) => void;

const h = vi.hoisted(() => ({
  user: null as string | null,
  listeners: [] as Listener[],
  server: new Map<string, Map<string, unknown>>(), // 사용자 ID → (대화 ID → 저장 본문)
  down: false, // true면 서버가 503
  noConfig: false, // true면 로그인 설정을 못 읽는다(API 전체 장애)
  stored: null as string | null, // 브라우저에 남은 로그인 기록의 사용자
}));

vi.mock("@/lib/auth", () => ({
  authUnavailable: () => h.noConfig,
  storedUserId: () => h.stored,
  supabase: async () => h.noConfig ? null : ({
    auth: {
      getSession: async () => ({ data: { session: h.user ? { user: { id: h.user } } : null } }),
      onAuthStateChange: (fn: Listener) => {
        h.listeners.push(fn);
        return { data: { subscription: { unsubscribe() {} } } };
      },
    },
  }),
  apiFetch: async (url: string, init: RequestInit = {}) => {
    const json = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });
    if (h.noConfig) return json(502);
    if (!h.user) return json(401);
    if (h.down) return json(503);
    const mine = h.server.get(h.user) ?? new Map<string, unknown>();
    h.server.set(h.user, mine);
    const method = init.method ?? "GET";
    if (url === "/api/me/chat-threads" && method === "GET")
      return json(200, { items: [...mine.entries()].map(([id, b]) => ({ id, ...(b as object), updated_at: "2026-12-01T00:00:00.000Z" })) });
    const id = decodeURIComponent(url.split("/").pop() ?? "");
    if (method === "PUT") mine.set(id, JSON.parse(String(init.body)));
    if (method === "DELETE") mine.delete(id);
    return json(200);
  },
}));

const store = new Map<string, string>();
beforeEach(() => {
  store.clear();
  h.user = null;
  h.listeners.length = 0;
  h.server.clear();
  h.down = false;
  h.noConfig = false;
  h.stored = null;
  vi.stubGlobal("window", {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, String(v)),
      removeItem: (k: string) => void store.delete(k),
    },
    dispatchEvent: () => true,
  });
  vi.resetModules(); // 모듈 안 상태(serverUser 등)를 시험마다 새로
});
afterEach(() => vi.unstubAllGlobals());

const load = () => import("@/lib/chatHistory");
const flush = async () => {
  for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0));
};
const turn = (id: string, question: string): StoredTurn => ({
  id,
  question,
  mode: "auto",
  noticeId: "",
  askCount: 1,
  events: [{ type: "token", text: "답변" } as unknown as StoredTurn["events"][number]],
  error: "",
});
const thread = (id: string): ChatThread => ({ id, updated_at: "2026-11-30T00:00:00.000Z", title: id, turns: [turn(id, id)] });
const serverIds = (uid: string) => [...(h.server.get(uid)?.keys() ?? [])].sort();

/** 로그인 상태를 바꾸고 Supabase가 보내는 이벤트를 흉내 낸다 */
async function signIn(uid: string) {
  h.user = uid;
  h.listeners.forEach((fn) => fn("SIGNED_IN", { user: { id: uid } }));
  await flush();
}
async function signOut() {
  h.user = null;
  h.listeners.forEach((fn) => fn("SIGNED_OUT", null));
  await flush();
}

describe("익명 이력은 처음 로그인한 계정에만", () => {
  it("A가 로그인하면 A에 올리고 익명 저장소를 비운다. 그 뒤 B는 아무것도 받지 않는다", async () => {
    store.set("jiwongak.chat-history.v1", JSON.stringify([thread("anon-1"), thread("anon-2")]));
    const m = await load();
    await m.ensureHistorySync(); // 익명 상태로 시작(이벤트 연결)
    expect(m.loadThreads().map((t) => t.id)).toEqual(["anon-1", "anon-2"]);

    await signIn("user-a");
    expect(serverIds("user-a")).toEqual(["anon-1", "anon-2"]);
    expect(store.has("jiwongak.chat-history.v1")).toBe(false);
    expect(m.historyMode()).toBe("server");

    await signOut();
    expect(m.historyMode()).toBe("local");
    expect(m.loadThreads()).toEqual([]); // 로그아웃하면 A의 이력이 보이지 않는다
    expect(store.has("jiwongak.chat-history.server.v1")).toBe(false);

    await signIn("user-b");
    expect(serverIds("user-b")).toEqual([]);
    expect(m.loadThreads()).toEqual([]);
  });

  it("A가 로그아웃한 뒤 익명으로 남긴 대화도 B에게 올리지 않는다", async () => {
    const m = await load();
    await m.ensureHistorySync();
    await signIn("user-a");
    await signOut();
    m.archiveThread([turn("anon-after", "로그아웃 뒤 질문")]);
    await flush();
    expect(m.loadThreads().map((t) => t.id)).toEqual(["anon-after"]);
    await signIn("user-b");
    expect(serverIds("user-b")).toEqual([]);
    expect(m.loadThreads()).toEqual([]);
  });

  it("로그인 사용자의 대화는 익명 저장소에 쓰지 않는다(서버 실패 때도)", async () => {
    h.user = "user-a";
    const m = await load();
    await m.ensureHistorySync();
    h.down = true;
    m.archiveThread([turn("a-1", "A의 질문")]);
    await flush();
    expect(store.has("jiwongak.chat-history.v1")).toBe(false);
    expect(m.loadThreads().map((t) => t.id)).toEqual(["a-1"]); // A에게는 보인다(대기열)
    await signOut();
    expect(m.loadThreads()).toEqual([]);
  });
});

describe("서버 저장 실패 대기열은 그 사용자에게만", () => {
  it("A의 실패한 저장은 B 로그인 때 올라가지 않고, A가 다시 로그인하면 올라간다", async () => {
    h.user = "user-a";
    const m = await load();
    await m.ensureHistorySync();
    h.down = true;
    m.archiveThread([turn("a-1", "A의 질문")]);
    await flush();
    expect(serverIds("user-a")).toEqual([]);
    expect(m.loadPending("user-a").map((t) => t.id)).toEqual(["a-1"]);

    h.down = false;
    await signOut();
    await signIn("user-b");
    expect(serverIds("user-b")).toEqual([]);
    expect(m.loadThreads()).toEqual([]);
    expect(m.loadPending("user-a").map((t) => t.id)).toEqual(["a-1"]);

    await signOut();
    await signIn("user-a");
    expect(serverIds("user-a")).toEqual(["a-1"]);
    expect(m.loadPending("user-a")).toEqual([]);
    expect(m.loadThreads().map((t) => t.id)).toEqual(["a-1"]);
  });

  it("서버가 돌아오면 같은 사용자의 다음 맞추기에서 다시 올린다", async () => {
    h.user = "user-a";
    h.down = true;
    const m = await load();
    await m.ensureHistorySync();
    m.archiveThread([turn("a-1", "첫 질문")]);
    await flush();
    expect(m.historyMode()).toBe("local");
    h.down = false;
    m.archiveThread([turn("a-2", "둘째 질문")]); // 저장할 때 다시 맞춘다
    await flush();
    expect(serverIds("user-a")).toEqual(["a-1", "a-2"]);
    expect(m.loadPending("user-a")).toEqual([]);
    expect(m.historyMode()).toBe("server");
  });
});

describe("API가 죽어 로그인 여부를 모를 때", () => {
  it("로그인 기록이 있으면 익명 저장소가 아니라 그 사용자 대기열에 두고, 돌아오면 계정에 올린다", async () => {
    h.noConfig = true;
    h.stored = "user-a";
    const m = await load();
    m.archiveThread([turn("a-1", "A의 질문")]);
    await flush();
    expect(store.has("jiwongak.chat-history.v1")).toBe(false);
    expect(m.loadThreads().map((t) => t.id)).toEqual(["a-1"]);
    expect(m.loadPending("user-a").map((t) => t.id)).toEqual(["a-1"]);

    h.noConfig = false;
    h.user = "user-a";
    await m.ensureHistorySync();
    expect(serverIds("user-a")).toEqual(["a-1"]);
    await signOut();
    expect(m.loadThreads()).toEqual([]);
  });
  it("지난 계정 사본은 그대로 보이고, 새 대화도 대기열에 남는다", async () => {
    store.set("jiwongak.chat-history.server.v1", JSON.stringify({ user_id: "user-a", threads: [thread("old")] }));
    h.noConfig = true;
    h.stored = "user-a";
    const m = await load();
    m.archiveThread([turn("a-1", "A의 질문")]);
    await flush();
    expect(m.loadThreads().map((t) => t.id)).toEqual(["a-1", "old"]);
    expect(m.loadPending("user-a").map((t) => t.id)).toEqual(["a-1"]);
    expect(store.has("jiwongak.chat-history.v1")).toBe(false);
  });
  it("로그인 기록이 없으면 전처럼 익명으로 둔다", async () => {
    h.noConfig = true;
    const m = await load();
    m.archiveThread([turn("anon", "질문")]);
    await flush();
    expect(store.has("jiwongak.chat-history.v1")).toBe(true);
  });
});
