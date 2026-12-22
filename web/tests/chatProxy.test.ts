// 채팅 중계(SSE)의 장애 처리: 느린 정상 답변은 두고, 멈춘 서버·끊긴 연결은 알린다
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { closedUrl, fakeApi, hang, json, type Handler } from "./fakeApi";

let api: Awaited<ReturnType<typeof fakeApi>>;
let chat: Handler;
let health: Handler;
let post: (req: Request) => Promise<Response>;

const ask = (signal?: AbortSignal) => new Request("http://web.test/api/chat", { method: "POST", body: "{}", signal });
const ev = (e: object) => `data: ${JSON.stringify(e)}\n\n`;
const sse: Handler = (_q, res) => void res.writeHead(200, { "content-type": "text/event-stream" });

async function load(base: string) {
  vi.resetModules();
  vi.stubEnv("API_BASE_URL", base);
  const m = await import("@/lib/chatStream");
  Object.assign(m.CHAT_LIMITS_MS, { first: 400, idle: 400, total: 1500, probeAfter: 100, probeEvery: 50, probe: 50 });
  post = (await import("@/app/api/chat/route")).POST;
}
beforeEach(async () => {
  health = (_q, res) => json(res, 200, { status: "ok" });
  api = await fakeApi((q, s) => (q.url === "/health" ? health(q, s) : chat(q, s)));
  await load(api.url);
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await api.close();
});

describe("채팅 중계", () => {
  it("서버가 살아 있으면 말이 없는 구간이 있어도 답변을 끝까지 넘긴다", async () => {
    chat = (q, res) => {
      sse(q, res);
      setTimeout(() => res.write(ev({ type: "route" })), 250);
      setTimeout(() => res.end(ev({ type: "done" })), 550);
    };
    const t = await (await post(ask())).text();
    expect(t).toBe(ev({ type: "route" }) + ev({ type: "done" }));
    expect(api.hits.filter((h) => h === "GET /health").length).toBeGreaterThan(0);
  });

  it("서버가 멈추면(상태 확인도 무응답) 첫 응답 제한을 다 기다리지 않고 504로 끝낸다", async () => {
    chat = hang;
    health = hang;
    const t0 = Date.now();
    const r = await post(ask());
    expect(r.status).toBe(504);
    expect(Date.now() - t0).toBeLessThan(380);
    expect(api.hits.filter((h) => h.includes("/api/chat"))).toHaveLength(1);
  });

  it("상태 확인이 한 번만 실패하면 끊지 않는다", async () => {
    let n = 0;
    health = (_q, res) => (n++ === 0 ? undefined : json(res, 200, { status: "ok" }));
    chat = (q, res) => {
      sse(q, res);
      setTimeout(() => res.end(ev({ type: "done" })), 330);
    };
    expect(await (await post(ask())).text()).toBe(ev({ type: "done" }));
  });

  it("서버는 살아 있는데 첫 응답이 끝내 없으면 제한 시간에 504로 끝낸다", async () => {
    chat = hang;
    expect((await post(ask())).status).toBe(504);
  });

  it("답변 도중 말이 없으면 받은 내용 뒤에 시간 초과 이벤트를 붙인다", async () => {
    chat = (q, res) => {
      sse(q, res);
      res.write(ev({ type: "verdict" }));
    };
    const t = await (await post(ask())).text();
    expect(t.startsWith(ev({ type: "verdict" }))).toBe(true);
    expect(t).toContain('"code":"UPSTREAM_TIMEOUT"');
  });

  it("계속 말하고 있어도 전체 제한에는 끝낸다", async () => {
    chat = (q, res) => {
      sse(q, res);
      const t = setInterval(() => res.write(ev({ type: "token" })), 60);
      res.on("close", () => clearInterval(t));
    };
    expect(await (await post(ask())).text()).toContain('"code":"UPSTREAM_TIMEOUT"');
  });

  it("답변 도중 연결이 끊기면 끊김 이벤트를 붙인다", async () => {
    chat = (q, res) => {
      sse(q, res);
      res.write(ev({ type: "verdict" }));
      setTimeout(() => res.destroy(), 40);
    };
    const t = await (await post(ask())).text();
    expect(t).toContain('"type":"verdict"');
    expect(t).toContain('"code":"UPSTREAM_BROKEN"');
  });

  it("연결 거부는 502, API의 503 안내는 그대로", async () => {
    chat = (_q, res) => json(res, 503, { error: { code: "X", message: "점검 중" } });
    const r = await post(ask());
    expect(r.status).toBe(503);
    expect(await r.text()).toContain("점검 중");
    await load(await closedUrl());
    expect((await post(ask())).status).toBe(502);
  });

  it("사용자가 중지하면 API 연결도 끊는다", async () => {
    let closed = false;
    chat = (q, res) => {
      sse(q, res);
      res.write(ev({ type: "route" }));
      res.on("close", () => (closed = true));
    };
    const r = await post(ask());
    const reader = r.body!.getReader();
    await reader.read();
    await reader.cancel();
    await vi.waitFor(() => expect(closed).toBe(true));
  });
});
