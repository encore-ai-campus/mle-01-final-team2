import { proxyUser } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 회원 탈퇴(DELETE). 본문 {"confirm":"탈퇴"}. 사용자 결정(2026-12-04, 팀 검토 전)
export async function DELETE(req: Request): Promise<Response> {
  return proxyUser("/api/me/account", req);
}
