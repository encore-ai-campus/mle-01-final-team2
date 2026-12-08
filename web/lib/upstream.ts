// Next 서버(Route Handler)에서만 쓴다. Python API 주소는 브라우저로 내보내지 않는다(기초 설계서 §8 데이터 접근 원칙).
export const API_BASE_URL = (process.env.API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

export function degraded(message = "API 서버에 닿지 않습니다.", status = 502): Response {
  return Response.json({ error: { code: "SERVICE_DEGRADED", message } }, { status });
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

/** 허용한 쿼리 파라미터만 넘겨 GET을 중계한다. */
export async function proxyGet(path: string, req: Request, allow: string[]): Promise<Response> {
  const src = new URL(req.url).searchParams;
  const qs = new URLSearchParams();
  for (const k of allow) {
    const v = src.get(k);
    if (v) qs.set(k, v);
  }
  try {
    // 로그인 토큰이 있으면 그대로 넘긴다(공고 상세 등 로그인 필요 API). 다른 헤더는 넘기지 않는다
    const auth = req.headers.get("authorization");
    const r = await fetch(`${API_BASE_URL}${path}${qs.size ? `?${qs}` : ""}`, {
      cache: "no-store",
      signal: req.signal,
      headers: auth ? { authorization: auth } : undefined,
    });
    return new Response(r.body, { status: r.status, headers: { "content-type": r.headers.get("content-type") ?? "application/json" } });
  } catch {
    return degraded();
  }
}

/**
 * 관리자 API 중계(검수 큐). 메서드·본문을 그대로 넘긴다.
 * 로컬 개발(DEV_ADMIN=1)에서만 `x-dev-role: admin`을 붙인다. API는 APP_ENV=local + APP_DEV_AUTH=1일 때만 이 헤더를 본다.
 * 관리자 로그인(A-01)이 붙으면 이 헤더 대신 토큰만 넘긴다.
 */
export async function proxyAdmin(path: string, req: Request, allow: string[] = []): Promise<Response> {
  const src = new URL(req.url).searchParams;
  const qs = new URLSearchParams();
  for (const k of allow) {
    const v = src.get(k);
    if (v) qs.set(k, v);
  }
  const headers: Record<string, string> = {};
  const auth = req.headers.get("authorization");
  if (auth) headers.authorization = auth;
  // 배포 빌드(next start·Vercel, NODE_ENV=production)에서는 DEV_ADMIN을 잘못 넣어도 붙이지 않는다
  if (process.env.DEV_ADMIN === "1" && process.env.NODE_ENV !== "production") headers["x-dev-role"] = "admin";
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  if (hasBody) headers["content-type"] = "application/json";
  try {
    const r = await fetch(`${API_BASE_URL}${path}${qs.size ? `?${qs}` : ""}`, {
      method: req.method,
      cache: "no-store",
      signal: req.signal,
      headers,
      body: hasBody ? await req.text() : undefined,
    });
    return new Response(r.body, { status: r.status, headers: { "content-type": r.headers.get("content-type") ?? "application/json" } });
  } catch {
    return degraded();
  }
}

/** 로그인 사용자 API 중계(관심 공고·알림 설정). 메서드·본문과 로그인 토큰만 넘긴다(다른 헤더·쿠키·개발용 역할 헤더는 넘기지 않는다). */
export async function proxyUser(path: string, req: Request): Promise<Response> {
  const headers: Record<string, string> = authHeader(req);
  // DELETE는 본문이 있을 때만 넘긴다(회원 탈퇴 확인 단어). 다른 DELETE는 본문이 없다
  const text = req.method === "GET" || req.method === "HEAD" ? "" : await req.text();
  const hasBody = text.length > 0 || req.method === "PUT" || req.method === "POST" || req.method === "PATCH";
  if (hasBody) headers["content-type"] = "application/json";
  try {
    const r = await fetch(`${API_BASE_URL}${path}`, {
      method: req.method,
      cache: "no-store",
      signal: req.signal,
      headers,
      body: hasBody ? text : undefined,
    });
    return new Response(r.body, { status: r.status, headers: { "content-type": r.headers.get("content-type") ?? "application/json" } });
  } catch {
    return degraded();
  }
}

/** JSON 본문 POST 중계(로그인 토큰만 넘긴다). maxChars를 넘는 본문은 413. */
export async function proxyJsonPost(path: string, req: Request, maxChars: number): Promise<Response> {
  const body = await req.text();
  if (body.length > maxChars) return Response.json({ error: { code: "TOO_LARGE", message: "요청이 너무 깁니다." } }, { status: 413 });
  try {
    const r = await fetch(`${API_BASE_URL}${path}`, {
      method: "POST",
      headers: { ...authHeader(req), "content-type": "application/json" },
      body,
      cache: "no-store",
      signal: req.signal,
    });
    return new Response(r.body, { status: r.status, headers: { "content-type": r.headers.get("content-type") ?? "application/json" } });
  } catch {
    return degraded();
  }
}
