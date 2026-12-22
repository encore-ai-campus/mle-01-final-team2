// 브라우저 쪽 장애 처리: 채팅 스트림 끝맺음 구분, 로그인 설정 장애 뒤 복구, 안내 문구
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { caughtMessage, errorMessage } from "@/lib/labels";

const ev = (e: object) => `data: ${JSON.stringify(e)}\n\n`;
const config = () => Response.json({ enabled: false, url: null, publishable_key: null, providers: [] });
let calls: string[];

beforeEach(() => {
  vi.resetModules();
  calls = [];
});
afterEach(() => vi.unstubAllGlobals());

function stub(f: (url: string) => Response | Promise<Response>) {
  vi.stubGlobal("fetch", (url: string) => {
    calls.push(url);
    return Promise.resolve(f(url));
  });
}
async function chat(body: string, signal = new AbortController().signal) {
  stub((u) => (u === "/api/auth/config" ? config() : new Response(body)));
  const { streamChat } = await import("@/lib/chat");
  const got: string[] = [];
  const msg = await streamChat({ question: "q", profile: {} as never }, (e) => got.push(e.type), signal);
  return { msg, got };
}

describe("채팅 스트림 끝맺음", () => {
  it("done으로 끝나면 오류가 없다", async () => {
    expect(await chat(ev({ type: "token", text: "a" }) + ev({ type: "done" }))).toEqual({ msg: "", got: ["token", "done"] });
  });
  it("done 없이 끝나면 끊긴 것으로 알리고 받은 내용은 둔다", async () => {
    const { msg, got } = await chat(ev({ type: "verdict" }));
    expect(got).toEqual(["verdict"]);
    expect(msg).toContain("끊겼습니다");
  });
  it("중계가 붙인 시간 초과 이벤트는 다시 시도할 수 있는 오류로 돌려준다", async () => {
    const { msg, got } = await chat(ev({ type: "verdict" }) + ev({ type: "error", code: "UPSTREAM_TIMEOUT", message: "너무 늦어 멈췄습니다." }));
    expect(got).toEqual(["verdict"]);
    expect(msg).toContain("너무 늦어 멈췄습니다.");
  });
  it("API가 보낸 error 이벤트도 다시 시도할 수 있는 오류로 돌려준다", async () => {
    expect((await chat(ev({ type: "error", code: "SERVICE_DEGRADED", message: "일시적으로 답할 수 없습니다." }))).msg).toContain("일시적으로");
  });
  it("이벤트가 중간에 잘려도 내부 오류 문구를 보이지 않는다", async () => {
    const { msg } = await chat('data: {"type":"ver\n\n');
    expect(msg).not.toMatch(/JSON|Unexpected|Unterminated/);
    expect(msg).toContain("끊겼습니다");
  });
  it("사용자가 중지하면 시간 초과와 다른 문구를 준다", async () => {
    const ctl = new AbortController();
    stub((u) => {
      if (u === "/api/auth/config") return config();
      ctl.abort();
      return Promise.reject(new DOMException("x", "AbortError"));
    });
    const { streamChat } = await import("@/lib/chat");
    expect(await streamChat({ question: "q", profile: {} as never }, () => undefined, ctl.signal)).toContain("중지했습니다");
  });
});

describe("로그인 설정을 못 읽었을 때", () => {
  it("로그아웃된 것처럼 토큰 없이 부르지 않고 502로 알린다. API가 돌아오면 새로 고치지 않아도 복구된다", async () => {
    let down = true;
    stub((u) => (u === "/api/auth/config" ? (down ? Response.json({}, { status: 502 }) : config()) : Response.json({ ok: 1 })));
    const { apiFetch, authUnavailable } = await import("@/lib/auth");
    const r = await apiFetch("/api/notices");
    expect(r.status).toBe(502);
    expect(calls).not.toContain("/api/notices");
    expect(authUnavailable()).toBe(true);
    down = false;
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 3_000); // 실패 직후 2초는 다시 묻지 않는다
    expect((await apiFetch("/api/notices")).status).toBe(200);
    expect(authUnavailable()).toBe(false);
  });
});

describe("안내 문구", () => {
  it("fetch 실패의 영어 문구를 보이지 않고, 쓰기는 확인을 안내한다", () => {
    const e = new TypeError("Failed to fetch");
    expect(caughtMessage(e)).toContain("다시 시도");
    expect(caughtMessage(e, true)).toContain("확인");
    expect(caughtMessage(e, true)).not.toMatch(/저장되지 않|저장하지 못/);
    expect(caughtMessage(new Error("로그인이 필요합니다."))).toBe("로그인이 필요합니다.");
  });
  it("write_uncertain은 504처럼 결과를 모르는 쓰기로 본다. 표시가 없으면(PR 470 전) 아니다", async () => {
    const { writeUnknown, reviewSaveError } = await import("@/lib/labels");
    const body = (more = {}) => ({ detail: { error: { code: "STORAGE_UNAVAILABLE", message: "새로 고쳐 확인한 뒤 다시 시도하세요.", ...more } } });
    expect(writeUnknown(504, null)).toBe(true);
    expect(writeUnknown(503, body({ write_uncertain: true }))).toBe(true);
    expect(writeUnknown(503, body())).toBe(false);
    expect(writeUnknown(422, null)).toBe(false);
    // 검수 화면: 새로 고치면 입력이 사라지므로 API 문구 대신 새 탭에서 확인하게 한다
    for (const m of [reviewSaveError(503, body({ write_uncertain: true })), reviewSaveError(504, null)]) {
      expect(m).toMatch(/새 탭/);
      expect(m).not.toMatch(/새로 고쳐|저장하지 못/);
    }
    expect(reviewSaveError(422, { detail: { error: { message: "근거가 없습니다." } } })).toBe("근거가 없습니다.");
  });
  it("API가 죽어도 이 브라우저의 로그인 기록에서 사용자를 안다. 로그아웃하면 없다", async () => {
    const { storedUserId } = await import("@/lib/auth");
    const key = "sb-abc-auth-token";
    const ls: Record<string, unknown> = { [key]: JSON.stringify({ user: { id: "u1" } }), other: "x" };
    ls.getItem = (k: string) => (ls[k] as string) ?? null;
    vi.stubGlobal("window", { localStorage: ls });
    expect(storedUserId()).toBe("u1");
    ls[key] = "깨진 값";
    expect(storedUserId()).toBeNull();
    delete ls[key];
    expect(storedUserId()).toBeNull();
  });
  it("본문 없는 500은 다시 시도 안내를 준다", () => {
    expect(errorMessage(null, 500)).toContain("다시 시도");
  });
});
