import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 내 관심 공고(서버 저장, 사용자 결정 2026-12-02·팀 검토 전). 토큰(Authorization)만 넘긴다
export async function GET(req: Request): Promise<Response> {
  return proxyUser("/api/me/saved-notices", req);
}
