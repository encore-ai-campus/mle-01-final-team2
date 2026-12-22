// API 중계의 장애 처리: 무응답·연결 거부·게이트웨이 오류·중간 끊김·사용자 취소
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { closedUrl, fakeApi, hang, json, type Handler } from "./fakeApi";

type Up = typeof import("@/lib/upstream");
let api: Awaited<ReturnType<typeof fakeApi>>;
let handler: Handler;
let up: Up;

const get = (path = "/api/x", signal?: AbortSignal) => new Request(`http://web.test${path}`, { signal });
const put = (method = "PUT") => new Request("http://web.test/api/x", { method, body: "{}" });
const err = async (r: Response) => ((await r.json()) as { error: { code: string; message: string } }).error;

async function load(base: string) {
  vi.resetModules();
  vi.stubEnv("API_BASE_URL", base);
  up = await import("@/lib/upstream");
  Object.assign(up.LIMITS_MS, { config: 150, read: 150, write: 150, long: 600 });
}

beforeEach(async () => {
  handler = (_q, res) => json(res, 200, { ok: 1 });
  api = await fakeApi((q, s) => handler(q, s));
  await load(api.url);
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await api.close();
});

describe("읽기 중계", () => {
  it("정상 응답은 상태와 본문을 그대로 넘긴다", async () => {
    const r = await up.proxyGet("/api/x", get(), []);
    expect(r.status).toBe(200);
    expect(await r.json()).toEqual({ ok: 1 });
  });

  it("API가 응답하지 않으면 제한 시간 뒤 504로 끝낸다", async () => {
    handler = hang;
    const r = await up.proxyGet("/api/x", get(), []);
    expect(r.status).toBe(504);
    expect((await err(r)).code).toBe("UPSTREAM_TIMEOUT");
  });

  it("모델 상태 확인은 모델마다 차례로 기다리므로 일반 조회보다 오래 기다려 어느 모델이 죽었는지 보인다", async () => {
    handler = (_q, res) => void setTimeout(() => json(res, 200, { providers: { a: false, b: true } }), 300); // 일반 조회 제한 150보다 늦다
    const { GET } = await import("@/app/api/health/[kind]/route");
    const llm = await GET(get("/api/health/llm"), { params: Promise.resolve({ kind: "llm" }) });
    expect(await llm.json()).toEqual({ providers: { a: false, b: true } });
    expect((await GET(get("/api/health/app"), { params: Promise.resolve({ kind: "app" }) })).status).toBe(504);
  });

  it("헤더만 보내고 본문에서 멈춰도 504로 끝낸다", async () => {
    handler = (_q, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.write('{"items":[');
    };
    expect((await up.proxyGet("/api/x", get(), [])).status).toBe(504);
  });

  it("본문 중간에 끊기면 200이 아니라 502를 준다", async () => {
    handler = (_q, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.write('{"items":[');
      setTimeout(() => res.destroy(), 20);
    };
    expect((await up.proxyGet("/api/x", get(), [])).status).toBe(502);
  });

  it("연결이 거부되면 502 안내를 준다", async () => {
    await load(await closedUrl());
    const r = await up.proxyGet("/api/x", get(), []);
    expect(r.status).toBe(502);
    expect((await err(r)).code).toBe("SERVICE_DEGRADED");
  });

  it("API의 503 안내는 그대로 넘긴다", async () => {
    handler = (_q, res) => json(res, 503, { detail: { error: { code: "X", message: "저장소 점검 중" } } });
    const r = await up.proxyGet("/api/x", get(), []);
    expect(r.status).toBe(503);
    expect(await r.text()).toContain("저장소 점검 중");
  });

  it("본문이 빈 게이트웨이 502는 안내 문구로 바꾼다", async () => {
    handler = (_q, res) => {
      res.writeHead(502);
      res.end();
    };
    const r = await up.proxyGet("/api/x", get(), []);
    expect(r.status).toBe(502);
    expect((await err(r)).message).toContain("다시 시도");
  });

  it("사용자가 취소하면 시간 초과가 아니라 499로 구분한다", async () => {
    handler = hang;
    const ctl = new AbortController();
    setTimeout(() => ctl.abort(), 30);
    expect((await up.proxyGet("/api/x", get("/api/x", ctl.signal), [])).status).toBe(499);
  });
});

describe("쓰기 중계", () => {
  it.each(["proxyUser", "proxyAdmin"] as const)("%s: 시간 초과는 저장 실패로 단정하지 않고 확인을 안내하며, 한 번만 보낸다", async (fn) => {
    handler = hang;
    const r = await up[fn]("/api/x", put());
    const e = await err(r);
    expect(r.status).toBe(504);
    expect(e.code).toBe("RESULT_UNKNOWN");
    expect(e.message).toContain("확인");
    expect(e.message).not.toMatch(/저장되지 않|저장하지 못/);
    expect(api.hits).toHaveLength(1);
  });

  it("요청을 받은 뒤 연결이 끊겨도 결과를 모른다고 안내한다", async () => {
    handler = (q) => q.socket.destroy();
    const r = await up.proxyUser("/api/x", put());
    expect((await err(r)).code).toBe("RESULT_UNKNOWN");
    expect(api.hits).toHaveLength(1);
  });

  it("연결 자체가 거부되면 보내지 못했다고 안내한다", async () => {
    await load(await closedUrl());
    const r = await up.proxyUser("/api/x", put());
    expect(r.status).toBe(502);
    expect((await err(r)).message).toContain("보내지 못했습니다");
  });

  it("게이트웨이 504(본문 없음)도 결과를 모른다고 안내한다", async () => {
    handler = (_q, res) => {
      res.writeHead(504);
      res.end();
    };
    expect((await err(await up.proxyAdmin("/api/x", put("POST")))).code).toBe("RESULT_UNKNOWN");
  });

  it("관리자 조회(GET)는 쓰기 안내를 쓰지 않는다", async () => {
    handler = hang;
    expect((await err(await up.proxyAdmin("/api/x", get()))).code).toBe("UPSTREAM_TIMEOUT");
  });
});

describe("오래 걸리는 정상 호출", () => {
  it("문서 생성은 일반 제한보다 오래 걸려도 끊지 않고 파일 헤더를 넘긴다", async () => {
    handler = (_q, res) =>
      setTimeout(() => {
        res.writeHead(200, { "content-type": "application/octet-stream", "x-fill-report": "abc" });
        res.end("FILE");
      }, 300);
    const { POST } = await import("@/app/api/applications/draft/export/route");
    const r = await POST(new Request("http://web.test/x", { method: "POST", body: "{}" }));
    expect(r.status).toBe(200);
    expect(r.headers.get("x-fill-report")).toBe("abc");
    expect(await r.text()).toBe("FILE");
  });

  it("초안 만들기도 긴 제한을 쓴다", async () => {
    handler = (_q, res) => setTimeout(() => json(res, 200, { fields: [] }), 300);
    const { POST } = await import("@/app/api/applications/draft/route");
    expect((await POST(new Request("http://web.test/x", { method: "POST", body: "{}" }))).status).toBe(200);
  });
});
