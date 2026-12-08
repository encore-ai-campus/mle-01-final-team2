// 브라우저 → Next /api/applications/forms/parse?notice_id= → Python API(올린 양식에서 항목 뽑기, 파일은 저장하지 않음). 로그인 필요.
// 본문은 파일 바이트 그대로, 파일 이름은 x-file-name 헤더(URL 인코딩). 4MB까지(API·Caddy 상한과 같다, Vercel 요청 상한 4.5MB보다 작게).
import { API_BASE_URL, authHeader, degraded, pathId } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_FORM_BYTES = 4 * 1024 * 1024;

export async function POST(req: Request): Promise<Response> {
  const nid = pathId(new URL(req.url).searchParams.get("notice_id") ?? "");
  if (!nid) return Response.json({ error: { code: "INVALID_ID", message: "공고 ID 형식이 올바르지 않습니다." } }, { status: 400 });
  const len = Number(req.headers.get("content-length") ?? "0");
  if (len > MAX_FORM_BYTES) return Response.json({ error: { code: "TOO_LARGE", message: "양식 파일은 4MB까지 올릴 수 있습니다." } }, { status: 413 });
  const body = await req.arrayBuffer();
  if (body.byteLength > MAX_FORM_BYTES) return Response.json({ error: { code: "TOO_LARGE", message: "양식 파일은 4MB까지 올릴 수 있습니다." } }, { status: 413 });
  const name = (req.headers.get("x-file-name") ?? "").slice(0, 600);
  try {
    const r = await fetch(`${API_BASE_URL}/api/applications/forms/parse?notice_id=${nid}`, {
      method: "POST",
      headers: { ...authHeader(req), "content-type": "application/octet-stream", "x-file-name": name },
      body,
      cache: "no-store",
      signal: req.signal,
    });
    return new Response(r.body, { status: r.status, headers: { "content-type": r.headers.get("content-type") ?? "application/json" } });
  } catch {
    return degraded();
  }
}
