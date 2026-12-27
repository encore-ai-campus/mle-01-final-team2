import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 회사명으로 조건 채우기를 쓸 수 있는지(서버에 키가 있는지)
export async function GET(req: Request): Promise<Response> {
  return proxyUser("/api/company-info", req);
}
