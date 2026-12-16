// 브라우저 → Next /api/applications/draft/fill-preview → Python API(칸마다 원본 양식에 들어가는지 미리 보기). 로그인 필요.
// 본문 형식은 export와 같다: JSON(x-json-length 바이트) + 올린 양식이면 그 파일(x-file-name). 응답은 JSON.
import { API_BASE_URL, authHeader, degraded } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const MAX_BYTES = 4 * 1024 * 1024 + 256 * 1024;
const tooLarge = () => Response.json({ error: { code: "TOO_LARGE", message: "양식 파일은 4MB까지 올릴 수 있습니다." } }, { status: 413 });

export async function POST(req: Request): Promise<Response> {
  if (Number(req.headers.get("content-length") ?? "0") > MAX_BYTES) return tooLarge();
  const body = await req.arrayBuffer();
  if (body.byteLength > MAX_BYTES) return tooLarge();
  const headers: Record<string, string> = {
    ...authHeader(req),
    "content-type": "application/octet-stream",
    "x-json-length": (req.headers.get("x-json-length") ?? "").slice(0, 12),
  };
  const name = req.headers.get("x-file-name");
  if (name) headers["x-file-name"] = name.slice(0, 600);
  try {
    const r = await fetch(`${API_BASE_URL}/api/applications/draft/fill-preview`, { method: "POST", headers, body, cache: "no-store", signal: req.signal });
    return new Response(r.body, { status: r.status, headers: { "content-type": r.headers.get("content-type") ?? "application/json", "cache-control": "no-store" } });
  } catch {
    return degraded();
  }
}
