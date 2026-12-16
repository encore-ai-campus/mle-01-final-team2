// 브라우저 → Next /api/applications/draft/example → Python API(칸 하나에 공고에 맞춘 작성 예시, 사용자가 누를 때만). 로그인 필요.
import { proxyJsonPost } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(req: Request): Promise<Response> {
  return proxyJsonPost("/api/applications/draft/example", req, 300_000);
}
