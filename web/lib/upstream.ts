// Next 서버(Route Handler)에서만 쓴다. Python API 주소는 브라우저로 내보내지 않는다(기초 설계서 §8 데이터 접근 원칙).
export const API_BASE_URL = (process.env.API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

/**
 * API 응답을 기다리는 전체 제한 시간(본문을 다 받을 때까지, ms). 2026-12-22.
 * - config: 로그인 설정. 저장소를 부르지 않는 고정값이고, 모든 화면이 이것을 먼저 기다린다
 * - read: 조회. API 안쪽의 Supabase 제한(30초, api/repositories/supabase_rest.py)보다 길게 두어 API가 스스로 내는 오류 안내가 먼저 오게 한다
 * - write: 저장·규칙 판정. 저장소를 두 번 이상 부를 수 있다(30초 × 2)
 * - long: 모델·문서 변환. 모델은 2곳 × 90초, 문서 변환은 한 단계가 90초까지라 여러 단계면 더 길다. 웹 함수 상한(maxDuration 300초) 안에서 안내를 보낼 만큼만 남긴다
 */
export const LIMITS_MS = { config: 15_000, read: 35_000, write: 65_000, long: 285_000 };

export function degraded(message = "서비스 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.", status = 502, code = "SERVICE_DEGRADED"): Response {
  return Response.json({ error: { code, message } }, { status });
}

/** 쓰기 요청의 결과를 모를 때(시간 초과·응답 전 끊김). 서버가 이미 처리했을 수 있어 실패라고 말하지 않는다 */
const unknownResult = () => degraded("처리 결과를 확인하지 못했습니다. 이미 반영됐을 수 있으니 다시 누르기 전에 확인해 주세요.", 504, "RESULT_UNKNOWN");

// 연결을 맺지 못한 오류: 요청이 API에 가지 않은 것이 확실하다
const NOT_SENT = new Set(["ECONNREFUSED", "ENOTFOUND", "EAI_AGAIN", "EHOSTUNREACH", "ENETUNREACH", "UND_ERR_CONNECT_TIMEOUT"]);
const notSent = (e: unknown) => NOT_SENT.has(String((e as { cause?: { code?: string } })?.cause?.code));

type CallOptions = {
  limitMs: number;
  /** 저장된 값을 바꾸는 요청이면 true. 실패해도 다시 보내지 않고, 결과를 모르면 모른다고 안내한다 */
  write?: boolean;
  passHeaders?: string[];
};

/**
 * API를 한 번 부르고 응답을 끝까지 받은 뒤 넘긴다(재시도 없음).
 * 본문을 흘려보내지 않고 다 받는 이유: 중간에 멈추거나 끊겨도 200과 잘린 본문이 아니라 오류 안내를 줄 수 있다.
 */
export async function callApi(path: string, req: Request, init: RequestInit, { limitMs, write = false, passHeaders = [] }: CallOptions): Promise<Response> {
  const limit = AbortSignal.timeout(limitMs);
  try {
    const r = await fetch(`${API_BASE_URL}${path}`, { ...init, cache: "no-store", signal: AbortSignal.any([req.signal, limit]) });
    const type = r.headers.get("content-type") ?? "";
    const body = await r.arrayBuffer();
    // 앞단(Caddy)이 API에 닿지 못하면 안내 없이 502·503·504만 온다
    if (r.status >= 502 && r.status <= 504 && !type.includes("json")) return write && r.status !== 503 ? unknownResult() : degraded(undefined, r.status);
    const headers = new Headers({ "content-type": type || "application/json" });
    for (const h of passHeaders) {
      const v = r.headers.get(h);
      if (v) headers.set(h, v);
    }
    return new Response([204, 205, 304].includes(r.status) ? null : body, { status: r.status, headers });
  } catch (e) {
    if (req.signal.aborted) return new Response(null, { status: 499 }); // 사용자가 화면을 떠나거나 취소했다(받을 사람이 없다)
    if (notSent(e)) return write ? degraded("서비스 서버에 연결하지 못해 요청을 보내지 못했습니다. 잠시 뒤 다시 시도해 주세요.") : degraded();
    if (write) return unknownResult();
    return limit.aborted ? degraded("서버 응답이 너무 늦어 기다리기를 멈췄습니다. 잠시 뒤 다시 시도해 주세요.", 504, "UPSTREAM_TIMEOUT") : degraded();
  }
}

// 경로에 넣는 ID(공고·제보 ID). 공고 ID 모양(BIZINFO:PBLN_…, KSTARTUP:…)과 API의 검사(api/routers/alerts.py NOTICE_ID)와 같다.
// 첫 글자가 점일 수 없으므로 "."·".."(상위 경로로 올라가기)는 걸린다(보안 점검 2026-12-02)
const ID_RE = /^[A-Za-z0-9_][A-Za-z0-9_:.\-]{0,199}$/;

/**
 * 경로 매개변수(`[id]`)를 API 주소에 넣을 수 있는 조각으로 바꾼다. 모양이 맞지 않거나 디코딩할 수 없으면 null.
 * `..`·`%2e%2e`·`%2F`처럼 다른 API 경로로 새는 값을 막는다(예: /api/notices/.. → /api/).
 */
export function pathId(raw: string): string | null {
  let id: string;
  try {
    id = decodeURIComponent(raw);
  } catch {
    return null; // 잘못된 % 인코딩
  }
  return ID_RE.test(id) ? encodeURIComponent(id) : null;
}

export function badId(): Response {
  return Response.json({ error: { code: "INVALID_ID", message: "ID 형식이 올바르지 않습니다." } }, { status: 400 });
}

/** 브라우저가 보낸 로그인 토큰만 넘긴다(다른 헤더·쿠키는 넘기지 않는다). */
export function authHeader(req: Request): Record<string, string> {
  const auth = req.headers.get("authorization");
  return auth ? { authorization: auth } : {};
}

function query(req: Request, allow: string[]): string {
  const src = new URL(req.url).searchParams;
  const qs = new URLSearchParams();
  for (const k of allow) {
    const v = src.get(k);
    if (v) qs.set(k, v);
  }
  return qs.size ? `?${qs}` : "";
}

/** 허용한 쿼리 파라미터만 넘겨 GET을 중계한다. 로그인 토큰이 있으면 그대로 넘긴다(다른 헤더는 넘기지 않는다). */
export function proxyGet(path: string, req: Request, allow: string[], limitMs = LIMITS_MS.read): Promise<Response> {
  return callApi(`${path}${query(req, allow)}`, req, { headers: authHeader(req) }, { limitMs });
}

const isRead = (req: Request) => req.method === "GET" || req.method === "HEAD";

/**
 * 관리자 API 중계(검수 큐). 메서드·본문을 그대로 넘긴다.
 * 로컬 개발(DEV_ADMIN=1)에서만 `x-dev-role: admin`을 붙인다. API는 APP_ENV=local + APP_DEV_AUTH=1일 때만 이 헤더를 본다.
 * 관리자 로그인(A-01)이 붙으면 이 헤더 대신 토큰만 넘긴다.
 */
export async function proxyAdmin(path: string, req: Request, allow: string[] = [], limitMs?: number): Promise<Response> {
  const headers: Record<string, string> = authHeader(req);
  // 배포 빌드(next start·Vercel, NODE_ENV=production)에서는 DEV_ADMIN을 잘못 넣어도 붙이지 않는다
  if (process.env.DEV_ADMIN === "1" && process.env.NODE_ENV !== "production") headers["x-dev-role"] = "admin";
  const write = !isRead(req);
  if (write) headers["content-type"] = "application/json";
  const body = write ? await req.text() : undefined;
  return callApi(`${path}${query(req, allow)}`, req, { method: req.method, headers, body }, { limitMs: limitMs ?? (write ? LIMITS_MS.write : LIMITS_MS.read), write });
}

/** 로그인 사용자 API 중계(관심 공고·알림 설정). 메서드·본문과 로그인 토큰만 넘긴다(다른 헤더·쿠키·개발용 역할 헤더는 넘기지 않는다). */
export async function proxyUser(path: string, req: Request, limitMs?: number): Promise<Response> {
  const headers: Record<string, string> = authHeader(req);
  const write = !isRead(req);
  // DELETE는 본문이 있을 때만 넘긴다(회원 탈퇴 확인 단어). 다른 DELETE는 본문이 없다
  const text = write ? await req.text() : "";
  const hasBody = text.length > 0 || req.method === "PUT" || req.method === "POST" || req.method === "PATCH";
  if (hasBody) headers["content-type"] = "application/json";
  return callApi(path, req, { method: req.method, headers, body: hasBody ? text : undefined }, { limitMs: limitMs ?? (write ? LIMITS_MS.write : LIMITS_MS.read), write });
}

/** JSON 본문 POST 중계(로그인 토큰만 넘긴다). maxChars를 넘는 본문은 413. */
export async function proxyJsonPost(path: string, req: Request, maxChars: number, opts: CallOptions = { limitMs: LIMITS_MS.long }): Promise<Response> {
  const body = await req.text();
  if (body.length > maxChars) return Response.json({ error: { code: "TOO_LARGE", message: "요청이 너무 깁니다." } }, { status: 413 });
  return callApi(path, req, { method: "POST", headers: { ...authHeader(req), "content-type": "application/json" }, body }, opts);
}
