import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 내 챗봇 상담 이력(계정 저장, 사용자 결정 2026-12-03·팀 검토 전). 토큰(Authorization)만 넘긴다
export async function GET(req: Request): Promise<Response> {
  return proxyUser("/api/me/chat-threads", req);
}

// 모두 지우기
export async function DELETE(req: Request): Promise<Response> {
  return proxyUser("/api/me/chat-threads", req);
}
