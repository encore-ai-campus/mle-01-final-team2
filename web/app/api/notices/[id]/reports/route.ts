// 브라우저 → Next /api/notices/{id}/reports → Python API POST /api/notices/{id}/reports(EX-03 오류 제보, 임시 저장 R-1).
import { API_BASE_URL, authHeader, badId, degraded, pathId } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_BODY = 4_000;

export async function POST(req: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const seg = pathId((await params).id);
  if (!seg) return badId();
  const body = await req.text();
  if (body.length > MAX_BODY) return Response.json({ error: { code: "TOO_LARGE", message: "요청이 너무 깁니다." } }, { status: 413 });
  try {
    const r = await fetch(`${API_BASE_URL}/api/notices/${seg}/reports`, {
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
