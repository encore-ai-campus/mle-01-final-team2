import { proxyGet } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 같은 업종·지역의 모집 중 공고 모아 보기(분야별 개수·마감 임박)
export async function GET(req: Request): Promise<Response> {
  return proxyGet("/api/notices/peers", req, ["region", "industry"]);
}
