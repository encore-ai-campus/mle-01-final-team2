// 관심 공고(lib/local) 장애 시험: 서버가 답하지 않아도 목록을 치우지 않고, 저장 결과를 모르면 다시 보내지 않고 목록을 읽어 맞춘다. 2026-12-22.
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  calls: [] as string[],
  down: false, // 로그인 설정도 못 읽는 상태(API 전체 장애)
  list: () => new Response("{}", { status: 502 }) as Response | Promise<Response>,
  write: () => new Response("{}", { status: 504 }) as Response | Promise<Response>,
}));
// 훅을 렌더러 없이 부르려고 필요한 것만 바꾼다
vi.mock("react", () => ({ useState: (v: unknown) => [v, () => {}], useEffect: (f: () => void) => f(), useCallback: (f: unknown) => f }));
vi.mock("@/lib/auth", () => ({
  authUnavailable: () => h.down,
  storedUserId: () => null,
  supabase: async () => h.down ? null : ({ auth: { getSession: async () => ({ data: { session: { user: { id: "u1" } } } }), onAuthStateChange() {} } }),
  apiFetch: async (url: string, init: RequestInit = {}) => {
    const m = init.method ?? "GET";
    h.calls.push(m);
    return m === "GET" ? h.list() : h.write();
  },
}));

const row = (id: string, more = {}) => ({ notice_id: id, title: id, deadline: null, source: null, organization: null, saved_at: "2026-12-01T00:00:00Z", stage: "saved", memo: "", ...more });
const items = (...ids: string[]) => () => Response.json({ items: ids.map((id) => row(id)) });
const failed = (status: number, error?: object) => () => Response.json(error ? { detail: { error } } : {}, { status });
const DEAD = { code: "ALERTS_UNAVAILABLE", message: "서버 저장소에 닿지 않습니다. 잠시 뒤 다시 시도하세요." };
const UNSURE = { ...DEAD, write_uncertain: true }; // API가 저장 결과를 모를 때(PR 470)
const COPY = "jiwongak.savedServer.v1";
let store: Map<string, string>;
let alerts: string[];

async function open() {
  vi.resetModules();
  const m = await import("@/lib/local");
  const s = m.useSaved();
  if (!h.down) await vi.waitFor(() => expect(h.calls.length).toBeGreaterThan(0));
  await new Promise((r) => setTimeout(r, 5));
  h.calls.length = 0;
  return { ...s, m, ids: () => m.loadSaved().map((x) => x.notice_id) };
}

beforeEach(() => {
  h.calls.length = 0;
  h.down = false;
  alerts = [];
  store = new Map([["jiwongak.savedMerged.v1", '["u1"]'], [COPY, JSON.stringify({ user_id: "u1", items: [row("A")] })]]);
  const localStorage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) };
  vi.stubGlobal("window", { localStorage, sessionStorage: localStorage, addEventListener() {}, removeEventListener() {}, dispatchEvent() {}, alert: (m: string) => alerts.push(m) });
});

describe("목록을 못 읽을 때", () => {
  it.each([502, 504])("%i이면 지난 사본을 그대로 보이고 계정 저장으로 남는다", async (status) => {
    h.list = failed(status);
    const s = await open();
    expect(s.ids()).toEqual(["A"]);
    expect(s.m.savedMode()).toBe("server");
  });
});

describe("API는 살아 있고 저장소(Supabase)만 죽었을 때(503)", () => {
  const B = { notice_id: "B", title: "B", deadline: null, source: null };
  it("목록을 못 읽어도 사본을 지우지 않고 계정 저장으로 남는다", async () => {
    h.list = failed(503, DEAD);
    const s = await open();
    expect(s.ids()).toEqual(["A"]);
    expect(s.m.savedMode()).toBe("server");
    expect(store.has(COPY)).toBe(true);
  });
  it("사본이 없어도 누른 별을 이 기기에 따로 쌓지 않는다(이미 올린 사용자는 계정에 다시 올라가지 않는다)", async () => {
    store.delete(COPY);
    h.list = failed(503, DEAD);
    h.write = failed(503, DEAD);
    const s = await open();
    await s.toggle(B);
    expect(store.has("jiwongak.saved.v1")).toBe(false);
    expect(s.ids()).toEqual([]);
    expect(alerts).toHaveLength(1);
  });
  it("별을 못 넣으면 사본을 지키고 되돌려 알린다", async () => {
    h.list = items("A");
    const s = await open();
    h.write = failed(503, DEAD);
    await s.toggle(B);
    expect(s.ids()).toEqual(["A"]);
    expect(s.m.savedMode()).toBe("server");
    expect(alerts).toHaveLength(1);
  });
  it.each(["ALERTS_NOT_CONFIGURED", "ALERTS_NOT_AVAILABLE", "AUTH_NOT_CONFIGURED"])("%s: 서버 저장을 쓸 수 없으므로 전처럼 브라우저에 둔다", async (code) => {
    h.list = failed(503, { code });
    const s = await open();
    expect(s.m.savedMode()).toBe("local");
    await s.toggle(B);
    expect(s.ids()).toEqual(["B"]);
  });
  it("로그인이 풀렸으면(401) 브라우저 저장으로 바꾼다", async () => {
    h.list = failed(401);
    const s = await open();
    expect(s.m.savedMode()).toBe("local");
    expect(store.has(COPY)).toBe(false);
  });
});

describe("API 전체가 죽어 로그인 여부를 모를 때", () => {
  it("새 URL 필드가 없는 이전 localStorage 관심 공고를 계속 읽는다", async () => {
    h.list = failed(401);
    store.set("jiwongak.saved.v1", JSON.stringify([row("LEGACY")]));
    const s = await open();
    expect(s.ids()).toEqual(["LEGACY"]);
    expect(s.m.loadSaved()[0]).not.toHaveProperty("apply_url");
  });
  it("계정 사본을 보이고, 누른 별은 이 기기에 따로 쌓지 않고 되돌려 알린다", async () => {
    h.down = true;
    h.write = failed(502);
    const s = await open();
    expect(s.ids()).toEqual(["A"]);
    await s.toggle({ notice_id: "B", title: "B", deadline: null, source: null });
    expect(s.ids()).toEqual(["A"]);
    expect(alerts).toHaveLength(1);
    expect(store.has("jiwongak.saved.v1")).toBe(false);
  });
});

describe("저장 결과를 모를 때", () => {
  const B = { notice_id: "B", title: "B", deadline: null, source: null };
  it.each([["504", failed(504)], ["503 write_uncertain", failed(503, UNSURE)], ["연결 끊김", () => Promise.reject(new TypeError("Failed to fetch"))]])("%s: 다시 보내지 않고 서버 목록에 맞춘다", async (_n, write) => {
    h.list = items("A");
    const s = await open();
    h.write = write;
    h.list = items("A", "B"); // 서버는 이미 처리했다
    await s.toggle(B);
    expect(h.calls).toEqual(["PUT", "GET"]);
    expect(s.ids()).toEqual(["A", "B"]);
    expect(alerts).toEqual([]);
  });
  it("목록도 못 읽으면 실패라고 하지 않고 확인을 안내한다", async () => {
    h.list = items("A");
    const s = await open();
    h.write = failed(504);
    h.list = failed(504);
    await s.toggle(B);
    expect(h.calls.filter((m) => m === "PUT")).toHaveLength(1);
    expect(alerts.join()).toMatch(/확인/);
    expect(alerts.join()).not.toMatch(/저장하지 못|저장되지 않/);
  });
  it("다시 읽은 목록에 없으면 목록에 맞추되 실패라고 하지 않는다(서버가 아직 처리 중일 수 있다)", async () => {
    h.list = items("A");
    const s = await open();
    h.write = failed(503, UNSURE);
    await s.toggle(B);
    expect(s.ids()).toEqual(["A"]);
    expect(alerts.join()).toMatch(/확인하지 못했습니다/);
    expect(await s.m.patchSavedOnServer("A", { memo: "메모" })).toBeNull();
    expect(h.calls.filter((m) => m === "PATCH")).toHaveLength(1);
  });
  it("보내지 못한 것이 확실하면(502) 되돌리고 알린다", async () => {
    h.list = items("A");
    const s = await open();
    h.write = failed(502);
    await s.toggle(B);
    expect(s.ids()).toEqual(["A"]);
    expect(alerts).toHaveLength(1);
  });
  it("단계 바꾸기는 모르면 null, 서버에 반영됐으면 true", async () => {
    h.list = items("A");
    const s = await open();
    h.write = failed(504);
    h.list = failed(504);
    expect(await s.m.patchSavedOnServer("A", { stage: "applied" })).toBeNull();
    h.list = () => Response.json({ items: [row("A", { stage: "applied" })] });
    expect(await s.m.patchSavedOnServer("A", { stage: "applied" })).toBe(true);
  });
});
