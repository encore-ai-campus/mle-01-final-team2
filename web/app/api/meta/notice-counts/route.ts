import { proxyGet } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 홈 공고 숫자(공개, 2026-12-17). 로그인 없이 연다. 건수만 돌려준다
export async function GET(req: Request): Promise<Response> {
  return proxyGet("/api/meta/notice-counts", req, ["soon_days"]);
}
