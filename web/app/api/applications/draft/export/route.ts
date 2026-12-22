// 브라우저 → Next /api/applications/draft/export → Python API(화면의 초안 값을 공고 원문 양식에 채운 HWPX). 로그인 필요.
// 본문 = JSON(x-json-length 바이트) + 올린 양식이면 그 파일(x-file-name). 응답은 HWPX 파일, 채우지 못한 칸은 x-fill-report 헤더.
// 4MB 양식 + 값 JSON 256KB까지(API 상한과 같다). Vercel 요청 상한(4.5MB)에 걸리면 그보다 작은 양식만 된다.
import { authHeader, callApi, LIMITS_MS } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const maxDuration = 300; // 초. Vercel 기본값과 같다. LIMITS_MS.long이 이 안에서 먼저 끝난다

const MAX_EXPORT_BYTES = 4 * 1024 * 1024 + 256 * 1024;
const tooLarge = () => Response.json({ error: { code: "TOO_LARGE", message: "양식 파일은 4MB까지 올릴 수 있습니다." } }, { status: 413 });

export async function POST(req: Request): Promise<Response> {
  if (Number(req.headers.get("content-length") ?? "0") > MAX_EXPORT_BYTES) return tooLarge();
  const body = await req.arrayBuffer();
  if (body.byteLength > MAX_EXPORT_BYTES) return tooLarge();
  const headers: Record<string, string> = {
    ...authHeader(req),
    "content-type": "application/octet-stream",
    "x-json-length": (req.headers.get("x-json-length") ?? "").slice(0, 12),
  };
  const name = req.headers.get("x-file-name");
  if (name) headers["x-file-name"] = name.slice(0, 600);
  return callApi("/api/applications/draft/export", req, { method: "POST", headers, body }, {
    limitMs: LIMITS_MS.long,
    passHeaders: ["content-disposition", "x-fill-report", "cache-control"],
  });
}
