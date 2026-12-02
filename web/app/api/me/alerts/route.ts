import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 내 메일 알림 설정 읽기(GET)·바꾸기(PUT). 사용자 결정(2026-12-02, 팀 검토 전)
export async function GET(req: Request): Promise<Response> {
  return proxyUser("/api/me/alerts", req);
}

export async function PUT(req: Request): Promise<Response> {
  return proxyUser("/api/me/alerts", req);
}
