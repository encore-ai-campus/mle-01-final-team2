// 브라우저 → Next /api/applications/draft/polish → Python API(서술 칸 하나 문장 다듬기, 사용자가 누를 때만). 로그인 필요.
import { proxyJsonPost } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(req: Request): Promise<Response> {
  return proxyJsonPost("/api/applications/draft/polish", req, 300_000);
}
