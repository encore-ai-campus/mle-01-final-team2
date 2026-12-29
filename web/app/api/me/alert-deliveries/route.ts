import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 내게 보낸 알림 메일 이력(2026-12-29 멘토링, 팀 검토 전)
export async function GET(req: Request): Promise<Response> {
  return proxyUser("/api/me/alert-deliveries", req);
}
